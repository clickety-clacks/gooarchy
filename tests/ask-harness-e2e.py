#!/usr/bin/env python3
"""End-to-end: Ask, its Settings and first-login set up a harness and keep working.

Runs the real QML, bridge and `gooarchy agent` command in a private headless
Wayfire session. The codex, claude, ACP adapter and ghostty commands are
stand-ins, so no account, network or model is used. The transcript journey uses
QtTest to select text and send shortcuts in the conversation window.

  tests/ask-harness-e2e.py [--screenshots DIR]

Needs wayfire, quickshell, node, npm and cargo (grim for screenshots). The
scroll journey also builds a Qt input plugin with c++, pkg-config and Qt 6
Quick, Qml and Test. Set
GOOARCHY_AGENT_BIN or ASK_NODE_MODULES to reuse a built tool or installed bridge
dependencies. Run it on a test machine, not one in daily use.
Set ASK_CLIPBOARD_EVIDENCE to retain the clipboard fixtures and received ACP
prompts in a fresh directory named for each clipboard test.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parent.parent
WAIT = 25
SCREENSHOTS = None
BUILD = None  # (gooarchy-agent binary, bridge node_modules)

DRIVER = r'''
import QtQuick
import Quickshell
import Quickshell.Io

IpcHandler {
  property var host
  target: "e2e"

  function all() {
    var found = [], queue = [host]
    while (queue.length) {
      var node = queue.shift()
      if (!node || found.indexOf(node) >= 0) continue
      found.push(node)
      if (node.visible === false) continue
      for (var list of [node.e2eWindows, node.conversations, node.implicitWidth !== undefined && !node.contentItem ? node.children : null])
        for (var i = 0; list && i < list.length; i++) queue.push(list[i])
      if (node.contentItem) queue.push(node.contentItem)
    }
    return found
  }
  function shown(node) { return node.visible !== false && node.text !== undefined && node.text !== "" }
  function texts(): string {
    return JSON.stringify(all().filter(shown).map(function(node) { return String(node.text) }))
  }
  function chosen(): string {
    return JSON.stringify(all().filter(function(node) { return node.chosen && node.visible && node.selected })
      .map(function(node) { return node.label }))
  }
  function choices(): string {
    return JSON.stringify(all().filter(function(node) { return node.chosen && node.visible })
      .map(function(node) { return node.label }))
  }
  function click(label: string): string {
    var node = all().find(function(item) {
      return item.visible && item.enabled && ((item.chosen && item.label === label) || (item.clicked && item.text === label))
    })
    if (!node) return "missing"
    if (node.chosen) node.chosen()
    else {
      node.forceActiveFocus(Qt.MouseFocusReason)  // as a real click does
      node.clicked()
    }
    return "ok"
  }
  function menuQuery(text: string): bool {
    var prompt = composer()
    if (!prompt) return false
    prompt.text = text
    return true
  }
  function menuLabels(): string {
    var model = host.activeOverlay.e2eResults.model
    return JSON.stringify(model.map(row => row.label))
  }
  function menuSelect(label: string): bool {
    var overlay = host.activeOverlay
    overlay.menuIndex = overlay.e2eResults.model.findIndex(row => row.label === label)
    return overlay.menuSelected
  }
  function menuReturn(modifier: string): bool {
    var flags = { plain: Qt.NoModifier, shift: Qt.ShiftModifier,
                  ctrl: Qt.ControlModifier, alt: Qt.AltModifier }
    return host.activeOverlay.menuActivate(flags[modifier])
  }
  function pick(value: string): string {
    var node = all().find(function(item) { return item.visible && item.textRole === "label" })
    var index = node ? node.indexOfValue(value) : -1
    if (index < 0) return "missing"
    node.currentIndex = index
    node.activated(index)
    return "ok"
  }
  function composer() {
    return all().find(function(node) { return node.placeholderText !== undefined && node.responsiveFontSize })
  }
  function writeDraft(text: string): void { composer().text = text }
  function removeImage(index: int): string {
    var buttons = all().filter(function(node) {
      return node.clicked && node.parent && node.parent.children
        && Array.from(node.parent.children).some(function(child) { return child.text === "×" })
    })
    if (!buttons[index]) return "missing"
    buttons[index].clicked(null)
    return "ok"
  }
  function attachments(): int { return host.activeOverlay.imageAttachments.length }
  function promptFocused(): string { return String(composer()?.activeFocus ?? false) }
  function draft(): string { return composer()?.text ?? "" }
  function send(text: string): string {
    var prompt = composer()
    if (!prompt) return "missing"
    prompt.text = text
    host.activeOverlay.submit()
    return "ok"
  }
  function settings(): void { host.activeOverlay.settingsRequested() }
  function attach(): void {
    host.activeOverlay.addImageAttachments([{ name: "dot.png", mimeType: "image/png", size: 69,
      data: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgcGgAAAEEAMGam+LMAAAAAElFTkSuQmCC" }])
  }
  function pin(): void { host.pinActive() }
  function permission(mode: string): void { host.activeOverlay.setPermissionMode(mode) }
  function toggle(): void { host.toggle() }
  function visibleOverlays(): int {
    return host.conversations.filter(conversation => conversation.e2eWindows[0].visible).length
  }
  function overlay(): string {
    return host.activeOverlay?.e2eWindows[0].visible ? "shown" : "hidden"
  }
}
'''

# Kept with the driver so the single-script Arch journey can stage it.
SCROLL_DRIVER = r'''
import QtQuick
import Quickshell.Io
import AskTestInput 1.0

IpcHandler {
  target: "scroll"
  required property Flickable transcript
  required property ListView menu
  required property ListView files
  required property var conversation
  required property var anchor
  property real interruptedY: -1

  property WindowInput input: WindowInput {}
  property Flickable view: transcript

  function showList(kind: string): void {
    if (kind === "menu") {
      conversation.enterSearchMode("files", "result")
      view = menu
    } else {
      conversation.openFileBrowser("files", "result")
      view = files
    }
  }

  // The transcript normally wraps at its viewport width. Supply overflowing
  // content to make a horizontal notch's destination observable.
  function widen(): void { transcript.contentWidth = transcript.width * 2 }
  function key(chord: string): void { input.key(view, chord) }
  function notch(x: int, y: int): void {
    input.wheel(view, Qt.point(0, 0), Qt.point(x * 120, y * 120), Qt.NoScrollPhase)
  }
  function stroke(dy: int): string {
    input.wheel(view, Qt.point(0, dy), Qt.point(0, 0), Qt.ScrollBegin)
    return String(view.contentY)
  }

  function releaseBeforeTailUpdate(): string {
    stroke(-16)
    input.wheel(view, Qt.point(0, -8), Qt.point(0, -8), Qt.ScrollUpdate)
    input.wheel(view, Qt.point(0, 5), Qt.point(0, 0), Qt.ScrollEnd)
    // A tail update in this same event turn must already yield to the
    // release animation. A delayed fallback alone would snap to the bottom.
    conversation.scrollToEnd()
    return String(view.contentY)
  }
  function selectBeforeRelease(): string {
    const position = stroke(-180)
    input.key(view, "Down")
    return position
  }

  function interruptAnchor(): void {
    anchor.started.connect(touchAnchor)
    conversation.anchorPrompt(0)
  }
  function touchAnchor() {
    anchor.started.disconnect(touchAnchor)
    Qt.callLater(function() {
      // A one-pixel touch takes control without introducing a coast of its own.
      if (anchor.running) interruptedY = Number(stroke(1))
    })
  }

  function state(): string {
    const top = view.contentY, bottom = top + view.height
    let result = { x: view.contentX, y: top, min: view.originY, interruptedY,
      max: view.originY + Math.max(0, view.contentHeight - view.height) }
    if (view !== transcript) {
      // Read instantiated delegates and painted shortcut hints independently
      // of Ask's visible-range calculation.
      const last = view.itemAtIndex(view.count - 1)
      result.lastRowGap = last ? last.y + last.height - bottom : null
      result.count = view.count
      result.current = view.currentIndex
      result.first = -1
      result.secondShortcut = -1
      for (const row of view.contentItem.children) {
        if (row.index === undefined || row.y < top - 0.5 || row.y + row.height > bottom + 0.5) continue
        if (result.first < 0 || row.index < result.first) result.first = row.index
        for (const child of row.children) {
          if (child.visible && child.text === "Ctrl+2") {
            result.secondShortcut = row.index
            result.path = row.modelData.absolutePath || row.modelData.path
          }
        }
      }
    }
    return JSON.stringify(result)
  }

  // A header creates a real, nonzero ListView origin. Check it through
  // wheel input without substituting scroll bounds or positioning methods.
  property Component header: Component { Item { height: 64 } }
  function layoutResults(): void {
    view.header = header
    // Keep the fixture's rows instantiated for geometric endpoint checks.
    view.cacheBuffer = Math.ceil(view.contentHeight * 2)
    view.forceLayout()
  }
}
'''

WINDOW_INPUT = r'''
// Deliver input to the real Quick window so hit testing, focus and WheelHandler
// all run. Qt Quick Test's mouseWheel helper only supplies angle deltas.
#include <QCoreApplication>
#include <QKeySequence>
#include <QQmlExtensionPlugin>
#include <QQuickItem>
#include <QQuickWindow>
#include <QTest>
#include <QWheelEvent>
#include <qqml.h>

class WindowInput : public QObject {
    Q_OBJECT
public:
    Q_INVOKABLE void wheel(QQuickItem *view, QPoint pixels, QPoint angles, int phase) {
        auto *window = view->window();
        const auto center = view->boundingRect().center();
        const auto pos = view->mapToScene(center);
        QWheelEvent event(pos, view->mapToGlobal(center), pixels, angles,
                          Qt::NoButton, Qt::NoModifier, Qt::ScrollPhase(phase), false);
        QCoreApplication::sendEvent(window, &event);
    }

    Q_INVOKABLE void key(QQuickItem *view, const QString &sequence) {
        const auto chord = QKeySequence::fromString(sequence, QKeySequence::PortableText)[0];
        QTest::keyClick(view->window(), chord.key(), chord.keyboardModifiers());
    }
};

class InputPlugin : public QQmlExtensionPlugin {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID QQmlExtensionInterface_iid)
    void registerTypes(const char *uri) override {
        qmlRegisterType<WindowInput>(uri, 1, 0, "WindowInput");
    }
};

#include "input.moc"
'''

HARNESS = r'''#!/bin/sh
# Stand-in for the codex and claude commands.
name=${0##*/}
printf '%s %s\n' "$name" "$*" >> "$E2E/calls"
signed_in() { [ -e "$E2E/$name-signed-in" ]; }
case "$name $*" in
  "codex login status")
    if signed_in; then echo 'Logged in using ChatGPT' >&2; else echo 'Not logged in' >&2; exit 1; fi ;;
  "claude auth status --json")
    while [ -e "$E2E/hold-claude-status" ]; do sleep 0.1; done
    if [ -e "$E2E/claude-broken" ]; then echo "error: unknown option '--json'" >&2; exit 1; fi
    if signed_in; then echo '{"loggedIn": true, "email": "person@example.test"}'
    else echo '{"loggedIn": false}'; exit 1; fi ;;
  "codex app-server")
    need=true; [ ! -e "$E2E/codex-own-provider" ] || need=false
    while read -r line; do
      case $line in
        *'"initialize"'*) echo '{"id":1,"result":{}}' ;;
        *'"account/read"'*) echo '{"id":2,"result":{"account":null,"requiresOpenaiAuth":'$need'}}' ;;
      esac
    done ;;
  "codex login"|"claude auth login")
    [ ! -e "$E2E/login-abandoned" ] || exit 1
    rm -f "$E2E/login-expired" "$E2E/prompt-refused"
    : > "$E2E/$name-signed-in" ;;
  *) echo "unexpected: $name $*" >> "$E2E/unexpected"; exit 64 ;;
esac
'''

GHOSTTY = r'''#!/bin/sh
printf 'ghostty %s\n' "$*" >> "$E2E/calls"
while [ -e "$E2E/hold-terminal" ]; do sleep 0.1; done
while [ "$1" != -e ]; do shift; done
shift
exec "$@" < /dev/null
'''

ADAPTER = r'''
const fs = require("node:fs"), base = process.env.E2E;
const harness = process.argv[2];
fs.appendFileSync(`${base}/calls`, `adapter ${harness}\n`);
const prompts = [];
require("node:readline").createInterface({ input: process.stdin }).on("line", line => {
  const { id, method, params } = JSON.parse(line);
  if (id === undefined) return;
  const send = message => console.log(JSON.stringify({ jsonrpc: "2.0", ...message }));
  if (method === "initialize") return send({ id, result: { protocolVersion: 1, _meta: { steering: { supported: process.env.E2E_IMAGE_EDITS === "1" } }, agentCapabilities: { promptCapabilities: { image: true } } } });
  if (method === "session/new") {
    if (fs.existsSync(`${base}/login-expired`))
      return send({ id, error: { code: -32000, message: "Authentication required" } });
    return send({ id, result: { sessionId: "s",
      modes: { currentModeId: "default", availableModes: [harness === "claude" ? { id: "default", name: "Manual" }
        : { id: "default", name: "Ask", _meta: { kind: "standard" } }] },
      configOptions: [{ id: "model", category: "model", type: "select", name: "Model", currentValue: `${harness}-one`,
        options: [{ name: `${harness} One`, value: `${harness}-one` }, { name: `${harness} Two`, value: `${harness}-two` }] }] } });
  }
  if (method === "session/set_config_option") {
    fs.appendFileSync(`${base}/calls`, `model ${params.value}\n`);
    return send({ id, result: { configOptions: [] } });
  }
  if (method === "session/prompt") {
    if (process.env.E2E_CLIPBOARD_PROMPTS)
      fs.appendFileSync(process.env.E2E_CLIPBOARD_PROMPTS, JSON.stringify(params.prompt) + "\n");
    const text = params.prompt[0].text, images = params.prompt.length - 1;
    if (fs.existsSync(`${base}/hold-image-failure`)) {
      const timer = setInterval(() => {
        if (fs.existsSync(`${base}/hold-image-failure`)) return;
        clearInterval(timer);
        send({ id, error: { code: -32603, message: "Disposable provider failed the image prompt" } });
      }, 50);
      return;
    }
    if (text === "crash") process.exit(9);
    if (fs.existsSync(`${base}/key-rejected`)) {
      fs.rmSync(`${base}/key-rejected`);
      return send({ id, error: { code: -32603, message: "Internal error", data: { message: "401 Unauthorized",
        codexErrorInfo: { responseStreamDisconnected: { httpStatusCode: 401 } } } } });
    }
    if (fs.existsSync(`${base}/prompt-refused`))
      return send({ id, error: { code: -32000, message: "Authentication required" } });
    prompts.push(text);
    send({ method: "session/update", params: { sessionId: "s", update: { sessionUpdate: "agent_message_chunk",
      messageId: String(prompts.length), content: { type: "text", text: `heard ${prompts.join("+")}${images ? " and an image" : ""}` } } } });
    return send({ id, result: { stopReason: "end_turn" } });
  }
  send({ id, result: {} });
});
'''

TRANSCRIPT_PROBE = r'''
import QtQuick
import QtTest
import Quickshell.Io

Item {
  id: probe
  required property Repeater turns
  required property Flickable viewport
  parent: viewport
  TestEvent { id: input }

  function editor(row) {
    return turns.itemAt(row)?.children.find(item => item.visible && item instanceof TextEdit)
  }

  // Sample a character inside the word in the laid-out document. This uses
  // the same coordinates for the pointer selection and for the link hit test.
  function point(editor, word) {
    const position = editor.getText(0, editor.length).indexOf(word)
    if (position < 0) return null
    const rect = editor.positionToRectangle(position + 1)
    return Qt.point(rect.x + 1, rect.y + rect.height / 2)
  }

  IpcHandler {
    target: "transcript"
    function row(index: int): string {
      const editor = probe.editor(index)
      if (!editor) return "{}"
      const end = editor.positionToRectangle(editor.length)
      const bottom = editor.mapToItem(probe.viewport, end.x, end.y + end.height).y
      const strip = probe.turns.itemAt(index).children.find(item => item.visible && item instanceof ListView)
      const image = strip?.itemAtIndex(0)
      const reply = probe.turns.itemAt(index + 1)
      const imageBelowText = image && strip.y >= editor.y + editor.contentHeight &&
        reply && strip.mapToItem(reply, 0, strip.height).y <= 0
      return JSON.stringify({
        text: editor.getText(0, editor.length), italic: editor.font.italic,
        size: editor.font.pixelSize, focused: editor.activeFocus,
        selected: editor.selectedText, bold: editor.cursorSelection.font.bold,
        imageBelowText: !!imageBelowText && image.status === Image.Ready && image.paintedWidth > 0,
        tailInScrolledView: probe.viewport.contentY > probe.viewport.originY &&
          bottom > 0 && bottom <= probe.viewport.height
      })
    }
    function link(index: int, word: string): string {
      const editor = probe.editor(index)
      const p = probe.point(editor, word)
      return p ? editor.linkAt(p.x, p.y) : ""
    }
    function selectWord(index: int, word: string): void {
      const editor = probe.editor(index)
      const p = probe.point(editor, word)
      if (p) input.mouseDoubleClickSequence(editor, p.x, p.y, Qt.LeftButton, Qt.NoModifier, -1)
    }
    function zoomIn(): void { input.keyClick(Qt.Key_Equal, Qt.ControlModifier, -1) }
  }
}
'''

# A focused Wayland client owns all representations of a single clipboard offer.
# Keep it alive while Ask reads the selection through its production wl-paste path.
CLIPBOARD_OWNER = r'''
import sys
from pathlib import Path
from PyQt6.QtCore import QMimeData, Qt
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication, QWidget

app = QApplication(sys.argv)
root = Path(sys.argv[1])
kind = sys.argv[2]
paths = [root / "z first.png", root / "a second.jpg"]
for path, color in zip(paths, ("#108070", "#ff8040")):
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path))

class Owner(QWidget):
    def keyPressEvent(self, event):
        if event.key() != Qt.Key.Key_F2:
            return
        offer = QMimeData()
        offer.setText("competing clipboard text")
        if kind == "screenshot":
            offer.setHtml("<span>competing HTML</span>")
            offer.setData("image/png", paths[0].read_bytes())
        else:
            offer.setData("text/uri-list", "".join(p.as_uri() + "\r\n" for p in paths).encode())
        app.clipboard().setMimeData(offer)

window = Owner()
window.resize(120, 80)
window.show()
sys.exit(app.exec())
'''

WAYFIRE = "[core]\nplugins = ipc stipc\nxwayland = false\n"


def prepare(scratch):
    """Build the settings command and bridge dependencies together."""
    agent, modules = os.environ.get("GOOARCHY_AGENT_BIN"), os.environ.get("ASK_NODE_MODULES")
    jobs = []
    if not agent:
        agent = scratch / "target/debug/gooarchy-agent"
        jobs.append(subprocess.Popen(
            ["cargo", "build", "--locked", "--package", "gooarchy-agent", "--target-dir", scratch / "target"],
            cwd=SOURCE / "system-tools"))
    if not modules:
        bridge = scratch / "npm"
        bridge.mkdir()
        for name in ("package.json", "package-lock.json"):
            shutil.copy(SOURCE / "ask/bridge" / name, bridge)
        modules = bridge / "node_modules"
        jobs.append(subprocess.Popen(
            ["npm", "ci", "--omit=optional", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=bridge))
    if any([job.wait() for job in jobs]):
        sys.exit("Could not build the tools this test runs.")
    return Path(agent).resolve(), Path(modules).resolve()


class AskHarness(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="ask-e2e-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.processes = []
        self.addCleanup(self.stop)
        self.bin, self.runtime = self.base / "bin", self.base / "run"
        for directory in (self.bin, self.runtime, self.base / "home", self.base / "config/gooarchy"):
            directory.mkdir(parents=True)
        self.runtime.chmod(0o700)
        self.app = self.base / "ask"
        shutil.copytree(SOURCE / "ask", self.app, ignore=shutil.ignore_patterns("node_modules"))
        (self.app / "bridge/node_modules").symlink_to(BUILD[1])
        (self.app / "E2eDriver.qml").write_text(DRIVER)
        with open(self.app / "qmldir", "a") as qmldir:
            qmldir.write("E2eDriver 1.0 E2eDriver.qml\n")
        # Quickshell does not let a script walk its windows, so name them here.
        self.hook("shell.qml", "  Ask { id: ask }\n", "  E2eDriver { host: ask }\n")
        self.hook("Ask.qml", "  id: root\n", "  readonly property var e2eWindows: [settings]\n")
        self.hook("Conversation.qml", "  id: root\n", "  readonly property var e2eWindows: [panel, pinnedWindow]\n")
        self.hook("first-login.qml", "  id: root\n",
                  "  readonly property var e2eWindows: [setupWindow]\n  E2eDriver { host: root }\n")
        self.hook("first-login.qml", "  FloatingWindow {\n", "    id: setupWindow\n")
        (self.base / "adapter.cjs").write_text(ADAPTER)
        self.script("gooarchy", f'#!/bin/sh\nshift\nexec "{BUILD[0]}" "$@"\n')
        self.script("ghostty", GHOSTTY)
        self.script("codex", HARNESS)
        self.script("claude", HARNESS)
        (self.base / "calls").touch()
        node = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()
        (self.bin / "node").symlink_to(node)
        adapter = [node, str(self.base / "adapter.cjs")]
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.base / "home"), "E2E": str(self.base),
            "XDG_RUNTIME_DIR": str(self.runtime), "XDG_CONFIG_HOME": str(self.base / "config"),
            "LANG": "C.UTF-8", "QT_QPA_PLATFORM": "wayland", "QT_QUICK_BACKEND": "software",
            "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman", "WLR_LIBINPUT_NO_DEVICES": "1",
            "ASK_CODEX_ACP_COMMAND": json.dumps([*adapter, "codex"]),
            "ASK_CLAUDE_ACP_COMMAND": json.dumps([*adapter, "claude"]),
        }
        config = self.base / "wayfire.ini"
        config.write_text(WAYFIRE)
        self.start(["wayfire", "-c", config], "wayfire.log")
        self.until(lambda: list(self.runtime.glob("wayland-?")), "the compositor")
        self.env["WAYLAND_DISPLAY"] = next(self.runtime.glob("wayland-?")).name

    def enable_scroll_driver(self):
        module = self.base / "imports/AskTestInput"
        module.mkdir(parents=True)
        (module / "qmldir").write_text("module AskTestInput\nplugin windowinput\n")
        (module / "input.cpp").write_text(WINDOW_INPUT)
        libexec = subprocess.check_output(
            ["pkg-config", "--variable=libexecdir", "Qt6Core"], text=True).strip()
        packages = ["Qt6Quick", "Qt6Test"]
        flags = subprocess.check_output(["pkg-config", "--cflags", *packages], text=True).split()
        libs = subprocess.check_output(["pkg-config", "--libs", *packages], text=True).split()
        subprocess.run([Path(libexec) / "moc", *flags, "input.cpp", "-o", "input.moc"],
                       cwd=module, check=True)
        subprocess.run(["c++", "-std=c++17", "-shared", "-fPIC", "input.cpp",
                        "-o", "libwindowinput.so", *flags, *libs], cwd=module, check=True)
        self.env["QML_IMPORT_PATH"] = str(module.parent)
        (self.app / "ScrollDriver.qml").write_text(SCROLL_DRIVER)
        with (self.app / "qmldir").open("a") as qmldir:
            qmldir.write("ScrollDriver 1.0 ScrollDriver.qml\n")
        self.hook("Conversation.qml", "  id: root\n",
                  "  ScrollDriver { conversation: root; anchor: anchorScroll; transcript: surface; menu: inlineResults; files: fileList }\n")
        # Substitute search data, leaving query handling, delegates and actions
        # in the shipped QML. Record which path the selected shortcut opened.
        (self.app / "bridge/files.js").write_text("""
