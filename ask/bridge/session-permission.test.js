import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

const bridge = fileURLToPath(new URL("./bridge.js", import.meta.url));
const adapter = `
  const readline = require("node:readline");
  const input = readline.createInterface({ input: process.stdin });
  let currentMode = process.env.TEST_CLAUDE ? "acceptEdits" : "full";
  input.on("line", line => {
    const { id, method, params } = JSON.parse(line);
    if (id === undefined) return;
    const reply = result => console.log(JSON.stringify({ jsonrpc: "2.0", id, result }));
    if (method === "initialize") return reply({ protocolVersion: 1, agentCapabilities: {} });
    if (method === "session/new") {
      const modes = process.env.TEST_MODES === "missing" ? undefined : {
        currentModeId: currentMode,
        availableModes: process.env.TEST_CLAUDE ? [
          { id: "acceptEdits", name: "Accept edits", _meta: { kind: "standard" } },
          ...(process.env.TEST_MODES === "only-edits" ? [] :
            [{ id: "default", name: "Ask", _meta: { kind: "standard" } }]),
        ] : [
          { id: "full", name: "Full access", _meta: { kind: "full_access" } },
          { id: "safe", name: "Ask", _meta: { kind: "standard" } },
        ],
      };
      return reply({ sessionId: "fixture", modes });
    }
    if (method === "session/set_mode" && process.env.TEST_MODES === "reject") {
      return console.log(JSON.stringify({ jsonrpc: "2.0", id, error: {
        code: -32602, message: "Fixture adapter rejected permission mode",
      }}));
    }
    if (method === "session/set_mode" && process.env.TEST_MODES === "other") {
      console.log(JSON.stringify({ jsonrpc: "2.0", method: "session/update", params: {
        sessionId: "fixture", update: { sessionUpdate: "current_mode_update", currentModeId: "acceptEdits" } } }));
      return reply({});
    }
    if (method === "session/set_mode") currentMode = params.modeId;
    if (method === "session/prompt") {
      if (process.env.TEST_CLAUDE && currentMode !== "default") {
        return console.log(JSON.stringify({ jsonrpc: "2.0", id, error: {
          code: -32602, message: "Prompt arrived without Claude default mode",
        }}));
      }
      return reply({ stopReason: "end_turn" });
    }
    reply({});
  });
`;

async function runSession(modes, harness = "codex") {
  const child = spawn(process.execPath, [bridge], {
    env: {
      HOME: "/",
      PATH: process.env.PATH,
      ASK_CWD: "/",
      ASK_AGENT: harness,
      ASK_PERMISSION_MODE: "permission",
      CODEX_PATH: process.execPath,
      CLAUDE_CODE_EXECUTABLE: process.execPath,
      ASK_ACP_COMMAND: JSON.stringify([process.execPath, "-e", adapter]),
      TEST_MODES: modes,
      ...(harness === "claude" ? { TEST_CLAUDE: "1" } : {}),
    },
  });
  const events = [];
  const exit = once(child, "exit");
  const output = createInterface({ input: child.stdout });
  for await (const line of output) {
    const event = JSON.parse(line);
    events.push(event);
    if (event.type === "ready") child.stdin.write('{"type":"prompt","text":"fixture"}\n');
    if (event.type === "done" || event.type === "fatal" || event.type === "error") child.stdin.end('{"type":"close"}\n');
  }
  await exit;
  return events;
}

test("an adapter that cannot enforce Ask never becomes ready or receives a prompt", { timeout: 10000 }, async () => {
  for (const mode of ["missing", "reject"]) {
    const events = await runSession(mode);
    assert(!events.some(event => event.type === "ready" || event.type === "done"));
    assert.match(events.find(event => event.type === "fatal").message,
      /cannot enforce the selected permission mode|rejected permission mode/);
  }
});

test("a supported permission mode allows the queued prompt after readiness", { timeout: 10000 }, async () => {
  const events = await runSession("available");
  const ready = events.findIndex(event => event.type === "ready");
  const done = events.findIndex(event => event.type === "done");
  assert(ready >= 0 && done > ready);
  assert.equal(events[ready].permissionMode, "permission");
});


test("Claude Ask replaces acceptEdits or blocks readiness", { timeout: 10000 }, async () => {
  const switched = await runSession("available", "claude");
  assert(switched.some(event => event.type === "done"));
  const rejected = await runSession("only-edits", "claude");
  assert(!rejected.some(event => event.type === "ready"));
  assert.match(rejected.find(event => event.type === "fatal").message, /cannot enforce/);
  const replaced = await runSession("other", "claude");
  assert(!replaced.some(event => event.type === "ready"));
  assert.match(replaced.find(event => event.type === "fatal").message, /did not apply/);
});
