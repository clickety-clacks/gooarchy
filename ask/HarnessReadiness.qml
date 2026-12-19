import Quickshell
import Quickshell.Io

// Whether one harness is installed, signed in and responding, and the terminal
// that signs it in. Neither step starts a model turn.
Scope {
  id: root
  property string harness: ""
  // "", "checking", "ready", "signed-out", "missing" or "unresponsive"
  property string status: ""
  property string message: ""
  property bool signingIn: false
  // The harness refused a saved login that its status command still reports.
  property bool rejected: false
  property bool checkAgain: false
  signal checked()

  function check(name) {
    harness = name
    rejected = false
    if (!name) {
      status = ""
      message = ""
      return
    }
    status = "checking"
    message = "Checking " + (name === "claude" ? "Claude" : "Codex") + "…"
    if (probe.waiting) checkAgain = true
    else probe.start()
  }

  function finish(line) {
    if (checkAgain) {
      checkAgain = false
      if (harness) probe.start()
      return
    }
    if (!harness) return
    var result = {}
    try { result = JSON.parse(line) } catch (error) {}
    status = result.status || "unresponsive"
    message = result.message || "Could not run the harness status check."
    checked()
  }

  function reject(name, reason) {
    harness = name
    status = "signed-out"
    message = reason
    rejected = true
  }

  function signIn() {
    if (signingIn || !harness) return
    signingIn = true
    terminal.opened = false
    terminal.command = Paths.harnessLogin(harness)
    terminal.running = true
  }

  Process {
    id: probe
    property bool waiting: false
    property bool opened: false
    function start() {
      waiting = true
      opened = false
      command = Paths.harnessStatus(root.harness)
      running = true
    }
    function done() {
      if (!waiting || running) return
      waiting = false
      root.finish(opened ? output.text : "")
    }
    stdout: StdioCollector { id: output }
    onStarted: opened = true
    // Quickshell emits runningChanged without exited if exec could not start.
    onRunningChanged: if (!running) Qt.callLater(probe.done)
  }

  Process {
    id: terminal
    property bool opened: false
    onStarted: opened = true
    onRunningChanged: {
      if (running || !root.signingIn) return
      root.signingIn = false
      if (opened) {
        root.check(root.harness)
        return
      }
      root.status = "signed-out"
      root.message = "Could not open a terminal. Run “"
        + (root.harness === "claude" ? "claude auth login" : "codex login")
        + "” in one, then check again."
      root.checked()
    }
  }
}
