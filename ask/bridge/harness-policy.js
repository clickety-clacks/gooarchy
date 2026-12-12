import { accessSync, mkdirSync, statSync, constants } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export function resolveHarness(env = process.env) {
  const agent = String(env.ASK_AGENT || "").trim();
  if (!agent)
    throw new Error("Choose a harness in Gooarchy Ask Settings (Ctrl+,), then submit again.");
  if (agent !== "codex" && agent !== "claude")
    throw new Error("Choose Codex or Claude in Gooarchy Ask Settings (Ctrl+,).");
  return agent;
}

function executablePath(executable, path) {
  const candidates = executable.includes("/") ? [executable]
    : (path || "").split(":").filter(Boolean).map(directory => join(directory, executable));
  for (const candidate of candidates) {
    try {
      accessSync(candidate, constants.X_OK);
      if (statSync(candidate).isFile()) return candidate;
    } catch {}
  }
  return "";
}

export function providerRuntimeDirectory(env = process.env) {
  const dataHome = env.XDG_DATA_HOME || (env.HOME && join(env.HOME, ".local", "share"));
  return dataHome ? resolve(dataHome, "gooarchy", "ask", "runtime") : "";
}

function runtimeExecutable(name, env) {
  const directory = providerRuntimeDirectory(env);
  return directory ? executablePath(join(directory, "bin", name), "") : "";
}

function runtimeRecovery(name, agent) {
  const error = new Error(`${name} is missing from Gooarchy Ask's runtime. Run node /usr/share/gooarchy/ask/bridge/provider-install.js ${agent} and retry.`);
  error.code = "ASK_PROVIDER_RUNTIME_MISSING";
  return error;
}

export function providerInstallPlan(agent, env = process.env) {
  agent = resolveHarness({ ASK_AGENT: agent });
  const { missing } = providerReadiness(agent, env);
  if (!missing.length) return null;
  const prefix = providerRuntimeDirectory(env);
  if (!prefix) throw new Error("Gooarchy Ask needs HOME or XDG_DATA_HOME for its provider runtime.");
  const npm = fileURLToPath(new URL("./node_modules/npm/bin/npm-cli.js", import.meta.url));
  const packages = [];
  if (missing.includes("cli"))
    packages.push(agent === "codex" ? "@openai/codex@0.153.4" : "@anthropic-ai/claude-code@2.1.335");
  if (missing.includes("adapter"))
    packages.push("@agentclientprotocol/claude-agent-acp@0.114.0");
  return {
    command: [process.execPath, npm, "install", "--global", "--prefix", prefix,
      "--cache", join(prefix, ".npm-cache"), "--no-audit", "--no-fund", ...packages],
    env: agent === "claude" ? { ...env, npm_config_allow_scripts: "@anthropic-ai/claude-code" } : env,
  };
}

export function providerEnvironment(agent, env = process.env) {
  agent = resolveHarness({ ASK_AGENT: agent });
  const stateHome = env.XDG_STATE_HOME || (env.HOME && join(env.HOME, ".local", "state"));
  if (!stateHome) throw new Error("Gooarchy Ask needs HOME or XDG_STATE_HOME for its provider state.");
  const state = resolve(stateHome, "gooarchy", "ask", "providers", agent);
  const key = agent === "codex" ? "CODEX_HOME" : "CLAUDE_CONFIG_DIR";
  if (env[key] && resolve(env[key]) !== state)
    throw new Error(`${key} points to another profile. Unset it in the Gooarchy Ask launch environment to use Ask's private login.`);
  try {
    mkdirSync(state, { recursive: true, mode: 0o700 });
  } catch (error) {
    throw new Error(`Gooarchy Ask could not prepare its private provider state: ${error.message}`, { cause: error });
  }
  // Login and ACP use the same store without sharing the terminal's provider state.
  return agent === "codex"
    ? { ...env, [key]: state }
    : { ...env, [key]: state, DISABLE_UPDATES: "1" };
}

export function resolveExecutable(agent, env = process.env) {
  const key = agent === "codex" ? "CODEX_PATH" : "CLAUDE_CODE_EXECUTABLE";
  const override = env[key]?.trim();
  const path = override ? executablePath(override, env.PATH) : runtimeExecutable(agent, env);
  if (path) return path;

  const name = agent === "codex" ? "Codex" : "Claude Code";
  if (override)
    throw new Error(`${name} could not be launched: the configured executable in ${key} is missing or not executable. Correct or unset ${key}, then retry.`);
  throw runtimeRecovery(name, agent);
}

export function resolveAdapter(agent, bridgeDirectory, env = process.env) {
  const specificKey = agent === "codex" ? "ASK_CODEX_ACP_COMMAND" : "ASK_CLAUDE_ACP_COMMAND";
  const key = env[specificKey]?.trim() ? specificKey : "ASK_ACP_COMMAND";
  const raw = env[key]?.trim();
  if (!raw && agent === "codex") {
    const path = executablePath(join(bridgeDirectory, "node_modules", ".bin", "codex-acp"), "");
    if (path) return [path];
    throw new Error("The packaged Codex ACP adapter is missing or not executable. Reinstall the Gooarchy package, then retry.");
  }
  if (!raw) {
    const path = runtimeExecutable("claude-agent-acp", env);
    if (path) return [path];
    throw runtimeRecovery("Claude ACP adapter", agent);
  }

  let command;
  try { command = JSON.parse(raw); }
  catch { throw new Error(`${key} must be a JSON array of arguments.`); }
  if (!Array.isArray(command) || !command.length
      || command.some(argument => typeof argument !== "string" || !argument.trim()))
    throw new Error(`${key} must be a non-empty JSON array of non-empty strings.`);

  const executable = executablePath(command[0], env.PATH);
  if (executable) return [executable, ...command.slice(1)];
  throw new Error(`The ACP adapter configured by ${key} (${command[0]}) is missing or not executable. Correct or unset ${key}, then retry.`);
}

export function providerReadiness(agent, env = process.env) {
  agent = resolveHarness({ ASK_AGENT: agent });
  const childEnv = providerEnvironment(agent, env);
  const directory = dirname(fileURLToPath(import.meta.url));
  const missing = [];
  let message = "";
  function probe(component, resolve) {
    try {
      return resolve();
    } catch (error) {
      if (error.code !== "ASK_PROVIDER_RUNTIME_MISSING") throw error;
      missing.push(component);
      message ||= error.message;
      return null;
    }
  }
  const adapter = probe("adapter", () => resolveAdapter(agent, directory, env));
  const executable = probe("cli", () => resolveExecutable(agent, env));
  return { executable, adapter, env: childEnv, missing, message };
}
