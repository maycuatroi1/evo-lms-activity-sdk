import { test } from "node:test";
import assert from "node:assert/strict";

import { ActivitySdkError, createActivitySdk } from "../src/index.js";
import { PAGE, SERVICE, makeFrame, makeService, makeTicket, memoryStorage, tick } from "./helpers.js";

function setup(overrides = {}, frameOptions) {
  const frame = makeFrame(frameOptions);
  const service = makeService(overrides.routes);
  const sdk = createActivitySdk({
    parentOrigins: [PAGE],
    serviceBaseUrl: SERVICE,
    window: frame.win,
    fetch: service.fetch,
    storage: memoryStorage(),
    retryDelaysMs: [60000],
    ...overrides.options,
  });
  return { frame, service, sdk };
}

test("says hello to the allowed parent origin only, never to *", async () => {
  const { frame, sdk } = setup();
  const started = sdk.start();
  assert.deepEqual(frame.of("evo:hello").map((m) => m.targetOrigin), [PAGE]);
  frame.init();
  await started;
  for (const message of frame.sent) assert.equal(message.targetOrigin, PAGE);
  sdk.destroy();
});

test("with ancestorOrigins, hello goes to the matching origin alone", async () => {
  const other = "https://other.example.edu";
  const frame = makeFrame({ ancestorOrigins: [other] });
  const sdk = createActivitySdk({
    parentOrigins: [PAGE, other],
    serviceBaseUrl: SERVICE,
    window: frame.win,
    fetch: makeService().fetch,
    storage: null,
  });
  const started = sdk.start();
  assert.deepEqual(frame.of("evo:hello").map((m) => m.targetOrigin), [other]);
  frame.init({}, { origin: other });
  const session = await started;
  assert.equal(frame.of("evo:ready")[0].targetOrigin, other);
  session.destroy();
});

test("evo:init from a foreign origin or a foreign window is ignored", async () => {
  const { frame, service, sdk } = setup();
  const started = sdk.start();
  frame.init({}, { origin: "https://evil.example" });
  frame.init({}, { source: {} });
  frame.dispatch({ type: "evo:init", payload: {} }); // no protocol version: not ours
  frame.dispatch("evo:init");
  await tick();
  assert.equal(service.calls.length, 0);
  frame.init();
  await started;
  assert.equal(service.calls.length, 1);
  sdk.destroy();
});

test("valid init launches through the school's service and posts evo:ready", async () => {
  const { frame, service, sdk } = setup();
  const started = sdk.start();
  const ticket = makeTicket();
  frame.init({ launch_token: ticket, locale: "en", theme: "dark" });
  const session = await started;
  assert.equal(service.calls.length, 1);
  const call = service.calls[0];
  assert.equal(call.url, `${SERVICE}/launch`);
  assert.equal(call.method, "POST");
  assert.deepEqual(call.body, { launch_token: ticket });
  assert.equal(call.init.credentials, "omit");
  assert.equal(call.init.referrerPolicy, "no-referrer");
  assert.equal(call.init.headers.authorization, undefined);
  assert.equal(session.context.activity.type_key, "flashcards");
  assert.deepEqual(session.state, { seen: 0 });
  assert.equal(session.locale, "en");
  assert.equal(session.theme, "dark");
  assert.equal(session.readOnly, false);
  assert.equal(frame.of("evo:ready").length, 1);
  sdk.destroy();
});

test("a bad evo:init payload answers evo:error invalid_request and does not pin", async () => {
  const { frame, service, sdk } = setup();
  const started = sdk.start();
  frame.init({ launch_token: "abc" });
  frame.init({ theme: "blue" });
  frame.init({ read_only: "no" });
  await tick();
  const errors = frame.of("evo:error");
  assert.equal(errors.length, 3);
  for (const e of errors) {
    assert.equal(e.data.payload.code, "invalid_request");
    assert.equal(e.targetOrigin, PAGE);
  }
  assert.equal(service.calls.length, 0);
  frame.init();
  await started;
  sdk.destroy();
});

test("only the first valid evo:init counts", async () => {
  const { frame, service, sdk } = setup();
  const started = sdk.start();
  frame.init();
  frame.init();
  await started;
  frame.init();
  await tick();
  assert.equal(service.calls.filter((c) => c.path === "/launch").length, 1);
  sdk.destroy();
});

test("unknown fields of evo:init are ignored (additive changes keep v1)", async () => {
  const { frame, sdk } = setup();
  const started = sdk.start();
  frame.init({ something_new: 1 });
  await started;
  sdk.destroy();
});

