#!/usr/bin/env node

import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { Readable, Writable } from "node:stream";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";
import { resolveHarness, resolveExecutable, resolveAdapter } from "./harness-policy.js";
import { explainHarnessError, needsNewSession, needsSignIn } from "./harness-errors.js";
import { agentModeFor } from "./permission-mode.js";
import {
  ClientSideConnection,
  PROTOCOL_VERSION,
  ndJsonStream,
} from "@agentclientprotocol/sdk";

const here = dirname(fileURLToPath(import.meta.url));
const catalogOnly = process.argv[2] === "--model-catalog";
function startupValue(resolve) {
  try { return resolve(); }
  catch (error) {
    emit({ type: "fatal", message: error.message });
    process.exit(1);
  }
}
const agentName = startupValue(() => resolveHarness(catalogOnly
  ? { ASK_AGENT: process.argv[3] } : process.env));
const agentCommand = startupValue(() => resolveAdapter(agentName, here));
const cwd = process.env.ASK_CWD || process.env.HOME || process.cwd();
let permissionMode = process.env.ASK_PERMISSION_MODE === "yolo" ? "yolo" : "permission";

async function setPermissionMode(mode) {
  if (!sessionReady) throw new Error("ACP session is not ready");
  const nextMode = mode === "yolo" ? "yolo" : "permission";
  await applyAgentMode(nextMode);
  permissionMode = nextMode;
}

async function applyAgentMode(mode) {
  const modeId = agentModeFor(mode, sessionModes, agentName);
  if (!modeId)
    throw new Error("This adapter cannot enforce the selected permission mode. Choose a supported mode or harness in Settings (Ctrl+,).");
  if (sessionModes?.currentModeId === modeId) return;
  const previous = sessionModes.currentModeId;
  // An adapter that applied another mode reports it before it answers.
  sessionModes.currentModeId = modeId;
  try {
    await connection.setSessionMode({ sessionId, modeId });
  } catch (error) {
    sessionModes.currentModeId = previous;
    throw error;
  }
  if (sessionModes.currentModeId !== modeId)
    throw new Error("The harness did not apply the selected permission mode. Choose another mode or harness in Settings (Ctrl+,).");
}

function emit(event) {
  process.stdout.write(`${JSON.stringify(event)}\n`);
}

function messageText(content) {
  if (!content) return "";
  if (typeof content === "string") return content;
  if (content.type === "text") return content.text || "";
  return "";
}

function flatOptions(options) {
  const result = [];
  for (const option of options || []) {
    if (Array.isArray(option.options)) result.push(...option.options);
    else result.push(option);
  }
  return result;
}

function configOption(options, category, id) {
  return (options || []).find(option => option.type === "select"
    && (option.category === category || option.id === id));
}

function modelChoices(options) {
  const model = configOption(options, "model", "model");
  const choices = new Map();
  for (const option of flatOptions(model?.options)) {
    if (typeof option.value !== "string" || !option.value || choices.has(option.value)) continue;
    choices.set(option.value, { label: option.name || option.value, value: option.value });
  }
  return [...choices.values()];
}

function matchingValue(config, wanted) {
  if (!wanted) return "";
  const option = flatOptions(config?.options).find(candidate => candidate.value === wanted);
  return option?.value || "";
}

async function applyRequestedModel(configOptions) {
  if (process.env.ASK_INSPECT_CONFIG === "1")
    emit({ type: "config_options", configOptions });
  const requests = [
    { wanted: process.env.ASK_MODEL, id: "model", category: "model", label: "model" },
    { wanted: process.env.ASK_REASONING_EFFORT,
      id: "reasoning_effort", category: "thought_level", label: "thinking level" },
  ];
  for (const request of requests) {
    if (!request.wanted) continue;
    const config = configOption(configOptions, request.category, request.id);
    const value = matchingValue(config, request.wanted);
    if (!config || !flatOptions(config.options).length)
      throw new Error(`The adapter did not report ${request.label} choices. Retry, or use the harness default in Ask Settings (Ctrl+,).`);
    if (!value) {
      throw new Error(`The saved ${request.label} (${request.wanted}) is unavailable. Choose another value or the harness default in Ask Settings (Ctrl+,).`);
    }
    const response = await connection.setSessionConfigOption({
      sessionId,
      configId: config.id,
      value,
    });
    configOptions = response.configOptions || configOptions;
    if (process.env.ASK_INSPECT_CONFIG === "1")
      emit({ type: "config_options", configOptions });
  }
}

const childEnvironment = { ...process.env, HUGINN_INTERNAL: "1" };
// A settings lookup may use an existing authenticated harness, but must not
// trigger codex-acp's optional automatic login during session setup.
if (catalogOnly) delete childEnvironment.DEFAULT_AUTH_REQUEST;
// ACP is the transport adapter; the installed system harness owns execution.
// Explicit deployment overrides retain precedence. Never silently use the
// adapter's transitive harness dependency when the system install is absent.
if (agentName === "codex")
  childEnvironment.CODEX_PATH = startupValue(() => resolveExecutable(agentName));
