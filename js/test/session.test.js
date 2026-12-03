import { test } from "node:test";
import assert from "node:assert/strict";

import { createActivitySdk } from "../src/index.js";
import { PAGE, SERVICE, makeFrame, makeService, memoryStorage, tick } from "./helpers.js";

async function launch({ routes, init = {}, storage = memoryStorage(), options = {} } = {}) {
  const frame = makeFrame();
  const service = makeService(routes);
  const sdk = createActivitySdk({
    parentOrigins: [PAGE],
    serviceBaseUrl: SERVICE,
    window: frame.win,
    fetch: service.fetch,
    storage,
    retryDelaysMs: [60000],
    ...options,
  });
  const started = sdk.start();
  frame.init(init);
  const session = await started;
  return { frame, service, sdk, session, storage };
}

test("saveState sends PUT /state with the service's session token", async () => {
  const { service, session } = await launch();
  const outcome = await session.saveState({ seen: 2 }, { progress: 40 });
  assert.deepEqual(outcome, { status: "saved", result: { ok: true } });
  const call = service.calls.at(-1);
  assert.equal(call.method, "PUT");
  assert.equal(call.url, `${SERVICE}/state`);
  assert.deepEqual(call.body, { state: { seen: 2 }, progress: 40 });
  assert.equal(call.init.headers.authorization, "Bearer svc-session-1");
  assert.equal(call.init.credentials, "omit");
  session.destroy();
});

test("submit sends POST /submit with a submission_id and reflects the result for display", async () => {
  const { frame, service, session } = await launch();
  const outcome = await session.submit({ seen: 3, right: 3 });
  assert.equal(outcome.status, "saved");
  assert.match(outcome.submission_id, /^[0-9a-f-]{36}$/);
  const call = service.calls.at(-1);
  assert.deepEqual(Object.keys(call.body).sort(), ["payload", "submission_id", "submitted_at"]);
  assert.equal(outcome.result.echo, outcome.submission_id);
  assert.deepEqual(frame.of("evo:progress").at(-1).data.payload, { progress: 100 });
  assert.equal(frame.of("evo:complete").length, 1);
  session.destroy();
});

test("bad arguments are refused before any call", async () => {
  const { service, session } = await launch();
  const before = service.calls.length;
  await assert.rejects(session.saveState([1]), TypeError);
  await assert.rejects(session.saveState({}, { progress: 101 }), TypeError);
  await assert.rejects(session.submit(null), TypeError);
  assert.throws(() => session.reportProgress(1.5), TypeError);
  assert.equal(service.calls.length, before);
  session.destroy();
});

test("a read-only launch refuses writes without calling the service", async () => {
  const { service, session } = await launch({ init: { read_only: true } });
  assert.equal(session.readOnly, true);
  await assert.rejects(session.saveState({ a: 1 }), (e) => e.code === "read_only");
  await assert.rejects(session.submit({ a: 1 }), (e) => e.code === "read_only");
  assert.equal(service.calls.length, 1);
  session.destroy();
});

test("context.read_only from the service also makes the launch read only", async () => {
  const { session } = await launch({
    routes: {
      "POST /launch": () => ({
        status: 200,
        body: { session_token: "t", context: { launch_session_id: "x", read_only: true } },
      }),
    },
  });
  assert.equal(session.readOnly, true);
  session.destroy();
});

test("service down: the write goes to the draft, the page is told once, then it is resent", async () => {
  const { frame, service, session, storage } = await launch();
  const pendingEvents = [];
  session.on("pending", (value) => pendingEvents.push(value));
  service.state.down = true;
  assert.deepEqual(await session.saveState({ seen: 1 }), { status: "pending" });
  const submitted = await session.submit({ seen: 3 });
  assert.equal(submitted.status, "pending");
  assert.equal(session.pending, true);
  assert.deepEqual(frame.of("evo:error").map((m) => m.data.payload), [{ code: "upstream_unavailable" }]);
  assert.deepEqual(frame.of("evo:draft").map((m) => m.data.payload), [{ pending: true }]);
  const [key] = [...storage.map.keys()];
  assert.match(key, /^evo-activity-sdk:v1:draft:2{8}-/);
  const draft = JSON.parse(storage.map.get(key));
  assert.deepEqual(draft.state, { state: { seen: 1 } });
  assert.equal(draft.submissions[0].submission_id, submitted.submission_id);
  assert.ok(!storage.map.get(key).includes("svc-session-1"));

  service.state.down = false;
  assert.equal(await session.flush(), true);
  const resent = service.calls.slice(-2);
  assert.deepEqual(resent.map((c) => c.path), ["/state", "/submit"]);
  assert.equal(resent[1].body.submission_id, submitted.submission_id);
  assert.equal(storage.map.size, 0);
  assert.deepEqual(frame.of("evo:draft").map((m) => m.data.payload), [{ pending: true }, { pending: false }]);
  assert.deepEqual(pendingEvents, [true, false]);
  session.destroy();
});

