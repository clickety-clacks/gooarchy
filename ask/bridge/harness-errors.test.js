import { test } from "node:test";
import assert from "node:assert/strict";
import { explainHarnessError, needsNewSession } from "./harness-errors.js";

test("missing login explains recovery for Gooarchy's provider state", () => {
  assert.equal(needsNewSession(new Error("Authentication required")), true);
  assert.equal(needsNewSession(new Error("ACP connection closed")), true);
  assert.equal(needsNewSession(new Error("Rate limit exceeded")), false);
  for (const agent of ["codex", "claude"])
    assert.match(explainHarnessError(new Error("Authentication required"), agent),
      /needs a login for Gooarchy Ask.*\/usr\/share\/gooarchy\/ask\/README.md/);
});
test("outdated harness and closed connection explain next steps", () => {
  assert.match(explainHarnessError(new Error("This model requires a newer version of Codex"), "codex"), /Update the provider CLI used by Gooarchy Ask/);
  assert.match(explainHarnessError(new Error("ACP connection closed"), "claude"), /Claude Code closed the connection.*Start a new session/);
});
test("unknown failures retain the original useful detail", () => {
  assert.equal(explainHarnessError(new Error("Configured ACP option unavailable: example"), "codex"),
    "Configured ACP option unavailable: example");
});
