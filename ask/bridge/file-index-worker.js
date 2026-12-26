#!/usr/bin/env node

// Optional accelerators live in this child process. Native initialization,
// fuzzy search, plocate, and candidate validation stay away from the
// coordinator's event loop.
import { FileFinder } from "@ff-labs/fff-node";
import { NulReader } from "./file-search.js";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { statSync } from "node:fs";
import { basename, resolve } from "node:path";

const MAX_ROWS = 180;
const MAX_RECORD_BYTES = 64 * 1024;
const MAX_REPLY_BYTES = 2 * 1024 * 1024;
const PLOCATE_TIMEOUT_MS = 1_200;
const root = resolve(process.env.ASK_FILE_ROOT || process.env.HOME || process.cwd());
const mode = process.env.ASK_FILE_INDEX_MODE || "fff";
let finder = null;
let ready = false;
let startupFinished = false;
let warmingMessage = null;
let activePlocate = null;
let queuedPlocate = null;
let shuttingDown = false;

function write(value) {
  try { process.stdout.write(`${JSON.stringify(value)}\n`); } catch { shutdown(); }
}

function reply(message, payload = {}) {
  const value = JSON.stringify({ token: message.token, ...payload });
  if (Buffer.byteLength(value) > MAX_REPLY_BYTES) {
    write({ token: message.token, rows: [], available: false, truncated: true });
    return;
  }
  try { process.stdout.write(`${value}\n`); } catch { shutdown(); }
}

function announceReady(available) { write({ type: "ready", available }); }

function inside(path) {
  const value = resolve(path);
  return value === root || (root === "/" ? value.startsWith("/") : value.startsWith(`${root}/`));
}

function validate(path) {
  if (!path || !inside(path)) return null;
  try {
    const stat = statSync(path);
    if (!stat.isFile()) return null;
    return { path: resolve(path), modifiedMs: stat.mtimeMs };
  } catch { return null; }
}

function startFff() {
  try {
    const created = FileFinder.create({ basePath: root, aiMode: false, disableMmapCache: true,
      disableContentIndexing: true, enableHomeDirScanning: root === resolve(process.env.HOME || process.cwd()) });
    finder = created.ok ? created.value : null;
  } catch { finder = null; }
  if (!finder) { startupFinished = true; announceReady(false); return; }
  Promise.resolve(finder.waitForScan(30_000)).then((result) => {
    ready = Boolean(result && result.ok && result.value !== false);
    startupFinished = true; announceReady(ready);
    if (ready && warmingMessage) {
      const message = warmingMessage; warmingMessage = null; runFff(message);
    }
  }).catch(() => { startupFinished = true; announceReady(false); });
}

function runFff(message) {
  let rows = []; let capped = false;
  try {
    const result = finder.fileSearch(String(message.query || ""), { pageSize: MAX_ROWS });
    if (!result.ok) { reply(message, { rows: [], available: false }); return; }
    capped = Number(result.value.totalMatched || 0) > result.value.items.length;
    rows = result.value.items.map((item, index) => {
      const path = resolve(root, item.relativePath);
      const score = result.value.scores?.[index] || {};
      const metadata = validate(path);
      if (!metadata) return null;
      return {
        ...metadata,
        path, name: item.fileName || basename(path),
        score: { total: Number(score.total) || 0, baseScore: Number(score.baseScore) || 0,
          filenameBonus: Number(score.filenameBonus) || 0,
          exactMatch: score.exactMatch === true, matchType: String(score.matchType || "fuzzy") },
      };
    }).filter(Boolean);
  } catch { reply(message, { rows: [], available: false }); return; }
  reply(message, { rows: rows.slice(0, MAX_ROWS), available: true, capped });
}

function terminatePlocate(state, reason) {
  if (!state || state.closed) return;
  if (reason) state.stopReason = reason;
  try { state.child.kill("SIGTERM"); } catch {}
  if (!state.killTimer) state.killTimer = setTimeout(() => {
    if (!state.closed) { try { state.child.kill("SIGKILL"); } catch {} }
  }, 250);
}

