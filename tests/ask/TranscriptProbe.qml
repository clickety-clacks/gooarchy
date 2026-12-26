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
