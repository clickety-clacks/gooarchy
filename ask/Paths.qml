pragma Singleton

import QtQml
import Quickshell

QtObject {
  readonly property string settings: (Quickshell.env("XDG_CONFIG_HOME")
    || Quickshell.env("HOME") + "/.config") + "/gooarchy/ask.json"

  function bridge(name) {
    return Quickshell.shellDir + "/bridge/" + name
  }

  function providerSetup(harness) {
    var provider = harness === "codex" ? "Codex" : "Claude Code"
    return ["ghostty", "--title=" + provider + " setup", "--wait-after-command=true",
      "-e", "node", bridge("harness-sign-in.js"), harness]
  }

  function agentBridge() {
    var raw = String(Quickshell.env("ASK_BRIDGE_COMMAND") || "").trim()
    var prefix = []
    if (raw !== "") {
      try { prefix = JSON.parse(raw) } catch (error) { prefix = [] }
    }
    if (!Array.isArray(prefix) || prefix.length === 0) prefix = ["node"]
    return prefix.concat([bridge("bridge.js")])
  }
}
