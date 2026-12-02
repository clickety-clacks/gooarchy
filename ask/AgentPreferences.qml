import Quickshell.Io

Process {
  id: root
  signal resolved(var preferences)
  signal failed(string message)
  property bool awaitingResult: false

  function request(args) {
    if (awaitingResult) return
    awaitingResult = true
    command = ["gooarchy", "agent"].concat(args)
    running = true
  }

  stdout: StdioCollector { id: output }
  stderr: StdioCollector { id: errors }
  onRunningChanged: {
    // Quickshell emits runningChanged without exited if exec could not start.
    if (!running && awaitingResult) {
      awaitingResult = false
      root.failed("Could not start the Gooarchy agent settings command.")
    }
  }
  onExited: function(code) {
    awaitingResult = false
    if (code !== 0) {
      root.failed(errors.text.trim() || "Could not read Gooarchy agent settings.")
      return
    }
    var preferences
    try { preferences = JSON.parse(output.text) }
    catch (error) {
      root.failed("Gooarchy agent settings returned an unreadable result.")
      return
    }
    if (preferences.version !== 1) {
      root.failed("Gooarchy agent settings returned an unsupported result.")
      return
    }
    root.resolved(preferences)
  }
}
