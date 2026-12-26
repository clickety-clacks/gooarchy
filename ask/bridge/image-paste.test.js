import { test } from "node:test";
import assert from "node:assert/strict";
import { decodeClipboardOffer } from "./image-paste.js";

const policy = {
  mimeTypes: ["image/png", "image/jpeg", "image/gif", "image/webp"],
  maxImageBytes: 32,
  maxTotalBytes: 64,
};
const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1]);

function offer(types, values = {}, files = {}) {
  return {
    async listTypes() { return types; },
    async readType(type) { return values[type] ?? Buffer.alloc(0); },
    async readFile(path) { return files[path]; },
    async stat(path) { return { size: files[path].length }; },
  };
}

test("per-image and aggregate limits report the exceeded boundary", async () => {
  await assert.rejects(decodeClipboardOffer(offer(
    ["image/png"], { "image/png": Buffer.concat([png, Buffer.alloc(32)]) }), policy),
  /per-image limit/);
  const smallPolicy = { ...policy, maxImageBytes: 10, maxTotalBytes: 12 };
  await assert.rejects(decodeClipboardOffer(offer(
    ["text/uri-list"],
    { "text/uri-list": "file:///tmp/first.png\nfile:///tmp/second.png" },
    { "/tmp/first.png": png, "/tmp/second.png": png }), smallPolicy),
  /total more than/);

  const changedFile = offer(
    ["text/uri-list"], { "text/uri-list": "file:///tmp/changed.png" },
    { "/tmp/changed.png": Buffer.concat([png, Buffer.alloc(32)]) });
  changedFile.stat = async () => ({ size: png.length });
  await assert.rejects(decodeClipboardOffer(changedFile, policy), /per-image limit/);

  await assert.rejects(decodeClipboardOffer(offer(
    ["image/png"], { "image/png": png }), { ...policy, existingBytes: 60 }),
  /total more than/);
});
