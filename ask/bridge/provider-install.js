import { spawnSync } from "node:child_process";
import { closeSync, mkdirSync, openSync } from "node:fs";
import { join } from "node:path";
import {
  providerInstallPlan, providerReadiness, providerRuntimeDirectory, resolveHarness,
} from "./harness-policy.js";

function install(agent) {
  const prefix = providerRuntimeDirectory();
  if (!prefix) throw new Error("Gooarchy Ask needs HOME or XDG_DATA_HOME for its provider runtime.");
  mkdirSync(prefix, { recursive: true, mode: 0o700 });
  const lock = openSync(join(prefix, ".install.lock"), "a", 0o600);
  const stdio = ["inherit", "inherit", "inherit", lock];
  try {
    // Lock the shared file description so the installer and npm hold it until they exit.
    const acquired = spawnSync("/usr/bin/flock", ["--exclusive", "3"], { stdio });
    if (acquired.error || acquired.status !== 0)
      throw new Error("Gooarchy Ask could not lock its private provider runtime. Try the install again.", { cause: acquired.error });
    const plan = providerInstallPlan(agent);
    if (!plan) return;
    const { command, env } = plan;
    const result = spawnSync(command[0], command.slice(1), { env, stdio });
    if (result.error) throw result.error;
    if (result.status !== 0) throw new Error("The provider install did not complete. Check the npm output and try again.");
    const readiness = providerReadiness(agent);
    if (readiness.missing.length) throw new Error(readiness.message);
  } finally {
    closeSync(lock);
  }
}

try {
  install(resolveHarness({ ASK_AGENT: process.argv[2] }));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