test("no evo:init in time rejects with init_timeout", async () => {
  const { sdk } = setup({ options: { initTimeoutMs: 10 } });
  await assert.rejects(sdk.start(), (e) => e instanceof ActivitySdkError && e.code === "init_timeout");
  sdk.destroy();
});

test("outside a frame, start rejects with not_embedded", async () => {
  const frame = makeFrame();
  frame.win.parent = frame.win;
  const sdk = createActivitySdk({ parentOrigins: [PAGE], serviceBaseUrl: SERVICE, window: frame.win, fetch: makeService().fetch });
  await assert.rejects(sdk.start(), (e) => e.code === "not_embedded");
});

test("a launch failure is posted as evo:error with the contract code", async () => {
  const { frame, sdk } = setup({
    routes: { "POST /launch": () => ({ status: 410, body: { code: "launch_token_expired", detail: "expired" } }) },
  });
  const started = sdk.start();
  frame.init();
  await assert.rejects(started, (e) => e.code === "launch_token_expired" && e.status === 410);
  assert.deepEqual(frame.of("evo:error").map((m) => m.data.payload), [{ code: "launch_token_expired" }]);
  assert.equal(frame.of("evo:ready").length, 0);
  sdk.destroy();
});

test("a service that does not answer gives upstream_unavailable", async () => {
  const { frame, service, sdk } = setup();
  service.state.down = true;
  const started = sdk.start();
  frame.init();
  await assert.rejects(started, (e) => e.code === "upstream_unavailable" && e.retryable);
  assert.deepEqual(frame.of("evo:error").map((m) => m.data.payload), [{ code: "upstream_unavailable" }]);
  sdk.destroy();
});

test("the ticket goes to the service's /launch and nowhere else", async () => {
  const { frame, service, sdk } = setup();
  const storage = memoryStorage();
  const local = createActivitySdk({
    parentOrigins: [PAGE],
    serviceBaseUrl: SERVICE,
    window: frame.win,
    fetch: service.fetch,
    storage,
    retryDelaysMs: [60000],
  });
  const started = local.start();
  const ticket = makeTicket();
  frame.init({ launch_token: ticket });
  const session = await started;
  service.state.down = true;
  await session.saveState({ seen: 1 });
  service.state.down = false;
  await session.submit({ seen: 3 });
  const withTicket = service.calls.filter((c) => JSON.stringify(c).includes(ticket));
  assert.deepEqual(withTicket.map((c) => c.path), ["/launch"]);
  assert.ok(!JSON.stringify(frame.sent).includes(ticket));
  assert.ok(![...storage.map.values()].some((v) => v.includes(ticket)));
  assert.ok(!JSON.stringify(session).includes(ticket));
  local.destroy();
  sdk.destroy();
});

test("bad options are refused", () => {
  const frame = makeFrame();
  const base = { parentOrigins: [PAGE], serviceBaseUrl: SERVICE, window: frame.win, fetch: makeService().fetch };
  const bad = [
    { parentOrigins: [] },
    { parentOrigins: ["*"] },
    { parentOrigins: [`${PAGE}/class`] },
    { parentOrigins: ["http://lms.example.edu"] },
    { serviceBaseUrl: "http://activity.school.example" },
    { serviceBaseUrl: "https://user:pw@activity.school.example" },
    { serviceBaseUrl: "https://activity.school.example/?a=1" },
    { serviceBaseUrl: "/relative" },
  ];
  for (const override of bad) {
    assert.throws(() => createActivitySdk({ ...base, ...override }), (e) => e.code === "invalid_option", JSON.stringify(override));
  }
  assert.doesNotThrow(() =>
    createActivitySdk({ ...base, parentOrigins: ["http://localhost:4200"], serviceBaseUrl: "http://localhost:8000/" }),
  );
});

test("destroy removes the listeners and rejects a pending start", async () => {
  const { frame, sdk } = setup();
  const started = sdk.start();
  assert.equal(frame.listenerCount("message"), 1);
  sdk.destroy();
  await assert.rejects(started, (e) => e.code === "destroyed");
  assert.equal(frame.listenerCount("message"), 0);
});

test("an init timeout removes the listeners", async () => {
  const { frame, sdk } = setup({ options: { initTimeoutMs: 10 } });
  await assert.rejects(sdk.start(), (e) => e.code === "init_timeout");
  assert.equal(frame.listenerCount("message"), 0);
  assert.equal(frame.listenerCount("online"), 0);
});
