import { test } from "node:test";
import assert from "node:assert/strict";

import { CONTRACT_VERSION } from "../src/index.js";

test("package imports", () => {
  assert.equal(CONTRACT_VERSION, "1.0");
});
