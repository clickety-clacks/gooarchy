import { accessSync, mkdirSync, statSync, constants } from "node:fs";
import { join, resolve } from "node:path";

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

function runtimeExecutable(name, env) {
  const dataHome = env.XDG_DATA_HOME || (env.HOME && join(env.HOME, ".local", "share"));
  return dataHome ? executablePath(join(dataHome, "gooarchy", "ask", "runtime", "bin", name), "") : "";
}

const runtimePrefix = '${XDG_DATA_HOME:-$HOME/.local/share}/gooarchy/ask/runtime';
const codexInstall = `npm install --prefix "${runtimePrefix}" -g @openai/codex`;
const claudeInstall = `npm_config_allow_scripts=@anthropic-ai/claude-code npm install --prefix "${runtimePrefix}" -g @anthropic-ai/claude-code @agentclientprotocol/claude-agent-acp`;

function runtimeRecovery(name, command) {
  return `${name} is missing from Gooarchy Ask's runtime. With npm available, run ${command} and retry.`;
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
  throw new Error(runtimeRecovery(name, agent === "codex" ? codexInstall : claudeInstall));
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
    throw new Error(runtimeRecovery("Claude ACP adapter", claudeInstall));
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
