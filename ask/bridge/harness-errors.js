import { harnessName } from "./harness-policy.js";

export function needsSignIn(error) {
  return /authentication required|not logged in|please log in|please login/i.test(String(error?.message || error || ""));
}

export function needsNewSession(error) {
  return needsSignIn(error)
    || /^(?:ACP )?connection closed\.?$/i.test(String(error?.message || error || ""));
}

export function explainHarnessError(error, agent) {
  const message = String(error?.message || error || "Unknown agent error");
  const name = harnessName(agent);
  if (needsSignIn(error))
    return `${name} needs you to sign in. Send your prompt again and Ask opens a terminal for it.`;
  if (/requires? (?:a )?newer|upgrade.*(?:codex|claude)|(?:codex|claude).*outdated/i.test(message))
    return `${name} needs an update. Update the system harness, then send your prompt again. ${message}`;
  if (/^(?:ACP )?connection closed\.?$/i.test(message))
    return `${name} closed the connection. Send your prompt again; if it keeps happening, check that the system harness opens successfully outside Ask.`;
  return message;
}
