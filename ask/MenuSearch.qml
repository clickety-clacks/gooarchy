import QtQuick
import Quickshell
import Quickshell.Io

Item {
  id: root

  property var desktopEntries: DesktopEntries.applications
  property string query: ""
  // Rows are intentionally not capped here.  The result viewport is already
  // bounded and scrollable; capping before bucket balancing hid valid matches
  // and made the promised 20-item fill impossible.
  property int maxRows: 0
  // Matching is cheap, but every change to the row count resizes the card,
  // and the card animates its height. Recomputing per keystroke therefore
  // made fast typing look like the window was flinching. Wait for a pause in
  // typing and resize once, on what was actually typed.
  property int debounceMs: 270
  readonly property bool hasResults: rows.length > 0
  property var rows: []
  property var mathRow: null
  property int mathRequestId: 0
  property var fileRows: []
  property int fileMatchCount: 0
  property bool fileMatchCapped: false
  property bool fileMatchComplete: true
  property var repoRows: []
  property int repoMatchCount: 0
  property bool repoMatchCapped: false
  property bool repoMatchComplete: true
  property int fileRequestId: 0
  property bool fileMode: false
  property bool repoMode: false
  property string fileQueryOverride: ""
  property string focusedBucket: ""
  property bool lastRunKeepsOpen: false

  // File and math results stream independently for the same query. Reuse the
  // app ranking until the query or the desktop entries it reads change.
  property string appQuery: ""
  readonly property var rankedApps: appQuery === "" ? [] : root.matchingApps(appQuery)

  onFocusedBucketChanged: root.refreshRows()
  function refreshDesktopEntries() {
    root.appQuery = ""
    root.refreshRows()
  }
  onDesktopEntriesChanged: root.refreshDesktopEntries()

  Connections {
    target: root.desktopEntries
    function onValuesChanged() { root.refreshDesktopEntries() }
  }

  signal actionRan(string label)
  signal browseRequested(string mode, string query)
  signal pathActionRequested(string path, bool repository, string verb)
  function fallbackAppScore(entry, name, query) {
    var words = name.toLowerCase().split(/[^a-z0-9]+/).filter(function(word) { return word !== "" })
    var genericName = String(entry && (entry.genericName || entry.subtext) || "").toLowerCase()
    var id = String(entry && entry.id || "").toLowerCase()
    var keywords = []
    try { keywords = Array.isArray(entry.keywords) ? entry.keywords : [] } catch (error) { }
    var terms = query.toLowerCase().split(/\s+/).filter(function(term) { return term !== "" })
    var haystacks = [name.toLowerCase(), genericName, id].concat(keywords.map(function(word) {
      return String(word || "").toLowerCase()
    }))
    if (!terms.every(function(term) {
      return haystacks.some(function(haystack) { return haystack.indexOf(term) >= 0 })
    })) return -1
    var lowerName = name.toLowerCase()
    if (lowerName === query.toLowerCase()) return 0
    if (words.indexOf(query.toLowerCase()) >= 0) return 1
    if (lowerName.indexOf(query.toLowerCase()) === 0) return 2
    var nameIndex = lowerName.indexOf(query.toLowerCase())
    if (nameIndex >= 0) return 10 + nameIndex
    if (genericName.indexOf(query.toLowerCase()) >= 0) return 100
    if (id.indexOf(query.toLowerCase()) >= 0) return 200
    return 300
  }

  function matchingApps(text) {
    var value = String(text || "").trim()
    var found = []
    var entries = root.desktopEntries && root.desktopEntries.values
    if (!entries || typeof entries.length !== "number") return found
    for (var i = 0; i < entries.length; i++) {
      var entry = entries[i]
      var entryName = String(entry && (entry.name || entry.id) || "")
      var score = root.fallbackAppScore(entry, entryName, value)
      if (!entryName || entry.noDisplay || score < 0) continue
      found.push({
        id: "app:" + String(entry.id || entryName), label: entryName,
        path: String(entry.genericName || entry.subtext || "Apps"), icon: "󰀻",
        iconFont: "Symbols Nerd Font Mono", isApp: true,
        appIcon: String(entry.icon || ""), appId: String(entry.id || ""),
        action: "", route: "", score: score, bucketKey: "apps", fallbackApp: true
      })
    }
    return found.sort(function(left, right) {
      return left.score - right.score || left.label.localeCompare(right.label)
    })
  }

  function pathBucket(repositories) {
    return repositories
      ? { key: "repos", label: "repositories", icon: "󰊢", matches: root.repoRows,
          count: root.repoMatchCount, capped: root.repoMatchCapped }
      : { key: "files", label: "files", icon: "󰈞", matches: root.fileRows,
          count: root.fileMatchCount, capped: root.fileMatchCapped }
  }

  function resultRow(bucket, index, focused) {
    var match = bucket.matches[index]
    if (bucket.key === "apps") return match
    var repo = bucket.key === "repos"
    var path = String(match.path || "")
    var row = {
      id: (repo ? "repo:" : "file:") + (match.path || (focused ? "" : index)),
      label: match.name || match.path || "", path: match.relativePath || match.path || "",
      icon: bucket.icon, iconFont: "Symbols Nerd Font Mono",
      isPath: true, isRepository: repo, absolutePath: path,
      actionHint: repo ? "↵ terminal  ·  Ctrl+↵ reveal  ·  Shift+↵ copy path"
        : "↵ view  ·  Ctrl+↵ reveal  ·  Alt+↵ edit  ·  Shift+↵ copy",
      appIcon: "", appId: "", action: "", route: "", score: index, bucketKey: bucket.key
    }
    if (focused) {
      row.isApp = false
      row.isMath = false
    }
    return row
  }

  function summaryRow(bucket, focused) {
    var id = bucket.key
    if (focused && id !== "apps") id = id === "files" ? "file" : "repo"
    var count = focused ? bucket.count : (bucket.count || bucket.matches.length)
    return {
      id: id + "-results", label: String(count) + (bucket.capped ? "+" : "") + " " + bucket.label,
      path: bucket.label.charAt(0).toUpperCase() + bucket.label.slice(1),
      icon: bucket.icon, iconFont: "Symbols Nerd Font Mono", isAggregate: true,
      aggregateBucket: bucket.key, appIcon: "", appId: "", action: "", route: ""
    }
  }

  function isSingleMatch(bucket) {
    // A sole known uncapped result is actionable even while other partitions run.
    return bucket.matches.length === 1 && (bucket.count || 1) === 1 && !bucket.capped
  }

  function focusedRows(bucket) {
    var rows = isSingleMatch(bucket) ? [] : [summaryRow(bucket, true)]
    for (var i = 0; i < bucket.matches.length; i++)
      rows.push(resultRow(bucket, i, true))
    return rows
  }

  function refreshRows() {
    var text = String(root.query || "").trim()
    if (text === "") { root.rows = []; return }
    if (root.focusedBucket !== "apps" && (text[0] === "@" || text[0] === "^")) {
      root.rows = focusedRows(pathBucket(text[0] === "^"))
      return
    }

    root.appQuery = text
    var apps = root.rankedApps
    var appBucket = apps.length
      ? { key: "apps", label: "apps", icon: "󰀻", matches: apps, count: apps.length } : null
    if (root.focusedBucket === "apps") {
      root.rows = apps.length > 1 ? [summaryRow(appBucket, true)].concat(apps) : apps
      return
    }

    var buckets = appBucket ? [appBucket] : []
    if (root.fileRows.length) buckets.push(pathBucket(false))
    if (root.repoRows.length) buckets.push(pathBucket(true))
    var headers = []
    var previews = []
    var individuals = 0
    for (var bucket of buckets) {
      if (isSingleMatch(bucket)) {
        headers.push(resultRow(bucket, 0, false))
        individuals++
        continue
      }
      headers.push(summaryRow(bucket, false))
      // App previews lead the other headers. Path previews follow the math result.
      var preview = bucket === appBucket ? headers : previews
      for (var i = 0; i < Math.min(2, bucket.matches.length); i++) {
        preview.push(resultRow(bucket, i, false))
        individuals++
      }
    }
    if (root.mathRow && root.mathRow.query === root.query) {
      headers.push({
        id: "math:" + root.mathRequestId,
        label: root.mathRow.expression + " = " + root.mathRow.answer,
        path: "", icon: "", iconFont: "", isApp: false, isMath: true,
        equation: root.mathRow.expression + " =", answer: root.mathRow.answer,
        appIcon: "", appId: "", action: "", route: "", score: -2,
        bucketKey: "go"
      })
      individuals++
    }

    // Every bucket with more to show has contributed two rows. Take one per
    // bucket in order on each pass, formatting only the rows the menu displays.
    for (var index = 2; individuals < 20; index++) {
      var before = individuals
      for (var remaining of buckets) {
        if (index >= remaining.matches.length) continue
        previews.push(resultRow(remaining, index, false))
        if (++individuals === 20) break
      }
      if (individuals === before) break
    }
    root.rows = headers.concat(previews)
  }

  function run(index, modifiers) {
    if (index < 0 || index >= root.rows.length) return false
    var row = root.rows[index]
    root.lastRunKeepsOpen = false
    if (row.isMath) {
      Quickshell.execDetached(["wl-copy", String(row.answer)])
    } else if (row.isAggregate) {
      root.lastRunKeepsOpen = true
      if (row.aggregateBucket === "files" || row.aggregateBucket === "repos"
          || row.aggregateBucket === "apps")
        root.browseRequested(row.aggregateBucket, root.query)
      return true
    } else if (row.isPath) {
      var flags = Number(modifiers || 0)
      var verb = (flags & Qt.ControlModifier) !== 0 ? "reveal"
        : ((flags & Qt.ShiftModifier) !== 0 ? "copy"
        : ((flags & Qt.AltModifier) !== 0 ? "edit" : "open"))
      root.pathActionRequested(row.absolutePath, Boolean(row.isRepository), verb)
    } else if (row.isApp) {
      var desktopId = String(row.appId || "").replace(/\.desktop$/i, "")
      if (!desktopId) return false
      Quickshell.execDetached(["gtk-launch", "--", desktopId])
    }
    root.actionRan(row.label)
    return true
  }

  // Clearing the box collapses the list at once -- there is nothing to settle
  // on, and holding an empty result open for the debounce would just look
  // broken. Everything else waits for the pause.
  onQueryChanged: {
    searchDebounce.stop()
    // Invalidate every in-flight generation immediately. Nothing new is sent
    // until typing has paused, so late results cannot jitter the current rows.
    root.mathRequestId++
    root.fileRequestId++
    root.mathRow = null
    root.clearPathMatches()
    root.rows = []
    root.appQuery = ""
    if (String(root.query || "").trim() === "") {
      return
    }
    searchDebounce.restart()
  }

  function runSettledSearch() {
    if (String(root.query || "").trim() === "") return
    root.mathRequestId++
    if (mathProc.running) mathProc.write(JSON.stringify({
      id: root.mathRequestId,
      query: root.query
    }) + "\n")
    root.requestFiles()
    root.refreshRows()
  }

  onFileQueryOverrideChanged: if (root.fileMode || root.repoMode) root.requestFiles()
  onFileModeChanged: if (root.fileMode) root.requestFiles()
  onRepoModeChanged: if (root.repoMode) root.requestFiles()

  function clearPathMatches() {
    root.fileRows = []
    root.fileMatchCount = 0
    root.fileMatchCapped = false
    root.fileMatchComplete = true
    root.repoRows = []
    root.repoMatchCount = 0
    root.repoMatchCapped = false
    root.repoMatchComplete = true
  }

  function requestFiles() {
    var focused = root.fileMode || root.repoMode
      || /^[@^]/.test(String(root.query || "").trim())
    var wanted = (root.fileMode || root.repoMode) ? root.fileQueryOverride : root.query
    wanted = String(wanted || "").replace(/^[@^]/, "").trim()
    // Rows belong to one query generation. Clear them before advancing the id
    // so the UI cannot briefly relabel the previous query's 100 results as
    // matches for the text that was just typed.
    root.clearPathMatches()
    root.fileRequestId++
    if (fileProc.running) fileProc.write(JSON.stringify({
      id: root.fileRequestId,
      query: wanted,
      focused: focused
    }) + "\n")
  }

  function acceptFiles(line) {
    try {
      var message = JSON.parse(String(line || ""))
      if (Number(message.id) !== root.fileRequestId) return
      if (message.repoOnly !== true) {
        var nextFileRows = message.rows || []
        root.fileMatchCount = Number(message.totalMatched) || nextFileRows.length
        root.fileMatchCapped = message.capped === true
        root.fileMatchComplete = message.complete !== false
        root.fileRows = nextFileRows
      }
      if (Array.isArray(message.repos)) {
        var nextRepoRows = message.repos
        root.repoMatchCount = Number(message.repoTotalMatched) || nextRepoRows.length
        root.repoMatchCapped = message.repoCapped === true
        root.repoMatchComplete = message.repoComplete !== false
        root.repoRows = nextRepoRows
      }
      if (!root.fileMode && !root.repoMode) root.refreshRows()
    } catch (error) { }
  }

  function acceptMath(line) {
    try {
      var message = JSON.parse(String(line || ""))
      if (Number(message.id) !== root.mathRequestId) return
      root.mathRow = message.result ? {
        query: String(message.query || ""),
        expression: String(message.result.expression || ""),
        answer: String(message.result.answer || "")
      } : null
      root.refreshRows()
    } catch (error) { }
  }

  Process {
    id: mathProc
    command: [
      "node",
      Paths.bridge("math.js")
    ]
    running: true
    stdinEnabled: true
    stdout: SplitParser { onRead: function(line) { root.acceptMath(line) } }
  }

  Process {
    id: fileProc
    command: [
      "node",
      Paths.bridge("files.js")
    ]
    running: true
    stdinEnabled: true
    stdout: SplitParser { onRead: function(line) { root.acceptFiles(line) } }
  }

  Timer {
    id: searchDebounce
    interval: root.debounceMs
    repeat: false
    onTriggered: root.runSettledSearch()
  }

}
