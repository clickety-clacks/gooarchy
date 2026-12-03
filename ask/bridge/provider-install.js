import { spawnSync } from "node:child_process";
import { providerInstallPlan, providerReadiness } from "./harness-policy.js";

const agent = process.argv[2];
try {
  const plan = providerInstallPlan(agent);
  if (plan) {
    const { command, env } = plan;
    const result = spawnSync(command[0], command.slice(1), { env, stdio: "inherit" });
    if (result.error) throw result.error;
    if (result.status !== 0) throw new Error("The provider install did not complete. Check the npm output and try again.");
    const readiness = providerReadiness(agent);
    if (readiness.missing.length) throw new Error(readiness.message);
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
