import { spawnSync } from "node:child_process";
import { resolveExecutable } from "./harness-policy.js";

const harness = process.argv[2];
if (harness !== "codex" && harness !== "claude") {
  console.error("Choose Codex or Claude to sign in.");
  process.exit(2);
}

const provider = harness === "codex" ? "Codex" : "Claude Code";
const statusArgs = harness === "codex" ? ["login", "status"] : ["auth", "status"];
const loginArgs = harness === "codex" ? ["login"] : ["auth", "login"];
const loginCommand = [harness, ...loginArgs].join(" ");

let executable;
try {
  executable = resolveExecutable(harness);
} catch {
  console.error(`${provider} could not be found. Install it or repair its configured executable, then run "${loginCommand}" in a terminal.`);
  process.exit(127);
}

// Check the provider's exit status without displaying its account metadata.
if (spawnSync(executable, statusArgs, { stdio: "ignore" }).status === 0) {
  console.log(`${provider} is already signed in.`);
} else {
  const login = spawnSync(executable, loginArgs, { stdio: "inherit" });
  if (login.error)
    console.error(`Could not start ${provider} sign-in. Run "${loginCommand}" in a terminal.`);
  process.exitCode = login.status ?? 1;
}