function finishPlocate(state, code, signal) {
  if (state.closed) return;
  state.closed = true;
  if (state.timer) clearTimeout(state.timer);
  if (state.killTimer) clearTimeout(state.killTimer);
  if (activePlocate === state) activePlocate = null;
  if (!state.canceled) {
    const truncated = state.overflow || state.reader.incomplete;
    if (state.stopReason === "capped") {
      reply(state.message, { rows: state.rows, available: true, capped: true });
    } else if (state.stopReason === "timeout") {
      reply(state.message, { rows: state.rows, available: false });
    } else if (truncated || state.stopReason || code !== 0) {
      reply(state.message, { rows: state.rows, available: false, truncated });
    } else {
      reply(state.message, { rows: state.rows, available: true, capped: false });
    }
  }
  if (queuedPlocate && !shuttingDown) {
    const next = queuedPlocate; queuedPlocate = null; startPlocate(next);
  }
}

function consumePlocate(state, chunk) {
  if (state.closed || state.stopReason) return;
  for (const path of state.reader.read(chunk)) {
    if (path === null) { state.overflow = true; terminatePlocate(state, "overflow"); return; }
    const item = validate(path);
    if (!item || state.seen.has(item.path)) continue;
    if (state.rows.length === MAX_ROWS) { terminatePlocate(state, "capped"); return; }
    state.seen.add(item.path);
    state.rows.push(item);
  }
}

function startPlocate(message) {
  if (shuttingDown) return;
  let child;
  try {
    // The worker itself is a process-group leader owned by the coordinator.
    // Keeping plocate non-detached makes the descendant part of that group.
    child = spawn("plocate", ["--null", "--ignore-case", "--", String(message.query || "")], {
      stdio: ["ignore", "pipe", "ignore"], detached: false,
    });
  } catch { reply(message, { rows: [], available: false }); return; }
  const state = { message, child, rows: [], seen: new Set(), reader: new NulReader(MAX_REPLY_BYTES, MAX_RECORD_BYTES),
    overflow: false, stopReason: "", canceled: false, closed: false, timer: null, killTimer: null };
  activePlocate = state;
  child.stdout?.on("data", (chunk) => consumePlocate(state, chunk));
  const fail = () => terminatePlocate(state, "failed");
  child.stdout?.on("error", fail);
  child.once("error", fail);
  child.once("close", (code, signal) => finishPlocate(state, code, signal));
  if (!child.stdout) fail();
  state.timer = setTimeout(() => terminatePlocate(state, "timeout"), PLOCATE_TIMEOUT_MS);
}

function queuePlocate(message) {
  if (!activePlocate) { startPlocate(message); return; }
  queuedPlocate = message;
  activePlocate.canceled = true;
  terminatePlocate(activePlocate, "replaced");
}

if (mode === "plocate") announceReady(true);
else startFff();

const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", (line) => {
  let message; try { message = JSON.parse(line); } catch { return; }
  if (!message || !message.token) return;
  if (mode === "plocate") { queuePlocate(message); return; }
  if (!startupFinished || !ready) { warmingMessage = message; return; }
  runFff(message);
});

async function shutdown() {
  if (shuttingDown) return;
  shuttingDown = true; queuedPlocate = null;
  input.close();
  const state = activePlocate;
  if (state) {
    state.canceled = true; terminatePlocate(state, "shutdown");
    // Reap a TERM-ignoring descendant before the coordinator's group deadline.
    setTimeout(() => {
      if (!state.closed) { try { state.child.kill("SIGKILL"); } catch {} }
    }, 100);
    await Promise.race([
      new Promise((resolveClose) => state.child.once("close", resolveClose)),
      new Promise((resolveWait) => setTimeout(resolveWait, 600)),
    ]);
  }
  try { finder?.destroy(); } catch {}
  process.exit(0);
}
process.stdout.on("error", shutdown);
input.on("close", shutdown);
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
