import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { resolveHarness, resolveExecutable, resolveAdapter, providerEnvironment, providerInstallPlan } from "./harness-policy.js";

test("a harness must be explicitly selected in Gooarchy Ask", () => {
  assert.throws(() => resolveHarness({}), /Choose a harness/);
  assert.equal(resolveHarness({ ASK_AGENT: "claude" }), "claude");
  assert.equal(resolveHarness({ ASK_AGENT: "codex" }), "codex");
  assert.throws(() => resolveHarness({ ASK_AGENT: "gemini" }), /Choose Codex or Claude/);
});

test("Claude uses a separately installed adapter and honors explicit argv", () => {
  const bin = mkdtempSync(join(tmpdir(), "ask-adapter-"));
  try {
    const env = { PATH: bin, XDG_DATA_HOME: bin };
    assert.throws(() => resolveAdapter("claude", "/", env), /ACP adapter is missing/);
    const runtime = join(bin, "gooarchy", "ask", "runtime", "bin");
    mkdirSync(runtime, { recursive: true });
    const adapter = join(runtime, "claude-agent-acp");
    writeFileSync(adapter, "#!/bin/sh\nexit 0\n", { mode: 0o700 });
    assert.deepEqual(resolveAdapter("claude", "/", env), [adapter]);
    assert.deepEqual(resolveAdapter("claude", "/", {
      ...env, ASK_CLAUDE_ACP_COMMAND: JSON.stringify([adapter, "--flag"]),
      ASK_ACP_COMMAND: '["unused"]',
    }), [adapter, "--flag"]);
    assert.deepEqual(resolveAdapter("claude", "/", {
      ...env, ASK_ACP_COMMAND: JSON.stringify([adapter, "--generic"]),
    }), [adapter, "--generic"]);
    assert.throws(() => resolveAdapter("codex", bin, env), /Reinstall the Gooarchy package/);
  } finally { rmSync(bin, { recursive: true }); }
});

test("private executable lookup preserves explicitly selected system overrides", () => {
  const bin = mkdtempSync(join(tmpdir(), "ask-path-"));
  try {
    const home = join(bin, "home");
    const local = join(home, ".local", "share", "gooarchy", "ask", "runtime", "bin");
    const env = { PATH: bin, HOME: home };
    assert.throws(() => resolveExecutable("codex", env), /provider-install.js codex/);
    writeFileSync(join(bin, "codex"), "#!/bin/sh\nexit 0\n", { mode: 0o700 });
    assert.throws(() => resolveExecutable("codex", env), /provider-install.js codex/);
    const executable = join(bin, "custom-harness");
    writeFileSync(executable, "#!/bin/sh\nexit 0\n", { mode: 0o700 });
    assert.equal(resolveExecutable("codex", { ...env, CODEX_PATH: executable }), executable);
    assert.equal(resolveExecutable("codex", { ...env, CODEX_PATH: "custom-harness" }), executable);
    assert.equal(resolveExecutable("claude", { ...env, CLAUDE_CODE_EXECUTABLE: executable }), executable);
    assert.throws(() => resolveExecutable("codex", { ...env, CODEX_PATH: "/nonexistent/ask-test" }), /configured executable/);
    mkdirSync(local, { recursive: true });
    for (const name of ["codex", "claude", "claude-agent-acp"])
      writeFileSync(join(local, name), "#!/bin/sh\nexit 0\n", { mode: 0o700 });
    assert.equal(resolveExecutable("codex", env), join(local, "codex"));
    assert.equal(resolveExecutable("claude", env), join(local, "claude"));
    assert.deepEqual(resolveAdapter("claude", bin, env), [join(local, "claude-agent-acp")]);
    assert.throws(() => resolveAdapter("claude", bin, {
      ...env, ASK_CLAUDE_ACP_COMMAND: '["missing-adapter"]',
    }), /Correct or unset ASK_CLAUDE_ACP_COMMAND/);
  } finally { rmSync(bin, { recursive: true }); }
});