else
  childEnvironment.CLAUDE_CODE_EXECUTABLE = startupValue(() => resolveExecutable(agentName));
const child = spawn(agentCommand[0], agentCommand.slice(1), {
  cwd,
  env: childEnvironment,
  stdio: ["pipe", "pipe", "pipe"],
});

child.stderr.setEncoding("utf8");
child.stderr.on("data", (chunk) => {
  if (catalogOnly) return;
  for (const line of String(chunk).split("\n")) {
    if (line.trim()) emit({ type: "diagnostic", text: line.trim() });
  }
});

const pendingPermissions = new Map();
let permissionSequence = 0;
let sessionId = null;
let sessionReady = false;
let connection = null;
let sessionModes = null;
let turnRunning = false;
let steeringSupported = false;
let imagePromptSupported = false;
let shuttingDown = false;
let childExitResolve;
const childExited = new Promise((resolve) => { childExitResolve = resolve; });

const client = {
  sessionUpdate(params) {
    if (catalogOnly) return Promise.resolve();
    const update = params.update || {};
    switch (update.sessionUpdate) {
      case "current_mode_update":
        if (sessionModes) sessionModes.currentModeId = update.currentModeId;
        break;
      case "agent_message_chunk": {
        const text = messageText(update.content);
        if (text) emit({ type: "text", text, messageId: update.messageId || "" });
        break;
      }
      case "tool_call":
      case "tool_call_update":
        emit({
          type: "tool",
          id: update.toolCallId || "",
          title: update.title || update.name || "Using a tool",
          status: update.status || "in_progress",
        });
        break;
      case "agent_thought_chunk":
        emit({ type: "status", text: "Thinking…" });
        break;
      default:
        break;
    }
    return Promise.resolve();
  },

  requestPermission(params) {
    if (!sessionReady) return Promise.resolve({ outcome: { outcome: "cancelled" } });
    const requestId = `permission-${++permissionSequence}`;
    const title = params.toolCall?.title || params.toolCall?.name || "Use a tool";
    const options = (params.options || []).map((option) => ({
      id: option.optionId,
      label: option.name,
      kind: option.kind,
    }));
    if (permissionMode === "yolo") {
      const option = options.find((item) => item.kind === "allow_once");
      if (option) {
        emit({ type: "status", text: `YOLO · ${title}` });
        return Promise.resolve({ outcome: { outcome: "selected", optionId: option.id } });
      }
      return Promise.resolve({ outcome: { outcome: "cancelled" } });
    }
    emit({ type: "permission", id: requestId, title, options });
    return new Promise((resolve) => {
      pendingPermissions.set(requestId, { resolve, options });
    });
  },
};

async function start() {
  const stream = ndJsonStream(
    Writable.toWeb(child.stdin),
    Readable.toWeb(child.stdout),
  );
  connection = new ClientSideConnection(() => client, stream);
  const initialized = await connection.initialize({
    protocolVersion: PROTOCOL_VERSION,
    clientCapabilities: { session: { configOptions: {} } },
  });
  steeringSupported = initialized?._meta?.steering?.supported === true;
  imagePromptSupported = initialized?.agentCapabilities
    ?.promptCapabilities?.image === true;
  const session = await connection.newSession({ cwd, mcpServers: [] });
  sessionId = session.sessionId;
  if (catalogOnly) {
    if (!shuttingDown) emit({ type: "model_catalog", models: modelChoices(session.configOptions) });
    return;
  }
  sessionModes = session.modes || null;
  await applyAgentMode(permissionMode);
  await applyRequestedModel(session.configOptions || []);
  sessionReady = true;
  emit({
    type: "ready",
    agent: agentName,
    sessionId,
    capabilities: initialized.agentCapabilities || {},
    steeringSupported,
    imagePromptSupported,
    permissionMode,
  });
}

function promptContent(text, images) {
  const content = [];
  if (text) content.push({ type: "text", text });
  for (const image of images || []) {
    content.push({
      type: "image",
      data: String(image?.data || ""),
      mimeType: String(image?.mimeType || ""),
    });
  }
  return content;
}

async function prompt(text, images) {
  if (!sessionReady) throw new Error("ACP session is not ready");
  if (turnRunning) throw new Error("The agent is already handling a prompt");
  if (images?.length && !imagePromptSupported)
    throw new Error("The current agent does not support image input");
  const content = promptContent(text, images);
  if (content.length === 0) throw new Error("The prompt is empty");
  turnRunning = true;
  emit({ type: "status", text: "Thinking…" });
  try {
    const response = await connection.prompt({
      sessionId,
      prompt: content,
    });
    emit({ type: "done", stopReason: response.stopReason || "end_turn" });
  } finally {
    turnRunning = false;
  }
}

