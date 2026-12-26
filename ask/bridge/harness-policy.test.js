import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";

test("startup failures reach the popup as structured fatal events", () => {
  const home = mkdtempSync(join(tmpdir(), "ask-startup-"));
  try {
    for (const [overrides, expected] of [
      [{ ASK_AGENT: "" }, /Choose a harness/],
      [{ ASK_AGENT: "claude", PATH: "" }, /ACP adapter is missing/],
      [{ ASK_AGENT: "gemini" }, /Choose Codex or Claude/],
      [{ ASK_AGENT: "codex", CODEX_PATH: "/nonexistent/ask-test" }, /configured executable/],
      [{ ASK_AGENT: "codex", ASK_CODEX_ACP_COMMAND: "invalid" }, /JSON array/],
    ]) {
      const result = spawnSync(process.execPath, [new URL("bridge.js", import.meta.url).pathname], {
        env: { ...process.env, HOME: home, ASK_ACP_COMMAND: "", ASK_CODEX_ACP_COMMAND: "", ASK_CLAUDE_ACP_COMMAND: "", ...overrides },
        encoding: "utf8", timeout: 10000,
      });
      assert.equal(result.status, 1, result.stderr);
      const event = JSON.parse(result.stdout.trim());
      assert.equal(event.type, "fatal");
      assert.match(event.message, expected);
    }
  } finally { rmSync(home, { recursive: true }); }
});
