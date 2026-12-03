import { spawnSync } from "node:child_process";
import { providerInstallPlan, resolveAdapter, resolveExecutable } from "./harness-policy.js";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const agent = process.argv[2];
try {
  const { command, env } = providerInstallPlan(agent);
  const result = spawnSync(command[0], command.slice(1), { env, stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error("The provider install did not complete. Check the npm output and try again.");
  resolveExecutable(agent);
  resolveAdapter(agent, dirname(fileURLToPath(import.meta.url)));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
