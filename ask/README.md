# Gooarchy Ask

Press **Super+Space** to find and open desktop apps, including installed web
apps. Type a name, then select a result with an arrow key or the pointer.
Enter opens the selected result. When no result is selected, Enter sends the
text to the agent.

App search and paste work immediately. To send prompts, open Settings with
**Ctrl+,**, choose Codex or Claude, and sign in to that harness from a terminal.
The model picker shows the choices advertised by the selected harness's ACP
adapter. Choose **System harness settings** to let the harness select its model.
If the adapter stops offering a saved model, Ask keeps the preference visible
so you can replace it explicitly. The **Ask** and **YOLO** control switches
permission modes for the current session and saves the choice for future sessions.

Claude requires a separately installed `claude-agent-acp` on PATH. Set
`ASK_CLAUDE_ACP_COMMAND` to a JSON array of arguments if the adapter lives
elsewhere. Codex uses the packaged ACP adapter with the system Codex
executable. `ASK_CODEX_ACP_COMMAND` can select another Codex adapter.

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
