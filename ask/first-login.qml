//@ pragma AppId org.gooarchy.AgentSetup
//@ pragma ShellId gooarchy-agent-setup
//@ pragma CacheDir $BASE/gooarchy/agent-setup

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Quickshell
import Quickshell.Io

ShellRoot {
  id: root
  property bool choosingDetails: false
  property bool initialized: false
  property bool canApply: false
  property string errorText: ""
  property string warningText: ""
  property string initialHarness: ""
  property string initialModel: "native"
  property string initialPermission: "ask"
  property string catalogHarness: ""
  property var advertisedModels: []

  readonly property bool light: Application.styleHints.colorScheme === Qt.Light
  readonly property color surfaceColor: light ? "#f7faf8" : AskPalette.menu.background
  readonly property color textColor: light ? "#192721" : AskPalette.menu.text
  readonly property color mutedColor: light ? "#4d625a" : "#a4b8af"
  readonly property color borderColor: light ? "#687a72" : AskPalette.menu.border
  readonly property color focusColor: light ? "#22674f" : AskPalette.accent
  readonly property color selectionColor: light ? "#d2e8df" : "#38564c"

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
        if (result.appliedHarness === "codex" || result.appliedHarness === "claude") {
          var provider = result.appliedHarness === "codex" ? "Codex" : "Claude"
          Quickshell.execDetached({
            command: ["ghostty", "--title=" + provider + " sign-in", "--wait-after-command=true",
              "-e", "/bin/sh", Quickshell.shellDir + "/harness-sign-in.sh", result.appliedHarness],
            workingDirectory: Quickshell.env("HOME")
          })
        }
        Qt.quit()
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

  function chooseDetails() {
    choosingDetails = true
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
      color: button.enabled ? root.textColor : root.mutedColor
      font.pixelSize: Style.font.body
      horizontalAlignment: Text.AlignHCenter
      verticalAlignment: Text.AlignVCenter
    }
    background: Rectangle {
      radius: 6
      color: button.down || button.hovered ? root.selectionColor : root.surfaceColor
      border.color: button.visualFocus ? root.focusColor : root.borderColor
      border.width: button.visualFocus ? 2 : 1
    }
  }

  component SetupChoice: ComboBox {
    id: choice
    implicitHeight: 36
    leftPadding: 10
    rightPadding: 32
    contentItem: Text {
      text: choice.displayText
      color: choice.enabled ? root.textColor : root.mutedColor
      font.pixelSize: Style.font.body
      verticalAlignment: Text.AlignVCenter
      elide: Text.ElideRight
    }
    indicator: Text {
      x: choice.width - width - 10
      y: (choice.height - height) / 2
      text: "▾"
      color: choice.enabled ? root.textColor : root.mutedColor
    }
    background: Rectangle {
      radius: 6
      color: choice.down || choice.hovered ? root.selectionColor : root.surfaceColor
      border.color: choice.activeFocus ? root.focusColor : root.borderColor
      border.width: choice.visualFocus ? 2 : 1
    }
    delegate: ItemDelegate {
      id: option
      required property int index
      width: ListView.view.width
      implicitHeight: 34
      leftPadding: 10
      rightPadding: 10
      text: choice.textAt(index)
      highlighted: choice.highlightedIndex === index
      contentItem: Text {
        text: option.text
        color: root.textColor
        font.pixelSize: Style.font.body
        font.bold: choice.currentIndex === option.index
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
      }
      background: Rectangle {
        color: option.highlighted || option.hovered ? root.selectionColor : root.surfaceColor
      }
    }
    popup: Popup {
      y: choice.height
      width: choice.width
      padding: 1
      topMargin: 8
      bottomMargin: 8
      height: Math.min(options.contentHeight + 2, choice.Window.height - topMargin - bottomMargin)
      contentItem: ListView {
        id: options
        clip: true
        model: choice.delegateModel
        currentIndex: choice.highlightedIndex
        ScrollIndicator.vertical: ScrollIndicator {
          contentItem: Rectangle {
            implicitWidth: 4
            color: root.borderColor
          }
        }
      }
      background: Rectangle {
        radius: 4
        color: root.surfaceColor
        border.color: root.focusColor
      }
    }
  }

  FloatingWindow {
    visible: root.initialized
    title: "Set up Gooarchy AI"
    implicitWidth: 520
    implicitHeight: 380
    minimumSize: Qt.size(450, 345)
    color: root.surfaceColor
    onClosed: Qt.quit()

    Dialog {
      id: fullAccess
      title: "Allow full access?"
      anchors.centerIn: parent
      modal: true
      width: 380
      padding: 16
      spacing: 12
      background: Rectangle {
        radius: 6
        color: root.surfaceColor
        border.color: root.focusColor
      }
      header: Label {
        text: fullAccess.title
        padding: 16
        bottomPadding: 0
        color: root.textColor
        font.pixelSize: Style.font.title
      }
      contentItem: Label {
        text: "Gooarchy tools following this " + harnessChoice.currentText
          + " default can run tools without asking for approval."
        color: root.textColor
        wrapMode: Text.Wrap
      }
      footer: RowLayout {
        Item { Layout.fillWidth: true }
        SetupButton {
          id: cancelAccess
          text: "Cancel"
          onClicked: fullAccess.reject()
        }
        SetupButton {
          text: "Allow full access"
          onClicked: fullAccess.accept()
        }
      }
      onOpened: cancelAccess.forceActiveFocus()
      onAccepted: root.apply(true)
    }

    ColumnLayout {
      anchors.fill: parent
      anchors.margins: 24
      spacing: 12

      Label {
        text: !root.choosingDetails ? "Choose your default AI harness"
          : root.harness === "none" ? "AI defaults will stay off" : "Model and permissions"
        color: root.textColor
        font.pixelSize: Style.font.title
      }
      Label {
        Layout.fillWidth: true
        color: root.textColor
        wrapMode: Text.Wrap
        text: !root.choosingDetails
          ? "Choose Codex or Claude for Gooarchy tools, or None to leave AI off by default."
          : root.harness === "none"
            ? "Existing tool overrides stay in place."
            : "Existing tool overrides stay in place. Sign-in opens in a terminal if needed."
      }
      Label {
        Layout.fillWidth: true
        visible: text !== ""
        wrapMode: Text.Wrap
        color: root.textColor
        text: root.errorText || root.warningText
      }
      SetupChoice {
        id: harnessChoice
        visible: !root.choosingDetails
        enabled: root.canApply
        Layout.fillWidth: true
        model: root.harnesses
        textRole: "label"
        valueRole: "value"
        Accessible.name: "AI harness"
      }
      Label {
        text: "Model"
        color: root.textColor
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
        color: root.textColor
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
          visible: root.choosingDetails
          enabled: !settings.awaitingResult
          onClicked: {
            catalog.running = false
            root.choosingDetails = false
          }
        }
        SetupButton {
          text: !root.choosingDetails ? "Next"
            : root.harness === "none" ? "Save defaults" : "Save and sign in"
          enabled: root.canApply && !settings.awaitingResult
          onClicked: {
            if (!root.choosingDetails) root.chooseDetails()
            else if (permissionChoice.currentIndex === 1 && root.harness !== "none") fullAccess.open()
            else root.apply(false)
          }
        }
      }
    }
  }
}
