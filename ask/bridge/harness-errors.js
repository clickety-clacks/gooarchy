export function needsNewSession(error) {
  return /authentication required|not logged in|please log in|please login|^(?:ACP )?connection closed\.?$/i.test(String(error?.message || error || ""));
}

export function explainHarnessError(error, agent) {
  const message = String(error?.message || error || "Unknown agent error");
  const name = agent === "claude" ? "Claude Code" : "Codex";
  if (/authentication required|not logged in|please log in|please login/i.test(message))
    return `${name} needs a login for Gooarchy Ask. Follow the sign-in steps in /usr/share/gooarchy/ask/README.md, then start a new session.`;
  if (/requires? (?:a )?newer|upgrade.*(?:codex|claude)|(?:codex|claude).*outdated/i.test(message))
    return `${name} needs an update. Update the provider CLI used by Gooarchy Ask, then start a new session. ${message}`;
  if (/^(?:ACP )?connection closed\.?$/i.test(message))
    return `${name} closed the connection. Start a new session. If it happens again, check the provider setup in /usr/share/gooarchy/ask/README.md.`;
  return message;
}