import { createInterface } from 'node:readline'
const rows = Array.from({length: 40}, (_, i) => ({ name: 'Result ' + i, path: '/fixture/' + i }))
createInterface({input: process.stdin}).on('line', line => {
  const {id, query} = JSON.parse(line)
  console.log(JSON.stringify({id, rows: query === 'result' ? rows : [], complete: true}))
})
""")
        self.script("xdg-open", '#!/bin/sh\nprintf "%s\\n" "$1" >> "$E2E/opened"\n')

    def script(self, name, text):
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o755)

    def hook(self, name, after, line):
        path = self.app / name
        text = path.read_text()
        self.assertIn(after, text)
        path.write_text(text.replace(after, after + line, 1))

    def start(self, command, log):
        with open(self.base / log, "wb") as output:
            process = subprocess.Popen(command, env=self.env, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=output, start_new_session=True)
        self.processes.append(process)
        return process

    def stop(self):
        for process in reversed(self.processes):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()

    def settings_file(self, default=None, ask=None):
        (self.base / "config/gooarchy/agent.json").write_text(json.dumps({
            "version": 1, "default": default or {}, "overrides": {"ask": ask or {}}, "askMigration": 1}))

    def saved(self):
        return json.loads((self.base / "config/gooarchy/agent.json").read_text())

    def mark(self, name, present=True):
        (self.base / name).touch() if present else (self.base / name).unlink()

    def calls(self):
        return (self.base / "calls").read_text().splitlines()

    def launch(self, page="shell.qml"):
        self.page = self.app / page
        if page == "shell.qml":
            # Install the desktop entry's command against this test's QML tree.
            launcher = (SOURCE / "ask/gooarchy-ask").read_text()
            prefix = "app=/usr/share/gooarchy/ask\n"
            self.assertEqual(launcher.count(prefix), 1)
            self.script("gooarchy-ask", launcher.replace(prefix, f"app={shlex.quote(str(self.app))}\n"))
            self.addCleanup(self.stop_launcher)
            self.invoke_launcher()
        else:
            self.process = self.start(["qs", "-p", self.page], "qs.log")
        self.until(lambda: self.ipc("texts", check=False), "the window")

    def invoke_launcher(self):
        with open(self.base / "qs.log", "ab") as log:
            result = subprocess.run(["gooarchy-ask"], env=self.env, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=WAIT)
        self.assertEqual(result.returncode, 0, self.logs())

    def launcher_instances(self):
        output = subprocess.check_output(["qs", "-p", self.app, "list", "--json"],
                                         env=self.env, timeout=WAIT)
        # Quickshell 0.3 prints this message, not an empty JSON list, once no instance remains.
        if b"No running instances" in output:
            return []
        return [instance["id"] for instance in json.loads(output)]

    def stop_launcher(self):
        # The production launcher daemonizes. Target only this private instance.
        subprocess.run(["qs", "-p", self.app, "kill"], env=self.env, capture_output=True, timeout=WAIT)

    def ipc(self, *args, check=True, target="e2e"):
        result = subprocess.run(["qs", "-p", self.page, "ipc", "call", target, *args],
                                env=self.env, capture_output=True, text=True)
        if result.returncode:
            if check:
                self.fail(result.stdout + result.stderr + self.logs())
            return ""
        return result.stdout.strip()

    def logs(self):
        return "\n".join(f"--- {name}\n{(self.base / name).read_text()[-3000:]}"
                         for name in ("qs.log", "calls", "clipboard.log", "wayfire.log") if (self.base / name).exists())

    def texts(self):
        return json.loads(self.ipc("texts"))

    def until(self, condition, what):
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            value = condition()
            if value:
                return value
            if hasattr(self, "process") and self.process.poll() is not None:
                break
            time.sleep(0.1)
        shown = self.ipc("texts", check=False) if hasattr(self, "page") else ""
        self.fail(f"Did not see {what}.\nShown: {shown}\n{self.logs()}")

    def see(self, text):
        self.until(lambda: any(text in shown for shown in self.texts()), repr(text))

    def click(self, label):
        self.until(lambda: self.ipc("click", label) == "ok", f"the {label!r} control")

    def send(self, text):
        self.until(lambda: self.ipc("send", text) == "ok", "the prompt box")

    def shoot(self, name):
        if SCREENSHOTS:
            time.sleep(0.8)  # let the window's fade finish
            subprocess.run(["grim", SCREENSHOTS / f"{name}.png"], env=self.env, check=True)

    def tearDown(self):
        # Every harness command outside the status and login ones is a failure.
        self.assertFalse((self.base / "unexpected").exists(), self.logs())

    def wayfire(self, method, data):
        endpoint = self.until(lambda: next(self.runtime.glob("wayfire-*.socket"), None), "Wayfire IPC")
        body = json.dumps({"method": method, "data": data}).encode()
        with socket.socket(socket.AF_UNIX) as peer:
            peer.settimeout(WAIT)
            peer.connect(str(endpoint))
            peer.sendall(struct.pack("<I", len(body)) + body)
            with peer.makefile("rb") as reply:
                size, = struct.unpack("<I", reply.read(4))
                self.assertNotIn("error", json.loads(reply.read(size)))

    def stroke(self, *keys):
        for state, sequence in ((True, keys), (False, reversed(keys))):
            for key in sequence:
                self.wayfire("stipc/feed_key", {"key": "KEY_" + key, "state": state})

    def check_clipboard_prompt(self, kind, expected, edit_images=False):
        capture = self.base
        evidence = os.environ.get("ASK_CLIPBOARD_EVIDENCE")
        if evidence:
            root = Path(evidence).resolve()
            root.mkdir(parents=True, exist_ok=True)
            capture = Path(tempfile.mkdtemp(prefix=self._testMethodName + "-", dir=root))
        prompt_log = capture / "prompts.jsonl"
        self.env["E2E_CLIPBOARD_PROMPTS"] = str(prompt_log)
        self.start([sys.executable, "-c", CLIPBOARD_OWNER, capture, kind], "clipboard.log")
        required = {"text/plain", "image/png", "text/html"} if kind == "screenshot" else {"text/plain", "text/uri-list"}

        def offered():
            self.stroke("F2")
            types = subprocess.run(["wl-paste", "--list-types"], env=self.env, text=True,
                                   capture_output=True, timeout=WAIT)
            return types.returncode == 0 and required <= set(types.stdout.splitlines())

        self.until(offered, "the Wayland offer with competing text and image content")
        if edit_images:
            self.env["E2E_IMAGE_EDITS"] = "1"
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-signed-in")
        self.launch()
        self.until(lambda: self.ipc("promptFocused") == "true", "Ask keyboard focus")
        self.stroke("LEFTCTRL", "V")
        self.until(lambda: self.ipc("attachments") == str(len(expected)), "the pasted image attachments")
        self.assertEqual(self.ipc("draft"), "")
        def assert_prompt(index, text, files):
            prompts = [json.loads(line) for line in prompt_log.read_text().splitlines()]
            self.assertEqual(len(prompts), index + 1)
            caption, *images = prompts[index]
            self.assertEqual(caption, {"type": "text", "text": text})
            self.assertEqual(len(images), len(files))
            for block, (filename, mime) in zip(images, files):
                self.assertEqual((block["type"], block["mimeType"]), ("image", mime))
                self.assertEqual(base64.b64decode(block["data"], validate=True), (capture / filename).read_bytes())

        if edit_images:
            # Remove the first draft thumbnail through its visible × control.
            self.assertEqual(self.ipc("removeImage", "0"), "ok")
            self.until(lambda: self.ipc("attachments") == "1", "one remaining draft image")
            self.send("remaining")
            self.see("heard remaining and an image")
            assert_prompt(0, "remaining", expected[1:])
            self.assertEqual(self.ipc("attachments"), "0")

            # Paste again, submit, then compose another draft during the request.
            self.stroke("LEFTCTRL", "V")
            self.until(lambda: self.ipc("attachments") == "2", "the next image draft")
            self.mark("hold-image-failure")
            self.send("original")
            self.until(lambda: prompt_log.exists() and len(prompt_log.read_text().splitlines()) == 2,
                       "the submitted original at the provider")
            self.ipc("writeDraft", "next draft")
            self.mark("hold-image-failure", False)
            self.see("Failed original: original")
            # Text steering is allowed during a request; image paste waits for it to finish.
            self.stroke("LEFTCTRL", "V")
            self.until(lambda: self.ipc("attachments") == "2", "the independent draft images")
            assert_prompt(1, "original", expected)
            self.assertEqual(self.ipc("draft"), "next draft")
            # The failed group's first image can be removed without changing the draft.
            self.assertEqual(self.ipc("removeImage", "0"), "ok")
            self.click("Retry original")
            self.see("heard remaining+original and an image")
            assert_prompt(2, "original", expected[1:])
            self.assertEqual(self.ipc("draft"), "next draft")
            self.assertEqual(self.ipc("attachments"), "2")
            self.send("next draft")
            self.see("heard remaining+original+next draft and an image")
            assert_prompt(3, "next draft", expected)
            self.assertEqual(self.ipc("attachments"), "0")
        else:
            self.send("describe")
            self.see("heard describe and an image")
            assert_prompt(0, "describe", expected)

    def test_clipboard_screenshot_beats_text(self):
        self.check_clipboard_prompt("screenshot", [("z first.png", "image/png")])

    def test_clipboard_file_uris_beat_text_and_keep_order(self):
        self.check_clipboard_prompt("files", [("z first.png", "image/png"), ("a second.jpg", "image/jpeg")], edit_images=True)

    def test_installed_calculator_replies(self):
        subprocess.run([sys.executable, SOURCE / "tests/ask-calculator-e2e.py",
                        self.app / "bridge/math.js"], env=self.env, check=True)

    def test_signed_out_prompt_opens_sign_in_and_is_then_answered(self):
        for harness, login in (("codex", "codex login"), ("claude", "claude auth login")):
            with self.subTest(harness):
                self.settings_file(default={"harness": harness})
                self.mark("hold-terminal")
                if not hasattr(self, "page"):
                    self.launch()
                self.see("installed but not signed in")
                self.shoot(f"ask-{harness}-signed-out")
                self.send("hello")
                self.until(lambda: any(call.startswith("ghostty") for call in self.calls()), "the terminal")
                self.assertEqual(self.ipc("overlay"), "hidden")
                self.assertNotIn(f"adapter {harness}", self.calls())
                self.mark("hold-terminal", False)
                self.see("heard hello")
                self.assertEqual(self.ipc("overlay"), "shown")
                self.assertIn(login, self.calls())
                (self.base / "calls").write_text("")
                self.ipc("toggle")
                self.settings_file(default={"harness": "claude"})
                self.ipc("toggle")

    def test_unfinished_sign_in_keeps_the_draft(self):
        self.settings_file(default={"harness": "codex"})
        self.mark("login-abandoned")
        self.launch()
        self.see("installed but not signed in")
        self.send("keep me")
        self.until(lambda: "codex login" in self.calls(), "the login command")
        self.see("Sign in…")
        self.assertEqual(self.ipc("draft"), "keep me")
        self.assertNotIn("adapter codex", self.calls())
        self.mark("login-abandoned", False)
        self.send("keep me")
        self.see("heard keep me")

    def test_prompt_after_a_lost_session_starts_a_new_one(self):
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-signed-in")
        self.launch()
        self.send("first")
        self.see("heard first")
        self.send("crash")
        self.see("closed the connection")
        self.send("second")
        self.see("heard second")
        shown = [text.strip() for text in self.texts()]
        self.assertIn("heard first", shown)
        self.assertEqual(len([text for text in shown if "does not remember" in text]), 1)
        self.assertNotIn("Start new session", shown)
        self.shoot("ask-after-lost-session")
        self.assertFalse(any(call.startswith("ghostty") for call in self.calls()))

    def shown(self, text):
        return [shown.strip() for shown in self.texts()].count(text)

    def terminals(self):
        return len([call for call in self.calls() if call.startswith("ghostty")])

    def test_signing_out_while_ask_runs_opens_sign_in_on_the_next_prompt(self):
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-signed-in")
        self.launch()
        self.send("before")
        self.see("heard before")

        # Repeated desktop launches hide and reopen a single overlay in the same instance.
        instances = self.launcher_instances()
        self.assertEqual(len(instances), 1)
        self.assertEqual(self.ipc("visibleOverlays"), "1")
        self.invoke_launcher()
        self.until(lambda: self.ipc("visibleOverlays") == "0", "the overlay to hide")
        self.assertEqual(self.launcher_instances(), instances)
        self.mark("codex-signed-in", False)
        self.mark("login-expired")
        self.invoke_launcher()
        self.until(lambda: self.ipc("visibleOverlays") == "1", "one visible overlay")
        self.assertEqual(self.launcher_instances(), instances)
        self.send("hello")
        self.see("heard hello")
        self.assertEqual(self.terminals(), 1)
        self.assertEqual(self.shown("hello"), 1)

        # The same window: the running session refuses the prompt itself.
        self.mark("codex-signed-in", False)
        self.mark("prompt-refused")
        self.ipc("attach")
        self.send("again")
        self.see("heard again and an image")
        self.assertEqual(self.terminals(), 2)
        self.assertEqual(self.shown("again"), 1)
        self.assertEqual(self.shown("heard hello"), 1)
        self.assertEqual(len([text for text in self.texts() if "does not remember" in text]), 1)

        # Stopping the desktop instance releases it for a fresh launch.
        self.stop_launcher()
        self.until(lambda: not self.launcher_instances(), "the desktop instance to stop")
        self.invoke_launcher()
        self.until(lambda: self.ipc("texts", check=False), "the replacement window")
        replacement = self.launcher_instances()
        self.assertEqual(len(replacement), 1)
        self.assertNotEqual(replacement, instances)
        self.assertEqual(self.ipc("visibleOverlays"), "1")
        self.send("after relaunch")
        self.see("heard after relaunch")
        self.assertEqual(self.terminals(), 2)

    def test_rejected_codex_key_opens_sign_in(self):
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-signed-in")
        self.mark("key-rejected")
        self.launch()
        self.send("hello")
        self.see("heard hello")
        self.assertEqual(self.terminals(), 1)

    def test_check_again_keeps_the_prompt_focused(self):
        self.settings_file(default={"harness": "codex"})
        self.launch()
        self.see("installed but not signed in")
        self.until(lambda: self.ipc("promptFocused") == "true", "the prompt to take focus")
        self.mark("codex-signed-in")
        self.click("Check again")
        self.until(lambda: "Check again" not in self.texts(), "the notice to go")
        self.assertEqual(self.ipc("promptFocused"), "true")

    def test_refused_login_without_a_new_one_asks_once_and_keeps_the_prompt(self):
        self.settings_file(default={"harness": "codex"})
        for refusal in ("login-expired", "prompt-refused"):
            with self.subTest(refusal):
                # The status command still reports the login the session refuses.
                self.mark("codex-signed-in")
                self.mark("login-abandoned")
                self.mark(refusal)
                before = self.terminals()
                if hasattr(self, "page"):
                    self.ipc("toggle")
                    self.ipc("toggle")
                else:
                    self.launch()
                self.send("keep me")
                self.see("needs you to sign in")
                time.sleep(1)
                self.assertEqual(self.terminals(), before + 1)
                self.assertEqual(self.ipc("draft"), "keep me")
                self.mark("login-abandoned", False)
                self.send("keep me")
                self.see("heard keep me")

    def test_second_window_leaves_a_prompt_waiting_for_sign_in(self):
        self.settings_file(default={"harness": "codex"})
        self.mark("hold-terminal")
        self.launch()
        self.see("installed but not signed in")
        self.send("held")
        self.until(lambda: self.terminals() == 1, "the terminal")
        self.ipc("pin")
        self.ipc("toggle")
        self.until(lambda: self.ipc("overlay") == "shown", "a second window")
        checks = self.calls().count("codex app-server")
        self.click("Check again")
        self.until(lambda: self.calls().count("codex app-server") > checks, "another check")
        self.see("installed but not signed in")
        self.mark("hold-terminal", False)
        self.see("heard held")
        self.assertEqual(self.terminals(), 1)

    def test_settings_shows_a_permission_ask_does_not_share(self):
        self.settings_file(default={"harness": "codex", "permission": {"mode": "yolo", "harness": "codex"}})
        self.mark("codex-signed-in")
        self.launch()
        self.see("YOLO")
        self.ipc("permission", "permission")
        self.until(lambda: self.saved()["overrides"]["ask"] == {"permission": {"mode": "ask"}}, "Ask's permission")
        self.ipc("settings")
        self.see("Permission")
        chosen = json.loads(self.ipc("chosen"))
        self.assertIn("Codex", chosen)
        self.assertIn("Ask", chosen)
        self.assertNotIn("System default", chosen)
        self.click("System default")
        self.see("Using Codex · Codex’s own default · Permission: YOLO")
        self.assertEqual(json.loads(self.ipc("chosen")), ["System default"])

    def test_switching_harness_withdraws_the_old_models(self):
        self.settings_file(ask={"harness": "codex"})
        self.mark("codex-signed-in")
        self.mark("claude-signed-in")
        self.mark("hold-claude-status")
        self.launch()
        self.ipc("settings")
        self.until(lambda: self.ipc("pick", "codex-two") == "ok", "Codex's models")
        self.until(lambda: "model" in self.saved()["overrides"]["ask"], "the saved model")
        self.click("Claude")
        self.see("Checking Claude")
        self.assertEqual(self.ipc("pick", "codex-one"), "missing")
        self.mark("hold-claude-status", False)
        self.until(lambda: self.ipc("pick", "claude-two") == "ok", "Claude's models")

    def test_provider_without_an_openai_login_is_ready(self):
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-own-provider")
        self.launch()
        self.send("hello")
        self.see("heard hello")
        self.assertFalse(any(call.startswith("ghostty") for call in self.calls()))

    def test_transcript_keeps_prompt_and_reply_formatting(self):
        (self.app / "TranscriptProbe.qml").write_text(TRANSCRIPT_PROBE)
        with (self.app / "qmldir").open("a") as qmldir:
            qmldir.write("TranscriptProbe 1.0 TranscriptProbe.qml\n")
        self.hook("Conversation.qml", "  id: root\n",
                  "  TranscriptProbe { turns: messageRepeater; viewport: surface }\n")
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-signed-in")
        self.launch()

        def probe(action, *args):
            return self.ipc(action, *map(str, args), target="transcript")

        def row(index):
            return json.loads(probe("row", index))

        prompt = "**bold** [guide](https://example.test/)"
        reply = "heard bold guide and an image"
        self.ipc("attach")
        self.send(prompt)
        self.until(lambda: row(1).get("text") == reply, "the formatted reply")
        self.until(lambda: self.ipc("promptFocused") == "true", "focus back in the composer")
        self.assertEqual(row(0)["text"], prompt)
        self.assertTrue(row(0)["italic"])
        self.assertFalse(row(1)["italic"])
        self.assertEqual(probe("link", 0, "guide"), "")
        self.assertEqual(probe("link", 1, "guide"), "https://example.test/")
        self.until(lambda: row(0)["imageBelowText"], "the submitted thumbnail under the prompt")
        self.assertFalse(row(1)["imageBelowText"])

        for index in (0, 1):
            with self.subTest(row=index):
                before = row(index)["size"]
                probe("selectWord", index, "bold")
                selected = row(index)
                self.assertTrue(selected["focused"], selected)
                self.assertEqual(selected["selected"].strip(), "bold")
                self.assertEqual(selected["bold"], index == 1)
                probe("zoomIn")
                self.until(lambda: row(index)["size"] > before, "Ctrl+= in the selected turn")

        # Fill the viewport with short exchanges. The last reply should come
        # into view on its own, even after the reader selected transcript text.
        history = "heard bold guide"
        for turn in range(1, 7):
            followup = f"follow up {turn}"
            history += "+" + followup
            self.send(followup)
            reply_index = 2 * turn + 1
            self.until(lambda: row(reply_index).get("text") == history, f"reply to {followup}")
            self.until(lambda: self.ipc("promptFocused") == "true", "focus back in the composer")
            self.assertEqual(row(2 * turn)["text"], followup)
        self.until(lambda: row(reply_index)["tailInScrolledView"], "the latest reply in the scrolled viewport")
        self.assertEqual(row(0)["text"], prompt)
        self.assertTrue(row(0)["imageBelowText"])
        self.assertEqual(row(1)["text"], reply)

    def test_missing_and_unresponsive_harnesses_are_named(self):
        self.settings_file(default={"harness": "codex"})
        (self.bin / "codex").unlink()
        if shutil.which("codex", path="/usr/bin:/bin"):
            self.skipTest("codex is installed system-wide")
        self.launch()
        self.see("Codex is not installed")
        self.ipc("toggle")
        self.settings_file(default={"harness": "claude"})
        self.mark("claude-broken")
        self.ipc("toggle")
        self.see("Claude Code is installed but did not answer")

    def test_scroll_transcript_then_navigate_results(self):
        self.enable_scroll_driver()
        self.settings_file(default={"harness": "codex"})
        self.mark("codex-signed-in")
        # The compositor's virtual pointer starts over the card, and hovering a
        # result selects it. Rest it in a corner as a keyboard user would.
        self.wayfire("stipc/move_cursor", {"x": 1, "y": 1})
        self.launch()

        def scroll(action, *args):
            return self.ipc(action, *map(str, args), target="scroll")

        def state():
            return json.loads(scroll("state"))

        def expect(predicate, description):
            def observed():
                current = state()
                return current if predicate(current) else None
            return self.until(observed, description)

        def start_at_top():
            scroll("stroke", 100000)
            expect(lambda s: abs(s["y"] - s["min"]) <= 1, "the top of the viewport")
            time.sleep(0.15)  # release the pixel gesture at the boundary
            return state()["y"]

        self.send("scrollback " * 260)
        self.see("heard scrollback")
        expect(lambda s: s["max"] > 600, "a transcript taller than the card")
        top = start_at_top()
        scroll("key", "PgDown")
        expect(lambda s: s["y"] > top + 8, "PageDown to scroll the transcript")
        start_at_top()
        scroll("widen")
        scroll("notch", -1, -1)
        expect(lambda s: s["x"] > 20 and s["y"] > top + 20, "both axes of a transcript notch")
        start_at_top()
        sampled = float(scroll("stroke", -24))
        self.assertAlmostEqual(sampled, top + 24, delta=1)
        expect(lambda s: s["y"] > sampled + 8, "the transcript to coast after release")

        start_at_top()
        released = float(scroll("releaseBeforeTailUpdate"))
        self.assertAlmostEqual(released, top + 24, delta=1)
        expect(lambda s: s["y"] > released + 8, "the explicit release to continue moving")
        scroll("stroke", -100000)
        expect(lambda s: abs(s["y"] - s["max"]) <= 1, "the end of the transcript")
        time.sleep(0.15)
        scroll("interruptAnchor")
        touched = expect(lambda s: s["interruptedY"] > top + 100, "wheel input during the glide")
        time.sleep(0.45)  # past the anchor's original landing time
        self.assertAlmostEqual(state()["y"], touched["interruptedY"], delta=1)

        # Each result shortcut opens its path and dismisses the overlay.
        for kind in ("menu", "files"):
            with self.subTest(kind=kind):
                if kind == "menu":
                    self.ipc("toggle")  # close the long transcript
                self.ipc("toggle")
                self.until(lambda: self.ipc("promptFocused") == "true", "the new prompt")
                scroll("showList", kind)
                expect(lambda s: s.get("count", 0) >= 40 and s["secondShortcut"] >= 0,
                       "the scrollable results and their shortcut labels")
                scroll("layoutResults")
                expect(lambda s: abs(s["min"]) > 1 and s["lastRowGap"] is not None,
                       "the final result to be laid out at a nonzero list origin")
                scroll("stroke", -100000)
                bottom = expect(lambda s: abs(s["lastRowGap"]) <= 1,
                                "the last row to meet the bottom of the viewport")
                self.assertAlmostEqual(float(scroll("stroke", -100)), bottom["y"], delta=1)
                top = start_at_top()
                if kind == "files":
                    selected_at = float(scroll("selectBeforeRelease"))
                    self.assertAlmostEqual(selected_at, top + 180, delta=1)
                    numbered = expect(lambda s: s["first"] > 0 and s["secondShortcut"] >= 0,
                                      "numbered rows after Down cancels the pending release")
                    self.assertEqual(numbered["current"], numbered["first"])
                    self.assertAlmostEqual(numbered["y"], selected_at, delta=1)
                    top = start_at_top()
                scroll("key", "Ctrl+J")
                expect(lambda s: s["y"] > top + 5, "Ctrl+J to scroll the list")
                top = start_at_top()
                scroll("notch", 0, -1)
                expect(lambda s: s["y"] > top + 5, "a click-wheel notch to scroll the list")
                top = start_at_top()
                sampled = float(scroll("stroke", -400))
                self.assertAlmostEqual(sampled, top + 400, delta=1)
                expect(lambda s: s["y"] > sampled + 15, "the list to coast")
                scroll("key", "Down")
                settled = expect(lambda s: s["first"] > 0 and s["secondShortcut"] >= 0,
                                 "numbered rows after the selection interrupts the coast")
                self.assertEqual(settled["current"], settled["first"])
                time.sleep(0.2)
                self.assertAlmostEqual(state()["y"], settled["y"], delta=1)
                self.assertEqual(settled["secondShortcut"], settled["first"] + 1)
                scroll("key", "Ctrl+2")
                self.assertEqual(state()["current"], settled["secondShortcut"])
                scroll("key", "Ctrl+2" if kind == "menu" else "Return")
                opened = self.base / "opened"
                self.until(lambda: opened.exists() and opened.read_text().splitlines()[-1:] == [settled["path"]],
                           "the file marked Ctrl+2 to open")
                opened.unlink()
                self.until(lambda: self.ipc("overlay") == "hidden", "the results to close")

    def test_menu_search_and_activation(self):
        self.hook("Conversation.qml", "  id: root\n", "  readonly property var e2eResults: inlineResults\n")
        # Use real desktop entries, calculator, menu delegates and action routing.
        # The file bridge's stdout is staged so even a fast runner sees partial results.
        data = self.base / "data"
        applications = data / "applications"
        applications.mkdir(parents=True)
        self.env["XDG_DATA_HOME"] = str(data)
        apps = [f"2+3 App {i:02}" for i in range(24)]

        def install_app(desktop_id, name):
            entry = applications / f"{desktop_id}.desktop"
            entry.write_text(f"[Desktop Entry]\nType=Application\nName={name}\nExec=/bin/true\n")
            return entry

        for i, name in enumerate(apps):
            install_app(f"menu-{i}", name)
        files = [f"File {i:02}" for i in range(24)]
        repos = [f"Repo {i:02}" for i in range(24)]
        home = self.base / "home"

        def matches(names):
            return [dict(name=name, path=str(home / name), relativePath=name) for name in names]

        (self.base / "matches.json").write_text(json.dumps(dict(rows=matches(files), repos=matches(repos))))
        (self.app / "bridge/files.js").write_text("""
