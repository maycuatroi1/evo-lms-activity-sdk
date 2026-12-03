import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";

import {
  CONTRACT_VERSION,
  ERROR_CODES,
  MESSAGE,
  PACKAGE_TO_PAGE,
  PAGE_TO_PACKAGE,
  SERVICE_ROUTES,
  decodeLaunchClaims,
} from "../src/index.js";
import { makeTicket } from "./helpers.js";

const contract = JSON.parse(readFileSync(new URL("../../contracts/activity-sdk.contract.json", import.meta.url), "utf8"));
const protocolDoc = readFileSync(new URL("../PROTOCOL.md", import.meta.url), "utf8");
const srcDir = new URL("../src/", import.meta.url);
const sources = readdirSync(srcDir)
  .filter((name) => name.endsWith(".js"))
  .map((name) => ({ name, text: readFileSync(new URL(name, srcDir), "utf8") }));

test("targets the contract version of the copied snapshot", () => {
  assert.equal(CONTRACT_VERSION, "1.0");
  assert.equal(contract.contract_version, CONTRACT_VERSION);
});

test("error codes equal the contract's", () => {
  assert.deepEqual({ ...ERROR_CODES }, contract.error_codes);
});

test("every message is in one direction and documented in PROTOCOL.md", () => {
  const all = Object.values(MESSAGE);
  assert.deepEqual([...PAGE_TO_PACKAGE, ...PACKAGE_TO_PAGE].sort(), [...all].sort());
  for (const type of all) assert.ok(protocolDoc.includes(`\`${type}\``), `${type} missing from PROTOCOL.md`);
  for (const route of Object.values(SERVICE_ROUTES)) {
    assert.ok(protocolDoc.includes(`\`${route.method} ${route.path}\``), `${route.path} missing from PROTOCOL.md`);
  }
});

test("the code never touches the parent's cookies or storage, nor posts to *", () => {
  for (const { name, text } of sources) {
    const code = text.replace(/^\s*\/\/.*$/gm, "");
    assert.doesNotMatch(code, /\bcookie\b/i, `${name} mentions cookies`);
    assert.doesNotMatch(code, /\bsessionStorage\b/, `${name} uses sessionStorage`);
    assert.doesNotMatch(code, /\.top\b|\bparent\.(document|localStorage|location)/, `${name} reaches into the parent`);
    assert.doesNotMatch(code, /postMessage\([^)]*["']\*["']/, `${name} posts to *`);
    assert.doesNotMatch(code, /\bconsole\./, `${name} logs`);
  }
});

test("decodeLaunchClaims reads elt1 claims and refuses anything else", () => {
  const claims = decodeLaunchClaims(makeTicket({ role: "instructor", ro: true }));
  assert.equal(claims.role, "instructor");
  assert.equal(claims.ro, true);
  assert.equal(claims.act, "22222222-2222-4222-8222-222222222222");
  assert.equal(decodeLaunchClaims("elt2.e30.x"), null);
  assert.equal(decodeLaunchClaims("elt1.!!!.x"), null);
  assert.equal(decodeLaunchClaims("not a ticket"), null);
});
