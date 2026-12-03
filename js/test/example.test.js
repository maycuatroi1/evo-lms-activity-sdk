// examples/quiz/build.mjs puts a bundle together the way the quickstart says.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { inflateRawSync } from "node:zlib";

const BUILD = new URL("../../examples/quiz/build.mjs", import.meta.url).pathname;
const SKIP = !existsSync(BUILD) && "examples/ is not in this checkout";

function build(args) {
  return spawnSync(process.execPath, [BUILD, ...args], { encoding: "utf8" });
}

// Reads the entries of a zip from its central directory.
function unzip(file) {
  const zip = readFileSync(file);
  const end = zip.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  const count = zip.readUInt16LE(end + 10);
  let at = zip.readUInt32LE(end + 16);
  const entries = new Map();
  for (let i = 0; i < count; i += 1) {
    assert.equal(zip.readUInt32LE(at), 0x02014b50);
    const size = zip.readUInt32LE(at + 20);
    const nameLength = zip.readUInt16LE(at + 28);
    const local = zip.readUInt32LE(at + 42);
    const name = zip.subarray(at + 46, at + 46 + nameLength).toString();
    const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28);
    entries.set(name, inflateRawSync(zip.subarray(start, start + size)));
    at += 46 + nameLength;
  }
  return entries;
}

test("build.mjs writes the bundle, its config and a zip", { skip: SKIP }, async () => {
  const dir = mkdtempSync(join(tmpdir(), "quiz-build-"));
  try {
    const out = join(dir, "dist");
    const zip = join(dir, "quiz.zip");
    execFileSync(process.execPath, [
      BUILD,
      "--service-url", "https://quiz.activity.example.com/",
      "--parent-origin", "https://school.example.edu/class/1",
      "--parent-origin", "http://127.0.0.1:9000",
      "--out", out,
      "--zip", zip,
    ]);
    for (const file of ["index.html", "app.js", "style.css", "config.js", "manifest.json"]) {
      assert.ok(existsSync(join(out, file)), file);
    }
    const sdkFiles = readdirSync(new URL("../src/", import.meta.url)).filter((f) => f.endsWith(".js")).sort();
    assert.deepEqual(readdirSync(join(out, "vendor", "activity-sdk")).sort(), sdkFiles);

    const config = (await import(pathToFileURL(join(out, "config.js")).href)).default;
    assert.deepEqual(config, {
      parentOrigins: ["https://school.example.edu", "http://127.0.0.1:9000"],
      serviceBaseUrl: "https://quiz.activity.example.com",
    });
    // The vendored SDK loads on its own, as the browser will load it.
    const sdk = await import(pathToFileURL(join(out, "vendor", "activity-sdk", "index.js")).href);
    assert.equal(typeof sdk.createActivitySdk, "function");

    const entries = unzip(zip);
    assert.ok(entries.has("index.html") && entries.has("manifest.json"), "entry and manifest at the root");
    assert.ok(entries.has("vendor/activity-sdk/sdk.js"));
    assert.deepEqual(entries.get("manifest.json"), readFileSync(join(out, "manifest.json")));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("build.mjs refuses http off localhost and a missing option", { skip: SKIP }, () => {
  const dir = mkdtempSync(join(tmpdir(), "quiz-build-"));
  try {
    const plain = build(["--service-url", "http://quiz.example.com", "--parent-origin", "https://school.example.edu", "--out", dir]);
    assert.equal(plain.status, 2);
    assert.match(plain.stderr, /must use https/);
    const noParent = build(["--service-url", "https://quiz.example.com", "--out", dir]);
    assert.equal(noParent.status, 2);
    assert.match(noParent.stderr, /--parent-origin is required/);
    const userinfo = build(["--service-url", "https://u:p@quiz.example.com", "--parent-origin", "https://school.example.edu", "--out", dir]);
    assert.equal(userinfo.status, 2);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("build.mjs refuses an --out that would delete the project", { skip: SKIP }, () => {
  const project = dirname(BUILD);
  for (const out of [project, dirname(project), "/"]) {
    const result = build(["--service-url", "https://quiz.example.com", "--parent-origin", "https://school.example.edu", "--out", out]);
    assert.equal(result.status, 2);
    assert.match(result.stderr, /would delete the project|not a previous build/);
  }
  assert.ok(existsSync(join(project, "manifest.json")));
  assert.ok(existsSync(join(project, "frontend", "index.html")));
});