import fs from "node:fs";
import { createInterface } from "node:readline";
const base = process.env.E2E;
const { rows, repos } = JSON.parse(fs.readFileSync(base + "/matches.json"));
createInterface({ input: process.stdin }).on("line", line => {
  const { id, query } = JSON.parse(line);
  const send = data => console.log(JSON.stringify({ id, ...data }));
  if (query === "single") return send({ rows: rows.slice(-1), repos: repos.slice(-1),
                                       repoCapped: true, complete: false, repoComplete: false });
  if (query !== "2+3") return send({ rows: [], repos: [] });
  send({ rows: rows.slice(0, 1), repos: repos.slice(0, 1), repoCapped: true,
         complete: false, repoComplete: false });
  const finish = () => {
    if (!fs.existsSync(base + "/finish-menu-search")) return setTimeout(finish, 30);
    send({ rows, totalMatched: 75, capped: true });
    send({ id: id - 1, rows: [], repos: [] });  // late reply to the previous query
    send({ repoOnly: true, repos, repoTotalMatched: repos.length });
  };
  finish();
});
""")
        record_action = """#!/usr/bin/python3
import json, os, sys
from pathlib import Path
with (Path(os.environ["E2E"]) / "calls").open("a") as calls:
    print(json.dumps([Path(sys.argv[0]).name, *sys.argv[1:]]), file=calls)
