#!/usr/bin/env node
// Builds the frontend bundle of the quiz: frontend/ + the SDK + config.js + manifest.json in one
// directory, and optionally a zip of it to upload. Node 20 or later, no dependencies.
//
//   node build.mjs --service-url URL --parent-origin ORIGIN [--parent-origin ORIGIN...]
//                  [--sdk DIR] [--out DIR] [--zip FILE]
//
// --service-url    where the bundle calls the school's service (https; http only on localhost)
// --parent-origin  origin of the LMS class page that may host the bundle (repeatable)
// --sdk            src/ of @evo-lms/activity-sdk; default ../../js/src of this repository
// --out            output directory, default dist (emptied first)
// --zip            also write the bundle as a zip, manifest.json and index.html at its root

import { deflateRawSync } from "node:zlib";
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));

function fail(message) {
  console.error(`build: ${message}`);
  process.exit(2);
}

function parseArgs(argv) {
  const args = { parentOrigins: [], sdk: join(HERE, "..", "..", "js", "src"), out: join(HERE, "dist") };
  for (let i = 0; i < argv.length; i += 1) {
    const name = argv[i];
    const value = argv[i + 1];
    if (value === undefined || value.startsWith("--")) fail(`${name} needs a value`);
    i += 1;
    if (name === "--service-url") args.serviceUrl = value;
    else if (name === "--parent-origin") args.parentOrigins.push(value);
    else if (name === "--sdk") args.sdk = resolve(value);
    else if (name === "--out") args.out = resolve(value);
    else if (name === "--zip") args.zip = resolve(value);
    else fail(`unknown option ${name}`);
  }
  if (!args.serviceUrl) fail("--service-url is required");
  if (args.parentOrigins.length === 0) fail("--parent-origin is required");
  return args;
}

// The same rule as the SDK: https, or http on a loopback host while developing.
function checkUrl(value, what) {
  let url;
  try {
    url = new URL(value);
  } catch {
    fail(`${what} is not a URL: ${value}`);
  }
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && loopback)) {
    fail(`${what} must use https (http only on localhost): ${value}`);
  }
  if (url.username || url.password) fail(`${what} must not carry a user or password`);
  return url;
}

function listFiles(dir) {
  return readdirSync(dir, { recursive: true })
    .map((name) => join(dir, name))
    .filter((path) => statSync(path).isFile())
    .sort();
}

const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(bytes) {
  let crc = 0xffffffff;
  for (const byte of bytes) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

const DOS_DATE = (1 << 5) | 1;

// A plain zip (deflate, no zip64): enough for a bundle of a few files.
function writeZip(file, root) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const path of listFiles(root)) {
    const name = Buffer.from(relative(root, path).split(sep).join("/"));
    const data = readFileSync(path);
    const packed = deflateRawSync(data);
    const crc = crc32(data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6); // UTF-8 names
    local.writeUInt16LE(8, 8); // deflate
    // A fixed time (1980-01-01 00:00) keeps the zip the same from build to build.
    local.writeUInt16LE(0, 10);
    local.writeUInt16LE(DOS_DATE, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(packed.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0x0800, 8);
    central.writeUInt16LE(8, 10);
    central.writeUInt16LE(0, 12);
    central.writeUInt16LE(DOS_DATE, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(packed.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(offset, 42);
    locals.push(local, name, packed);
    centrals.push(central, name);
    offset += local.length + name.length + packed.length;
  }
  const directory = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(centrals.length / 2, 8);
  end.writeUInt16LE(centrals.length / 2, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  writeFileSync(file, Buffer.concat([...locals, directory, end]));
}

const args = parseArgs(process.argv.slice(2));
const serviceUrl = checkUrl(args.serviceUrl, "--service-url");
const parentOrigins = args.parentOrigins.map((origin) => checkUrl(origin, "--parent-origin").origin);
if (!existsSync(join(args.sdk, "index.js"))) {
  fail(`no index.js in ${args.sdk}: pass --sdk with the src/ directory of @evo-lms/activity-sdk`);
}
const manifest = JSON.parse(readFileSync(join(HERE, "manifest.json"), "utf8"));

// --out is emptied first: refuse a directory that holds the project itself.
if (existsSync(join(args.out, "manifest.json")) && !existsSync(join(args.out, "config.js"))) {
  fail(`--out ${args.out} holds manifest.json but is not a previous build: pick another directory`);
}
const fromOut = relative(args.out, HERE);
const holdsProject = fromOut === "" || !(fromOut.startsWith("..") || isAbsolute(fromOut));
if (existsSync(join(args.out, "frontend")) || holdsProject) {
  fail(`--out ${args.out} would delete the project: pick another directory`);
}
rmSync(args.out, { recursive: true, force: true });
mkdirSync(args.out, { recursive: true });
cpSync(join(HERE, "frontend"), args.out, { recursive: true });
cpSync(args.sdk, join(args.out, "vendor", "activity-sdk"), {
  recursive: true,
  filter: (path) => statSync(path).isDirectory() || path.endsWith(".js"),
});
writeFileSync(
  join(args.out, "config.js"),
  "// Written by build.mjs.\n" +
    `export default ${JSON.stringify({ parentOrigins, serviceBaseUrl: serviceUrl.href.replace(/\/$/, "") }, null, 2)};\n`,
);
cpSync(join(HERE, "manifest.json"), join(args.out, "manifest.json"));

const entry = manifest.frontend_entry ?? "index.html";
if (!existsSync(join(args.out, entry))) fail(`frontend_entry ${entry} is not in the bundle`);
if (args.zip) writeZip(args.zip, args.out);

const files = listFiles(args.out).map((path) => relative(args.out, path).split(sep).join("/"));
console.log(`Built ${manifest.type_key} ${manifest.version} in ${args.out} (${files.length} files)`);
if (args.zip) console.log(`Zip: ${args.zip}`);