test("Ask provider launches keep their state separate from the parent process", () => {
  const home = mkdtempSync(join(tmpdir(), "ask-provider-state-"));
  try {
    const env = { HOME: home, XDG_STATE_HOME: join(home, "state"), PATH: "/usr/bin" };
    const codex = providerEnvironment("codex", env);
    const claude = providerEnvironment("claude", env);
    assert.equal(codex.CODEX_HOME, join(home, "state", "gooarchy", "ask", "providers", "codex"));
    assert.equal(claude.CLAUDE_CONFIG_DIR, join(home, "state", "gooarchy", "ask", "providers", "claude"));
    assert.equal(codex.PATH, env.PATH);
    assert.equal(claude.PATH, env.PATH);
    assert.equal(env.CODEX_HOME, undefined);
    assert.equal(env.CLAUDE_CONFIG_DIR, undefined);
    assert.equal(providerEnvironment("codex", codex).CODEX_HOME, codex.CODEX_HOME);
    assert.equal(providerEnvironment("claude", claude).CLAUDE_CONFIG_DIR, claude.CLAUDE_CONFIG_DIR);
    assert.throws(() => providerEnvironment("codex", { ...env, CODEX_HOME: join(home, ".codex") }),
      /CODEX_HOME points to another profile/);
    assert.throws(() => providerEnvironment("claude", { ...env, CLAUDE_CONFIG_DIR: join(home, ".claude") }),
      /CLAUDE_CONFIG_DIR points to another profile/);
  } finally { rmSync(home, { recursive: true }); }
});

test("provider installs use Ask's npm, private prefix, and a child-only script rule", () => {
  const home = mkdtempSync(join(tmpdir(), "ask-install-plan-"));
  try {
    const env = { HOME: home, PATH: "/usr/bin" };
    const { command, env: installEnv } = providerInstallPlan("claude", env);
    assert.equal(command[0], process.execPath);
    assert.match(command[1], /\/node_modules\/npm\/bin\/npm-cli.js$/);
    assert.equal(command[command.indexOf("--prefix") + 1],
      join(home, ".local", "share", "gooarchy", "ask", "runtime"));
    assert.equal(installEnv.npm_config_allow_scripts, "@anthropic-ai/claude-code");
    assert.equal(installEnv.PATH, env.PATH);
    assert.equal(env.npm_config_allow_scripts, undefined);
    assert.throws(() => providerInstallPlan("invalid", env), /Choose Codex or Claude/);
    assert.throws(() => providerInstallPlan("claude",
      { ...env, CLAUDE_CONFIG_DIR: join(home, ".claude") }), /points to another profile/);
    assert.throws(() => providerInstallPlan("claude",
      { ...env, CLAUDE_CODE_EXECUTABLE: join(home, "missing") }), /configured executable/);
    assert.throws(() => providerInstallPlan("claude",
      { ...env, ASK_CLAUDE_ACP_COMMAND: '["/missing-adapter"]' }), /configured by ASK_CLAUDE_ACP_COMMAND/);
    const cliOnly = providerInstallPlan("claude", {
      ...env, ASK_CLAUDE_ACP_COMMAND: JSON.stringify([process.execPath]),
    });
    assert.deepEqual(cliOnly.command.slice(-1), ["@anthropic-ai/claude-code@2.1.335"]);
    assert.equal(providerInstallPlan("claude", {
      ...env, CLAUDE_CODE_EXECUTABLE: process.execPath,
      ASK_CLAUDE_ACP_COMMAND: JSON.stringify([process.execPath]),
    }), null);
  } finally { rmSync(home, { recursive: true }); }
});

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
        env: { ...process.env, HOME: home, XDG_DATA_HOME: "", XDG_STATE_HOME: "",
          CODEX_HOME: "", CLAUDE_CONFIG_DIR: "",
          ASK_ACP_COMMAND: "", ASK_CODEX_ACP_COMMAND: "", ASK_CLAUDE_ACP_COMMAND: "", ...overrides },
        encoding: "utf8", timeout: 10000,
      });
      assert.equal(result.status, 1, result.stderr);
      const event = JSON.parse(result.stdout.trim());
      assert.equal(event.type, "fatal");
      assert.match(event.message, expected);
    }
  } finally { rmSync(home, { recursive: true }); }
});
