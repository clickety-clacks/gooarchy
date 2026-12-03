# Gooarchy Ask

Press **Super+Space** to find and open desktop apps, including installed web
apps. Type a name, then select a result with an arrow key or the pointer.
Enter opens the selected result. When no result is selected, Enter sends the
text to the agent.

App search and paste work immediately. To send prompts, install and sign in to
a provider as described below, then select it in Settings with **Ctrl+,**.
The model picker shows the choices advertised by the selected harness's ACP
adapter. Choose **System harness settings** to let the harness select its model.
If the adapter stops offering a saved model, Ask keeps the preference visible
so you can replace it explicitly. The **Ask** and **YOLO** control switches
permission modes for the current session and saves the choice for future sessions.

### Provider installation and sign-in

Ask ships its Codex ACP adapter. Install the [Codex CLI](https://github.com/openai/codex)
or [Claude Code](https://code.claude.com/docs/en/setup) and its
[ACP adapter](https://github.com/agentclientprotocol/claude-agent-acp) as
your own user. The install command uses Ask's packaged npm and keeps the
provider runtime outside the shared PATH.

```sh
# Codex
node /usr/share/gooarchy/ask/bridge/provider-install.js codex

# Claude
node /usr/share/gooarchy/ask/bridge/provider-install.js claude
```

Use **Install or sign in…** in Ask Settings to install a missing runtime and
open the provider's sign-in prompt. To sign in from your own terminal, use
Ask's separate provider state directory:

```sh
runtime="${XDG_DATA_HOME:-$HOME/.local/share}/gooarchy/ask/runtime"
state="${XDG_STATE_HOME:-$HOME/.local/state}/gooarchy/ask/providers"
install -d -m 700 "$state/codex" "$state/claude"

# Choose one provider
CODEX_HOME="$state/codex" "$runtime/bin/codex" login
CLAUDE_CONFIG_DIR="$state/claude" DISABLE_UPDATES=1 "$runtime/bin/claude" auth login
```

These logins are separate from any login you already use in a terminal.
If Ask reports that `CODEX_HOME` or `CLAUDE_CONFIG_DIR` points to another
profile, remove that variable from the Ask launch environment before retrying.
For custom installations, set `CODEX_PATH` or
`CLAUDE_CODE_EXECUTABLE` to the harness executable and
`ASK_CODEX_ACP_COMMAND` or `ASK_CLAUDE_ACP_COMMAND` to the adapter command as
a JSON array of arguments.

Use **Ctrl+V** to paste text, image bytes or copied local image files. Image
prompts require a harness whose ACP adapter advertises image support.

In **Ask settings**, use **Gooarchy defaults** to set the harness, model and
permission mode shared by participating tools for your account. Ask can follow
those defaults or override each field. Existing Ask agent choices stay with
Ask on upgrade. Use **Use Gooarchy default** beside a field to follow the
shared choice, or **No harness** to keep Ask as a launcher only.

From a terminal, run `gooarchy agent --help` for the same settings. Shared
settings and tool overrides live in `${XDG_CONFIG_HOME:-$HOME/.config}/gooarchy/agent.json`.
The file carries preferences only. Sign-in remains with the selected system
harness.

Gooarchy Ask saves its other preferences in `${XDG_CONFIG_HOME:-$HOME/.config}/gooarchy/ask.json`.
Change the shortcut in Scottland's `overrides.ini` under `[command]` by setting
`binding_gooarchy_ask` to another key combination or to `none`. If another
binding already uses Super+Space, it keeps the shortcut. Run `gooarchy-ask`
to open Ask directly. Omarchy-adapter sessions keep their own shortcut setup.