"""
        for name in ("wl-copy", "gtk-launch", "ghostty", "gdbus", "view-file", "edit-file"):
            self.script(name, record_action)
        (self.base / "config/gooarchy/ask.json").write_text(json.dumps(
            dict(fileOpenCommand=["view-file"], fileEditCommand=["edit-file"])))
        self.launch()

        def search(text):
            if self.ipc("overlay") == "hidden":
                self.ipc("toggle")
            self.until(lambda: self.ipc("menuQuery", text) == "true", "the prompt box")

        def labels():
            return json.loads(self.ipc("menuLabels"))

        def select(label):
            self.assertEqual(self.ipc("menuSelect", label), "true", self.logs())

        def activate(label, modifier="plain"):
            select(label)
            self.assertEqual(self.ipc("menuReturn", modifier), "true", self.logs())

        search("2+3")
        partial = ["24 apps", *apps[:2], files[0], "1+ repositories", "2 + 3 = 5", repos[0], *apps[2:17]]
        # Three individual slots belong to the file, repo and calculator.
        self.until(lambda: labels() == partial, f"partial search results {partial}")
        # Keep the query and its path stream open while the desktop catalog changes.
        exact_match = install_app("exact-match", "2+3")
        self.until(lambda: labels()[:3] == ["25 apps", "2+3", apps[0]], "the new top-ranked app")
        exact_match.unlink()
        self.until(lambda: labels() == partial, "the original ranking after uninstall")
        select(files[0])
        self.mark("finish-menu-search")
        combined = ["24 apps", *apps[:2], "75+ files", "24 repositories", "2 + 3 = 5",
                    *files[:2], *repos[:2]]
        for i in range(2, 6):
            combined.extend((apps[i], files[i], repos[i]))
        combined.append(apps[6])  # the twentieth individual, including the calculator
        self.until(lambda: labels() == combined, f"balanced search results {combined}")

        def expect_action(*args):
            call = json.dumps(args)
            self.until(lambda: call in self.calls(), call)
            self.assertEqual(self.ipc("overlay"), "hidden")

        # File 00 moved when the summary headers appeared. Return must follow it.
        self.assertEqual(self.ipc("menuReturn", "plain"), "true")
        expect_action("view-file", str(home / files[0]))
        for summary, names, modifier, args in (
            ("24 apps", apps, "plain", ["gtk-launch", "--", "menu-23"]),
            ("75+ files", files, "alt", ["edit-file", str(home / files[-1])]),
            ("24 repositories", repos, "plain", ["ghostty", f"--working-directory={home / repos[-1]}"]),
        ):
            with self.subTest(bucket=summary):
                search("2+3")
                self.until(lambda: labels() == combined, "the combined menu")
                activate(summary)
                self.until(lambda: labels() == [summary, *names], f"all rows under {summary}")
                activate(names[-1], modifier)
                expect_action(*args)

        search("@single")
        self.until(lambda: labels() == [files[-1]], "a directly actionable file")
        activate(files[-1], "shift")
        expect_action("wl-copy", str(home / files[-1]))
        search("^single")
        self.until(lambda: labels() == ["1+ repositories", repos[-1]], "a capped repository count")
        activate(repos[-1], "ctrl")
        expect_action("gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                      "--object-path", "/org/freedesktop/FileManager1", "--method",
                      "org.freedesktop.FileManager1.ShowItems", json.dumps([(home / repos[-1]).as_uri()]), "")

        search("2+3")
        self.until(lambda: labels() == combined, "the combined menu before changing the query")
        search("menu-19")
        self.until(lambda: labels() == [apps[19]], "a single app matching the new query")
        search("")
        self.assertEqual(labels(), [])
        search("2+3")
        self.until(lambda: labels() == combined, "the rebuilt menu after clearing the prompt")
        activate("2 + 3 = 5")
        expect_action("wl-copy", "5")

    def test_settings_has_one_harness_choice(self):
        self.settings_file(default={"harness": "codex", "model": {"harness": "codex", "id": "codex-two"}})
        self.mark("codex-signed-in")
        self.launch()
        self.ipc("settings")
        self.see("Codex is installed, signed in and responding.")
        choices = json.loads(self.ipc("choices"))
        self.assertEqual([choice for choice in choices if choice != "Reset"],
                         ["System default", "Codex", "Claude"])
        self.assertEqual(json.loads(self.ipc("chosen")), ["System default"])
        self.see("Using Codex · codex-two · Permission: Ask")
        for hidden in ("Model", "Permission", "Thinking"):
            self.assertNotIn(hidden, self.texts())
        self.shoot("settings-system-default")

        self.click("Claude")
        self.see("Claude Code is installed but not signed in.")
        for label in ("Model", "Permission", "Thinking"):
            self.see(label)
        self.shoot("settings-claude-signed-out")
        self.click("Sign in…")
        self.see("Claude Code is installed, signed in and responding.")
        self.until(lambda: self.ipc("pick", "claude-two") == "ok", "Claude's models")
        self.until(lambda: self.saved()["overrides"]["ask"].get("model")
                   == {"harness": "claude", "id": "claude-two"}, "the saved model")
        self.click("high")
        self.until(lambda: "high" in json.loads(self.ipc("chosen")), "the thinking choice")
        self.shoot("settings-claude-ready")

        self.click("System default")
        self.until(lambda: self.saved()["overrides"]["ask"] == {}, "Ask to follow the system default")
        self.see("Using Codex · codex-two · Permission: Ask")
        self.assertNotIn("Model", self.texts())
        self.click("Change system default…")
        self.until(lambda: json.loads(self.ipc("choices")) == ["No harness", "Codex", "Claude", "Ask", "YOLO"], "the system default")
        self.shoot("settings-change-system-default")
        self.ipc("settings")
        self.send("hello")
        self.see("heard hello")
        self.assertIn("model codex-two", self.calls())

    def test_skipping_first_login_leaves_the_sign_in_terminal(self):
        self.mark("hold-terminal")
        self.launch("first-login.qml")
        self.until(lambda: self.ipc("pick", "codex") == "ok", "the harness choice")
        self.click("Next")
        self.click("Sign in…")
        self.until(lambda: self.terminals() == 1, "the terminal")
        self.click("Skip")
        self.until(lambda: self.texts() == [], "the window to close")
        self.mark("hold-terminal", False)
        self.process.wait(WAIT)
        self.assertIn("codex login", self.calls())

    def test_first_login_walks_through_sign_in(self):
        self.mark("hold-terminal")
        self.launch("first-login.qml")
        self.see("Choose your default AI harness")
        self.until(lambda: self.ipc("pick", "claude") == "ok", "the harness choice")
        self.click("Next")
        self.see("Claude Code is installed but not signed in.")
        self.shoot("first-login-sign-in")
        self.click("Sign in…")
        self.see("Finish signing in, in the terminal")
        self.mark("hold-terminal", False)
        self.see("Model and permissions")
        self.until(lambda: self.ipc("pick", "claude-two") == "ok", "Claude's models")
        self.shoot("first-login-details")
        self.click("Save defaults")
        self.process.wait(WAIT)
        self.assertEqual(self.saved()["default"]["harness"], "claude")
        self.assertEqual(self.saved()["default"]["model"]["id"], "claude-two")
        self.assertIn("claude auth login", self.calls())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--screenshots", type=Path)
    options, rest = parser.parse_known_args()
    if options.screenshots:
        SCREENSHOTS = options.screenshots.resolve()
        SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ask-e2e-build-") as build:
        BUILD = prepare(Path(build))
        unittest.main(argv=[sys.argv[0], *rest])
