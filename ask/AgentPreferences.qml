import Quickshell.Io

Process {
  id: root
  signal resolved(var preferences)
  signal failed(string message)

  function request(args) {
    if (running) return
    command = ["gooarchy", "agent"].concat(args)
    running = true
  }

  stdout: StdioCollector { id: output }
  stderr: StdioCollector { id: errors }
  onExited: function(code) {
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
