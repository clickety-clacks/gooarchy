// Ask's permission mode must reach the agent, not only Ask's own permission
// prompts. Adapters start in their own default mode (codex-acp starts in
// "Approve for me", an automatic reviewer that rejects tools Ask never sees),
// so the bridge sets the session mode to match. Modes are chosen by the
// adapter's advertised kind rather than by id, so adapter renames still work.
// Newer claude-agent-acp versions send the kind only to one other client, so a
// Claude mode without a kind is matched by its Claude Code permission mode name.
const CLAUDE_MODE_KINDS = { default: "standard", bypassPermissions: "full_access" };

export function agentModeFor(permissionMode, sessionModes, harness) {
  const available = sessionModes?.availableModes || [];
  const kindOf = (mode) => mode?._meta?.kind
    ?? (harness === "claude" ? CLAUDE_MODE_KINDS[mode?.id] : undefined);
  if (permissionMode === "yolo")
    return available.find((mode) => kindOf(mode) === "full_access")?.id || null;
  // Claude advertises both default and acceptEdits as standard, but
  // acceptEdits approves file writes without consulting the user.
  if (harness === "claude")
    return available.find(mode => mode.id === "default" && kindOf(mode) === "standard")?.id || null;
  const current = available.find((mode) => mode.id === sessionModes?.currentModeId);
  if (kindOf(current) === "standard") return current.id;
  return available.find((mode) => kindOf(mode) === "standard")?.id || null;
}
