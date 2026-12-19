pragma Singleton

import QtQml
import Quickshell

QtObject {
  readonly property string settings: (Quickshell.env("XDG_CONFIG_HOME")
    || Quickshell.env("HOME") + "/.config") + "/gooarchy/ask.json"

  function bridge(name) {
    return Quickshell.shellDir + "/bridge/" + name
  }

  function harnessStatus(harness) {
    return ["node", bridge("harness-status.js"), harness]
  }

  // Its own Ghostty process, so the process ends when the sign-in window closes.
  function harnessLogin(harness) {
    return ["ghostty", "--gtk-single-instance=false",
      "--title=" + (harness === "claude" ? "Claude" : "Codex") + " sign-in",
      "-e", "node", bridge("harness-login.js"), harness]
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