test("a newer state replaces an unsent one", async () => {
  const { service, session } = await launch();
  service.state.down = true;
  const first = session.saveState({ seen: 1 });
  const second = session.saveState({ seen: 2 });
  assert.deepEqual(await first, { status: "superseded" });
  assert.deepEqual(await second, { status: "pending" });
  service.state.down = false;
  await session.flush();
  assert.deepEqual(service.calls.filter((c) => c.path === "/state").at(-1).body, { state: { seen: 2 } });
  session.destroy();
});

test("a draft left by an earlier launch is resent after the next launch", async () => {
  const storage = memoryStorage();
  const first = await launch({ storage });
  first.service.state.down = true;
  const { submission_id: id } = await first.session.submit({ seen: 3 });
  first.session.destroy();
  assert.equal(storage.map.size, 1);

  const second = await launch({ storage });
  await tick();
  await second.session.flush();
  const submits = second.service.calls.filter((c) => c.path === "/submit");
  assert.equal(submits.length, 1);
  assert.equal(submits[0].body.submission_id, id);
  assert.equal(submits[0].init.headers.authorization, "Bearer svc-session-1");
  assert.equal(storage.map.size, 0);
  second.session.destroy();
});

test("a refused write is dropped from the draft and thrown", async () => {
  const { frame, session, storage } = await launch({
    routes: { "POST /submit": () => ({ status: 422, body: { code: "score_out_of_range", detail: "too high" } }) },
  });
  await assert.rejects(session.submit({ right: 99 }), (e) => e.code === "score_out_of_range" && !e.retryable);
  assert.equal(storage.map.size, 0);
  assert.deepEqual(frame.of("evo:error").at(-1).data.payload, { code: "score_out_of_range" });
  session.destroy();
});

test("service_suspended turns the launch read only and clears the draft (UC CCACT-434 B3)", async () => {
  const { frame, session, storage } = await launch({
    routes: { "PUT /state": () => ({ status: 403, body: { code: "service_suspended", detail: "revoked" } }) },
  });
  const events = [];
  session.on("readonly", (v) => events.push(v));
  await assert.rejects(session.saveState({ a: 1 }), (e) => e.code === "service_suspended");
  assert.equal(session.readOnly, true);
  assert.deepEqual(events, [true]);
  assert.deepEqual(frame.of("evo:error").at(-1).data.payload, { code: "service_suspended" });
  assert.equal(storage.map.size, 0);
  await assert.rejects(session.saveState({ a: 2 }), (e) => e.code === "read_only");
  session.destroy();
});

test("evo:read_only from the page turns the launch read only", async () => {
  const { frame, session } = await launch();
  const events = [];
  session.on("readonly", (v) => events.push(v));
  frame.dispatch({ v: 1, type: "evo:read_only", payload: { read_only: true } }, { origin: "https://evil.example" });
  assert.equal(session.readOnly, false);
  frame.dispatch({ v: 1, type: "evo:read_only", payload: { read_only: true } });
  assert.equal(session.readOnly, true);
  assert.deepEqual(events, [true]);
  session.destroy();
});

test("theme: init theme applied to <html>, evo:theme from the pinned origin switches it", async () => {
  const { frame, session } = await launch({ init: { theme: "dark" } });
  assert.equal(frame.html.dataset.evoTheme, "dark");
  assert.equal(frame.html.style.colorScheme, "dark");
  const seen = [];
  const off = session.on("theme", (t) => seen.push(t));
  frame.dispatch({ v: 1, type: "evo:theme", payload: { theme: "light" } }, { origin: "https://evil.example" });
  frame.dispatch({ v: 1, type: "evo:theme", payload: { theme: "sepia" } });
  frame.dispatch({ v: 1, type: "evo:theme", payload: { theme: "light" } });
  frame.dispatch({ v: 1, type: "evo:theme", payload: { theme: "light" } });
  assert.deepEqual(seen, ["light"]);
  assert.equal(session.theme, "light");
  assert.equal(frame.html.dataset.evoTheme, "light");
  off();
  frame.dispatch({ v: 1, type: "evo:theme", payload: { theme: "dark" } });
  assert.deepEqual(seen, ["light"]);
  session.destroy();
});

