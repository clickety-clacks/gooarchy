#!/usr/bin/env node

// Reports whether a harness is installed, signed in and responding, as one
// JSON line. It asks the harness's own status command and never starts a model
// turn. Account details in that command's output are not passed on.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { findExecutable, harnessName, resolveHarness, resolveExecutable, resolveAdapter } from "./harness-policy.js";

const replyTimeout = 10000;

function run(executable, args) {
  return new Promise((resolve) => {
    const child = spawn(executable, args, { stdio: ["ignore", "pipe", "pipe"], timeout: replyTimeout, killSignal: "SIGKILL" });
    let stdout = "", stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("error", (error) => resolve({ code: null, stdout, stderr: error.message }));
    child.on("close", (code) => resolve({ code, stdout, stderr }));
  });
}

// "codex login status" only looks for an OpenAI login. A configured provider
// may not need one, so ask the same question the ACP adapter asks before a session.
function codexAccountStatus(executable) {
  return new Promise((resolve) => {
    const child = spawn(executable, ["app-server"], { stdio: ["pipe", "pipe", "ignore"], timeout: replyTimeout, killSignal: "SIGKILL" });
    const send = (message) => child.stdin.write(`${JSON.stringify(message)}\n`);
    child.stdin.on("error", () => {});
    child.on("error", () => resolve("unresponsive"));
    child.on("close", () => resolve("unresponsive"));
    createInterface({ input: child.stdout }).on("line", (line) => {
      let reply;
      try { reply = JSON.parse(line); } catch { return; }
      if (reply.id === 1) {
        if (reply.error) {
          resolve("unresponsive");
          child.kill();
          return;
        }
        send({ method: "initialized" });
        send({ id: 2, method: "account/read", params: { refreshToken: false } });
      } else if (reply.id === 2) {
        // A failed account read is not evidence that the user needs to sign in.
        resolve(!reply.result ? "unresponsive"
          : reply.result.requiresOpenaiAuth && !reply.result.account ? "signed-out" : "ready");
        child.kill();
      }
    });
    send({ id: 1, method: "initialize", params: { clientInfo: { name: "gooarchy-ask", version: "1" } } });
  });
}

async function codexStatus(executable) {
  const result = await run(executable, ["login", "status"]);
  if (result.code === 0) return "ready";
  if (!/not logged in/i.test(result.stdout + result.stderr)) return "unresponsive";
  // With DEFAULT_AUTH_REQUEST the adapter signs itself in.
  if (process.env.DEFAULT_AUTH_REQUEST) return "ready";
  return codexAccountStatus(executable);
}

async function claudeStatus(executable) {
  // --json also makes a Claude Code too old for "auth status" reject the
  // command instead of treating it as a prompt.
  const result = await run(executable, ["auth", "status", "--json"]);
  try {
    const { loggedIn } = JSON.parse(result.stdout);
    if (typeof loggedIn === "boolean") return loggedIn ? "ready" : "signed-out";
  } catch {}
  return "unresponsive";
}

async function readiness(harness) {
  const name = harnessName(harness);
  const executable = findExecutable(harness);
  if (!executable) {
    // An explicit executable override has its own, more specific message.
    const override = process.env[harness === "codex" ? "CODEX_PATH" : "CLAUDE_CODE_EXECUTABLE"];
    if (override) resolveExecutable(harness);
    const install = harness === "codex" ? "Install the openai-codex package"
      : "Install it from https://code.claude.com/docs/en/setup";
    return { status: "missing", message: `${name} is not installed. ${install}, then check again.` };
  }
  resolveAdapter(harness, dirname(fileURLToPath(import.meta.url)));
  const status = await (harness === "codex" ? codexStatus : claudeStatus)(executable);
  return { status, message: {
    ready: `${name} is installed, signed in and responding.`,
    "signed-out": `${name} is installed but not signed in.`,
    unresponsive: `${name} is installed but did not answer a status check. Open it in a terminal to see why, or update it.`,
  }[status] };
}

let result;
try {
  result = await readiness(resolveHarness({ ASK_AGENT: process.argv[2] }));
} catch (error) {
  result = { status: "missing", message: error.message };
}
process.stdout.write(`${JSON.stringify(result)}\n`);
