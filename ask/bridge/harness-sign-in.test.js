import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const helper = fileURLToPath(new URL("./harness-sign-in.js", import.meta.url));

for (const [harness, setting, status, login] of [
  ["codex", "CODEX_PATH", "login status", "login"],
  ["claude", "CLAUDE_CODE_EXECUTABLE", "auth status", "auth login"],
]) {
  test(`${harness} sign-in uses the configured provider and preserves an existing login`, t => {
    const directory = mkdtempSync(join(tmpdir(), "gooarchy-sign-in-"));
    t.after(() => rmSync(directory, { recursive: true, force: true }));
    const executable = join(directory, "configured CLI");
    const log = join(directory, "calls");
    writeFileSync(executable, `#!/bin/sh
printf '%s\\n' "$*" >> "$CALL_LOG"
if [ "$*" = "${status}" ]; then
  printf 'account details\\n'
  exit "$STATUS_CODE"
fi
printf 'Provider login prompt\\n'
`, { mode: 0o700 });

    function run(statusCode) {
      writeFileSync(log, "");
      return spawnSync(process.execPath, [helper, harness], {
        encoding: "utf8",
        env: { [setting]: executable, CALL_LOG: log, STATUS_CODE: statusCode },
      });
    }

    const signedOut = run("1");
    assert.equal(signedOut.status, 0);
    assert.equal(signedOut.stdout, "Provider login prompt\n");
    assert.equal(readFileSync(log, "utf8"), `${status}\n${login}\n`);

    const signedIn = run("0");
    assert.equal(signedIn.status, 0);
    assert.match(signedIn.stdout, /already signed in/);
    assert.doesNotMatch(signedIn.stdout, /account details/);
    assert.equal(readFileSync(log, "utf8"), `${status}\n`);
  });
}
