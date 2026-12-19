import { test } from "node:test";
import assert from "node:assert/strict";
import { explainHarnessError, needsNewSession } from "./harness-errors.js";

test("missing login explains that Ask opens the sign-in", () => {
  assert.equal(needsNewSession(new Error("Authentication required")), true);
  assert.equal(needsNewSession(new Error("ACP connection closed")), true);
  assert.equal(needsNewSession(new Error("Rate limit exceeded")), false);
  for (const agent of ["codex", "claude"])
    assert.match(explainHarnessError(new Error("Authentication required"), agent),
      /needs you to sign in\. Send your prompt again/);
});
test("outdated harness and closed connection explain next steps", () => {
  assert.match(explainHarnessError(new Error("This model requires a newer version of Codex"), "codex"), /Update the system harness/);
  assert.match(explainHarnessError(new Error("ACP connection closed"), "claude"), /Claude Code closed the connection.*Send your prompt again/);
});
test("unknown failures retain the original useful detail", () => {
  assert.equal(explainHarnessError(new Error("Configured ACP option unavailable: example"), "codex"),
    "Configured ACP option unavailable: example");
});
