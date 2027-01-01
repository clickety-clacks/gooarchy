# Gooarchy Ask

Press **Super+Space** to find and open desktop apps, including installed web
apps. Type a name, then select a result with an arrow key or the pointer.
Enter opens the selected result. When no result is selected, Enter sends the
text to the agent.

App search and paste work immediately. Prompts are answered by Codex or Claude,
using the login you already have for that command. The first-login setup asks
which one to use and walks you through signing in. If it is not signed in when
you send a prompt, Ask opens a terminal that runs its login command, keeps your
prompt, and sends it once you are signed in.

Ask starts an agent session with your first prompt. If that session is lost,
send another prompt: Ask starts a new session, keeps the earlier text on screen,
and notes that the agent does not remember it.

Open Settings with **Ctrl+,** to choose the **Harness**:

- **System default** follows the harness, model and permission mode shared by
  participating Gooarchy tools. Use **Change system default…** to set them.
- **Codex** or **Claude** applies to Ask alone, and shows its model, permission
  and thinking settings.

Settings also shows whether the harness is installed, signed in and responding,
with **Sign in…** when it is not. The check runs `codex login status` or
`claude auth status --json`, and never sends a prompt to a model. When Codex
reports no login, Ask also asks `codex app-server` whether the configured
provider needs one.

The model picker shows the choices advertised by the selected harness's ACP
adapter. Choose **Codex’s own default** or **Claude’s own default** to let the
harness select its model.
If the adapter stops offering a saved model, Ask keeps the preference visible
so you can replace it explicitly. The **Ask** and **YOLO** control switches
permission modes for the current session and saves the choice for future sessions.
That choice is Ask's own, so Settings then shows the harness by name instead of
**System default**. Choose **System default** again to follow the shared settings.

Claude requires a separately installed `claude-agent-acp` on PATH. Set
`ASK_CLAUDE_ACP_COMMAND` to a JSON array of arguments if the adapter lives
elsewhere. Codex uses the packaged ACP adapter with the system Codex
executable. `ASK_CODEX_ACP_COMMAND` can select another Codex adapter.

Use **Ctrl+V** to paste text, image bytes or copied local image files. Image
prompts require a harness whose ACP adapter advertises image support.

Existing Ask agent choices stay with Ask on upgrade. Choose **System default**
to drop them all. To keep Ask as a launcher only, choose **No harness** under
**Change system default…**.

From a terminal, run `gooarchy agent --help` for the same settings.
`gooarchy agent clear ask` is the same as choosing **System default**. Shared
settings and tool overrides live in `${XDG_CONFIG_HOME:-$HOME/.config}/gooarchy/agent.json`.
The file carries preferences only. Sign-in remains with the selected system
harness.

Gooarchy Ask saves its other preferences in `${XDG_CONFIG_HOME:-$HOME/.config}/gooarchy/ask.json`.
Change the shortcut in Scottland's `overrides.ini` under `[command]` by setting
`binding_gooarchy_ask` to another key combination or to `none`. If another
binding already uses Super+Space, it keeps the shortcut. Run `gooarchy-ask`
to open Ask directly. Omarchy-adapter sessions keep their own shortcut setup.

## Testing

The test suite is in the source repository, not in the installed package:
[ask-harness-e2e.py](https://github.com/clickety-clacks/gooarchy/blob/main/tests/ask-harness-e2e.py)
runs Ask, Settings and first-login in a private headless Wayfire session. Run that
script with `-v` from a source checkout, on an isolated test machine with Wayfire,
Quickshell, Python, Cargo, Node.js, npm and flock installed.

The suite builds the settings command and installs the locked bridge dependencies
in scratch storage. Prompt journeys run the desktop entry’s `gooarchy-ask` command
with its QML installation path pointed at that test’s copy. The bridge talks to
stand-in ACP adapters, harness CLIs and a terminal so the test can verify a reply
without signing in. First-login journeys open the setup window separately.

The clipboard journeys also require PyQt6 and wl-clipboard. A Wayland client offers
screenshot bytes or two file URIs alongside plain text. The tests send Ctrl+V to Ask
and compare the ordered ACP image blocks with the original files.
