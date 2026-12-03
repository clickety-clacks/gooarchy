import { accessSync, statSync, constants } from "node:fs";
import { join } from "node:path";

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

function installedExecutable(name, env) {
  return executablePath(name, env.PATH)
    || (env.HOME ? executablePath(join(env.HOME, ".local", "bin", name), "") : "");
}

export function resolveExecutable(agent, env = process.env) {
  const key = agent === "codex" ? "CODEX_PATH" : "CLAUDE_CODE_EXECUTABLE";
  const override = env[key]?.trim();
  const path = override ? executablePath(override, env.PATH) : installedExecutable(agent, env);
  if (path) return path;

  const name = agent === "codex" ? "Codex" : "Claude Code";
  if (override)
    throw new Error(`${name} could not be launched: the configured executable in ${key} is missing or not executable. Correct or unset ${key}, then retry.`);
  if (agent === "codex")
    throw new Error("Codex is missing from PATH and ~/.local/bin. Install the Arch package with sudo pacman -S openai-codex, then retry.");
  throw new Error("Claude Code is missing from PATH and ~/.local/bin. Install it from https://code.claude.com/docs/en/setup, then retry.");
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
    const path = installedExecutable("claude-agent-acp", env);
    if (path) return [path];
    throw new Error('Claude ACP adapter is missing. Install npm with sudo pacman -S npm if needed, then run npm install --prefix "$HOME/.local" -g @agentclientprotocol/claude-agent-acp and retry.');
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