async function steer(text) {
  if (!sessionReady) throw new Error("ACP session is not ready");
  if (!turnRunning) throw new Error("There is no active turn to steer");
  if (!steeringSupported) throw new Error("This ACP agent does not support steering");
  const response = await connection.request("_session/steering", {
    sessionId,
    prompt: [{ type: "text", text }],
  });
  const outcome = response?.outcome || "failed";
  if (outcome === "failed") throw new Error("The agent could not apply the steering prompt");
  emit({ type: "steered", outcome });
}

function answerPermission(message) {
  const pending = pendingPermissions.get(message.id);
  if (!pending) return;
  pendingPermissions.delete(message.id);
  const wantedKind = message.allow ? "allow_once" : "reject_once";
  const option = pending.options.find((item) => item.kind === wantedKind);
  if (option) {
    pending.resolve({ outcome: { outcome: "selected", optionId: option.id } });
  } else {
    pending.resolve({ outcome: { outcome: "cancelled" } });
  }
  emit({ type: "status", text: message.allow ? "Working…" : "Tool denied" });
}

function allowAllPendingPermissions() {
  for (const [id, pending] of pendingPermissions.entries()) {
    const option = pending.options.find((item) => item.kind === "allow_once");
    pendingPermissions.delete(id);
    pending.resolve(option
      ? { outcome: { outcome: "selected", optionId: option.id } }
      : { outcome: { outcome: "cancelled" } });
  }
}

async function shutdown() {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const { resolve } of pendingPermissions.values()) {
    resolve({ outcome: { outcome: "cancelled" } });
  }
  pendingPermissions.clear();
  const delay = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
  // Bound graceful ACP close before signalling the child. Remain alive long
  // enough to reap it; a detached kill timer cannot help after bridge exit.
  try {
    if (connection && sessionId)
      await Promise.race([connection.closeSession({ sessionId }), delay(350)]);
  } catch {}
  if (child.exitCode === null && child.signalCode === null) child.kill("SIGTERM");
  await Promise.race([childExited, delay(500)]);
  if (child.exitCode === null && child.signalCode === null) {
    child.kill("SIGKILL");
    await Promise.race([childExited, delay(150)]);
  }
}

function receiveInput(line) {
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    emit({ type: "error", message: "Invalid UI command" });
    return;
  }
  if (message.type === "prompt") {
    prompt(String(message.text || ""), Array.isArray(message.images) ? message.images : [])
      .catch((error) => {
        turnRunning = false;
        const fatal = needsNewSession(error);
        emit({ type: fatal ? "fatal" : "error", message: explainHarnessError(error, agentName),
          signInRequired: needsSignIn(error) });
        if (fatal) shutdown().finally(() => process.exit(1));
      });
  } else if (message.type === "steer") {
    steer(String(message.text || "")).catch((error) => {
      emit({ type: "steering_error", message: error.message || String(error) });
    });
  } else if (message.type === "permission") {
    answerPermission(message);
  } else if (message.type === "permission_mode") {
    setPermissionMode(message.mode).then(() => {
      if (permissionMode === "yolo") allowAllPendingPermissions();
      emit({ type: "permission_mode", mode: permissionMode });
    }).catch((error) => {
      emit({
        type: "permission_mode_error",
        mode: permissionMode,
        message: `Could not change permission mode: ${error.message}`,
      });
    });
  } else if (message.type === "cancel" && connection && sessionId) {
    connection.cancel({ sessionId }).catch(() => {});
  } else if (message.type === "close") {
    shutdown().finally(() => process.exit(0));
  }
}

if (!catalogOnly) {
  const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
  input.on("line", receiveInput);
  input.on("close", () => shutdown());
}

child.on("exit", (code, signal) => {
  childExitResolve({ code, signal });
  if (!shuttingDown) {
    emit({ type: "fatal", message: `ACP agent exited (${signal || code})` });
    process.exit(code || 0);
  }
});
child.on("error", (error) => {
  emit({ type: "fatal", message: error.message });
  process.exit(1);
});

process.on("SIGTERM", () => shutdown().finally(() => process.exit(0)));
process.on("SIGINT", () => shutdown().finally(() => process.exit(0)));

const catalogTimeout = catalogOnly ? setTimeout(() => {
  emit({ type: "fatal", message: "The harness did not return a model list in time." });
  shutdown().finally(() => process.exit(1));
}, 10000) : null;
start().then(() => {
  if (catalogOnly && !shuttingDown) return shutdown().finally(() => process.exit(0));
}).catch((error) => {
  if (shuttingDown) return;
  emit({ type: "fatal", message: explainHarnessError(error, agentName),
    signInRequired: needsSignIn(error) });
  return shutdown().finally(() => process.exit(1));
}).finally(() => clearTimeout(catalogTimeout));
