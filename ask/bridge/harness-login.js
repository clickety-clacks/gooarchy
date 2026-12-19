#!/usr/bin/env node

// Runs the harness's own login command in the terminal Ask or first-login opened.
// The terminal closes by itself after a successful login.
import { spawnSync } from "node:child_process";
import { readSync } from "node:fs";
import { harnessName, resolveHarness, resolveExecutable } from "./harness-policy.js";

let failure = "";
try {
  const harness = resolveHarness({ ASK_AGENT: process.argv[2] });
  const args = harness === "codex" ? ["login"] : ["auth", "login"];
  console.log(`Signing in to ${harnessName(harness)} (${[harness, ...args].join(" ")})\n`);
  const login = spawnSync(resolveExecutable(harness), args, { stdio: "inherit" });
  if (login.error) failure = login.error.message;
  else if (login.status !== 0) failure = `${harnessName(harness)} sign-in did not finish.`;
} catch (error) {
  failure = error.message;
}
if (failure) {
  console.error(`\n${failure}\nPress Enter to close this window.`);
  try { readSync(0, Buffer.alloc(1)); } catch {}
  process.exitCode = 1;
}
