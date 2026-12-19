//@ pragma AppId org.gooarchy.AgentSetup
//@ pragma ShellId gooarchy-agent-setup
//@ pragma CacheDir $BASE/gooarchy/agent-setup

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io

ShellRoot {
  id: root
  // "harness", then "signin" for Codex or Claude, then "details"
  property string step: "harness"
  readonly property bool choosingDetails: step === "details"
  property bool windowClosed: false
  property bool initialized: false
  property bool canApply: false
  property string errorText: ""
  property string warningText: ""
  property string initialHarness: ""
  property string initialModel: "native"
  property string initialPermission: "ask"
  property string catalogHarness: ""
  property var advertisedModels: []

  readonly property var harnesses: [
    { label: "None", value: "none" },
    { label: "Codex", value: "codex" },
    { label: "Claude", value: "claude" }
  ]
  readonly property string harness: harnessChoice.currentValue || "none"
  readonly property var models: {
    var result = [{ label: "Harness default", value: "native" }].concat(advertisedModels)
    if (harness === initialHarness && initialModel !== "native"
        && !result.some(function(item) { return item.value === initialModel }))
      result.push({ label: initialModel + " (current Ask choice)", value: initialModel })
    return result
  }

  Component.onCompleted: settings.request(["setup", "show"])

  AgentPreferences {
    id: settings
    onResolved: function(result) {
      if (result.done) {
        root.finish()
        return
      }
      root.initialHarness = result.harness.value || "none"
      root.initialModel = result.model.value || "native"
      root.initialPermission = result.permission.value
      root.warningText = result.warning || ""
      harnessChoice.currentIndex = root.harnesses.findIndex(function(choice) {
        return choice.value === root.initialHarness
      })
      root.initialized = true
      root.canApply = true
    }
    onFailed: function(message) {
      root.errorText = message
      root.initialized = true
    }
  }

  HarnessReadiness {
    id: readiness
    onChecked: {
      if (root.windowClosed) Qt.quit()
      else if (root.step === "signin" && status === "ready") root.chooseDetails()
    }
  }

  Process {
    id: catalog
    command: Paths.agentBridge().concat(["--model-catalog", root.catalogHarness])
    environment: ({
      HUGINN_INTERNAL: "1",
      ASK_AGENT: root.catalogHarness,
      ASK_MODEL: "",
      ASK_REASONING_EFFORT: "",
      ASK_PERMISSION_MODE: "permission",
      DEFAULT_AUTH_REQUEST: null
    })
    stdout: SplitParser {
      onRead: function(line) {
        if (root.catalogHarness !== root.harness || !root.choosingDetails) return
        try {
          var event = JSON.parse(line)
          if (event.type !== "model_catalog" || !Array.isArray(event.models)) return
          var selected = modelChoice.currentValue
          root.advertisedModels = event.models
          root.selectModel(selected)
        } catch (error) {}
      }
    }
  }

  function selectModel(value) {
    var index = models.findIndex(function(choice) { return choice.value === value })
    modelChoice.currentIndex = Math.max(0, index)
  }

  // Leaving setup keeps a sign-in terminal it opened running.
  function finish() {
    windowClosed = true
    if (!readiness.signingIn) Qt.quit()
  }

  function next() {
    if (harness === "none") {
      chooseDetails()
      return
    }
    step = "signin"
    readiness.check(harness)
  }

  function chooseDetails() {
    step = "details"
    advertisedModels = []
    selectModel(harness === initialHarness ? initialModel : "native")
    permissionChoice.currentIndex = harness === initialHarness && initialPermission === "yolo" ? 1 : 0
    if (harness !== "none") {
      catalogHarness = harness
      catalog.running = true
    }
  }

  function apply(confirmed) {
    var args = ["setup", "apply", harness,
      harness === "none" ? "native" : (modelChoice.currentValue || "native"),
      harness === "none" || permissionChoice.currentIndex === 0 ? "ask" : "yolo"]
    if (confirmed) args.push("--confirm-yolo", harness)
    errorText = ""
    settings.request(args)
  }

  component SetupButton: Button {
    id: button
    implicitHeight: 36
    leftPadding: 14
    rightPadding: 14
    contentItem: Text {
      text: button.text
      color: button.enabled ? AskPalette.menu.text : AskPalette.menu.border
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      verticalAlignment: Text.AlignVCenter
    }
    background: Rectangle {
      radius: 6
      color: button.down ? AskPalette.menu.border : AskPalette.menu.background
      border.color: button.activeFocus ? AskPalette.accent : AskPalette.menu.border
    }
  }

  component SetupChoice: ComboBox {
    id: choice
    implicitHeight: 36
    leftPadding: 10
    rightPadding: 32
    palette.base: AskPalette.menu.background
    palette.text: AskPalette.menu.text
    palette.highlight: AskPalette.accent
    palette.highlightedText: AskPalette.menu.background
    contentItem: Text {
      text: choice.displayText
      color: AskPalette.menu.text
      font.pixelSize: Style.font.body
      verticalAlignment: Text.AlignVCenter
      elide: Text.ElideRight
    }
    indicator: Text {
      x: choice.width - width - 10
      y: (choice.height - height) / 2
      text: "▾"
      color: AskPalette.menu.text
    }
    background: Rectangle {
      radius: 6
      color: AskPalette.menu.background
      border.color: choice.activeFocus ? AskPalette.accent : AskPalette.menu.border
    }
  }

  FloatingWindow {
    visible: root.initialized && !root.windowClosed
    title: "Set up Gooarchy AI"
    implicitWidth: 520
    implicitHeight: 380
    minimumSize: Qt.size(450, 345)
    color: AskPalette.menu.background
    onClosed: root.finish()

    Dialog {
      id: fullAccess
      title: "Allow full access?"
      anchors.centerIn: parent
      modal: true
      width: 380
      palette.window: AskPalette.menu.background
      palette.windowText: AskPalette.menu.text
      palette.button: AskPalette.menu.background
      palette.buttonText: AskPalette.menu.text
      standardButtons: Dialog.Ok | Dialog.Cancel
      contentItem: Label {
        text: "Gooarchy tools following this " + harnessChoice.currentText
          + " default can run tools without asking for approval."
        wrapMode: Text.Wrap
      }
      onAccepted: root.apply(true)
    }

    ColumnLayout {
      anchors.fill: parent
      anchors.margins: 24
      spacing: 12

      Label {
        text: root.step === "harness" ? "Choose your default AI harness"
          : root.step === "signin" ? "Sign in to " + harnessChoice.currentText
          : root.harness === "none" ? "AI defaults will stay off" : "Model and permissions"
        color: AskPalette.menu.text
        font.pixelSize: Style.font.title
      }
      Label {
        Layout.fillWidth: true
        color: AskPalette.menu.text
        wrapMode: Text.Wrap
        text: root.step === "signin"
          ? (readiness.signingIn ? "Finish signing in, in the terminal. Setup continues when it closes."
            : readiness.message + (readiness.status === "signed-out"
              ? " Sign in opens a terminal and runs its login command." : ""))
          : root.choosingDetails
          ? "These defaults apply across Gooarchy tools. Existing tool overrides stay in place."
          : "Choose Codex or Claude for Gooarchy tools, or None to leave AI off by default."
      }
      Label {
        Layout.fillWidth: true
        visible: text !== ""
        wrapMode: Text.Wrap
        color: AskPalette.menu.text
        text: root.errorText || root.warningText
      }
      SetupChoice {
        id: harnessChoice
        visible: root.step === "harness"
        enabled: root.canApply
        Layout.fillWidth: true
        model: root.harnesses
        textRole: "label"
        valueRole: "value"
        Accessible.name: "AI harness"
      }
      Label {
        text: "Model"
        color: AskPalette.menu.text
        visible: root.choosingDetails && root.harness !== "none"
      }
      SetupChoice {
        id: modelChoice
        visible: root.choosingDetails && root.harness !== "none"
        Layout.fillWidth: true
        model: root.models
        textRole: "label"
        valueRole: "value"
        Accessible.name: "Default model"
      }
      Label {
        text: "Permission"
        color: AskPalette.menu.text
        visible: root.choosingDetails && root.harness !== "none"
      }
      SetupChoice {
        id: permissionChoice
        visible: root.choosingDetails && root.harness !== "none"
        Layout.fillWidth: true
        model: ["Ask for approval", "Full access (YOLO)"]
        Accessible.name: "Default permission"
      }
      Item { Layout.fillHeight: true }
      RowLayout {
        Layout.fillWidth: true
        SetupButton {
          text: "Skip"
          enabled: !settings.awaitingResult
          onClicked: settings.request(["setup", "skip"])
        }
        Item { Layout.fillWidth: true }
        SetupButton {
          text: "Back"
          visible: root.step !== "harness"
          enabled: !settings.awaitingResult && !readiness.signingIn
          onClicked: {
            catalog.running = false
            root.step = "harness"
          }
        }
        SetupButton {
          text: "Check again"
          visible: root.step === "signin" && readiness.status !== "checking"
          enabled: !readiness.signingIn
          onClicked: readiness.check(root.harness)
        }
        SetupButton {
          text: "Sign in…"
          visible: root.step === "signin" && readiness.status === "signed-out"
          enabled: !readiness.signingIn
          onClicked: readiness.signIn()
        }
        SetupButton {
          text: root.choosingDetails ? "Save defaults" : root.step === "signin" ? "Not now" : "Next"
          enabled: root.canApply && !settings.awaitingResult && !readiness.signingIn
          onClicked: {
            if (root.step === "harness") root.next()
            else if (root.step === "signin") root.chooseDetails()
            else if (permissionChoice.currentIndex === 1 && root.harness !== "none") fullAccess.open()
            else root.apply(false)
          }
        }
      }
    }
  }
}