test("applyTheme false leaves <html> alone", async () => {
  const { frame, session } = await launch({ init: { theme: "dark" }, options: { applyTheme: false } });
  assert.equal(frame.html.dataset.evoTheme, undefined);
  assert.equal(session.theme, "dark");
  session.destroy();
});

test("resize: height on launch, on layout change, not twice the same, and by hand", async () => {
  const { frame, session } = await launch();
  assert.deepEqual(frame.of("evo:resize").map((m) => m.data.payload), [{ height: 320 }]);
  frame.height = 480.2;
  frame.observer.callback();
  frame.observer.callback();
  session.resize(1000);
  assert.throws(() => session.resize(-1), TypeError);
  session.resize(10 ** 9);
  assert.deepEqual(frame.of("evo:resize").map((m) => m.data.payload.height), [320, 481, 1000, 100000]);
  session.destroy();
  assert.equal(frame.observer.disconnected, true);
});

test("reportProgress, complete and reportError post display-only messages", async () => {
  const { frame, session } = await launch();
  session.reportProgress(50);
  session.complete();
  session.reportError("upstream_unavailable", "x".repeat(900));
  assert.throws(() => session.reportError("not_a_code"), TypeError);
  assert.deepEqual(frame.of("evo:progress").at(-1).data.payload, { progress: 50 });
  assert.equal(frame.of("evo:complete").length, 1);
  const error = frame.of("evo:error").at(-1).data.payload;
  assert.equal(error.code, "upstream_unavailable");
  assert.equal(error.detail.length, 500);
  for (const m of frame.sent) assert.equal(m.data.v, 1);
  session.destroy();
});

test("reopening with an unsent state hands it to the app instead of on_launch's state", async () => {
  const storage = memoryStorage();
  const first = await launch({ storage });
  first.service.state.down = true;
  await first.session.saveState({ seen: 7 }, { progress: 70 });
  first.session.destroy();

  const second = await launch({ storage });
  assert.equal(second.session.restoredDraft, true);
  assert.deepEqual(second.session.state, { seen: 7 });
  assert.equal(second.session.progress, 70);
  await second.session.flush();
  assert.deepEqual(second.service.calls.filter((c) => c.path === "/state").at(-1).body, { state: { seen: 7 }, progress: 70 });
  assert.equal(storage.map.size, 0);
  second.session.destroy();

  const third = await launch({ storage });
  assert.equal(third.session.restoredDraft, false);
  assert.deepEqual(third.session.state, { seen: 0 });
  third.session.destroy();
});

test("invalid_credential mid-session keeps the draft, stops sending and tells the page", async () => {
  const storage = memoryStorage();
  const first = await launch({
    storage,
    routes: { "PUT /state": () => ({ status: 401, body: { code: "invalid_credential", detail: "session expired" } }) },
  });
  assert.deepEqual(await first.session.saveState({ seen: 5 }), { status: "pending" });
  assert.deepEqual(first.frame.of("evo:error").at(-1).data.payload, { code: "invalid_credential" });
  assert.deepEqual(first.frame.of("evo:draft").at(-1).data.payload, { pending: true });
  assert.equal(storage.map.size, 1);
  const calls = first.service.calls.length;
  assert.equal((await first.session.submit({ seen: 6 })).status, "pending");
  assert.equal(await first.session.flush(), false);
  assert.equal(first.service.calls.length, calls);
  first.session.destroy();

  const second = await launch({ storage });
  assert.deepEqual(second.session.state, { seen: 5 });
  await second.session.flush();
  assert.deepEqual(second.service.calls.slice(-2).map((c) => c.path), ["/state", "/submit"]);
  assert.equal(storage.map.size, 0);
  second.session.destroy();
});

test("evo:read_only from the page stops resending the draft", async () => {
  const { frame, service, session, storage } = await launch();
  service.state.down = true;
  await session.saveState({ seen: 1 });
  frame.dispatch({ v: 1, type: "evo:read_only", payload: { read_only: true } });
  service.state.down = false;
  const calls = service.calls.length;
  await session.flush();
  assert.equal(service.calls.length, calls);
  assert.equal(storage.map.size, 1);
  session.destroy();
});
