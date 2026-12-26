import QtQuick

// Each viewport owns its wheel samples, keyboard velocity and release timers.
WheelHandler {
  id: motion
  required property Flickable viewport
  required property real keyboardDeceleration
  property real minimumY: viewport.originY
  readonly property real maximumY: Math.max(minimumY, minimumY + viewport.contentHeight - viewport.height)
  readonly property bool coasting: keyboard.running || trackpad.running
  signal pixelScrollStarted()
  signal wheelNotched(real x, real y)

  target: null
  blocking: true
  acceptedButtons: Qt.NoButton
  acceptedDevices: PointerDevice.TouchPad | PointerDevice.Mouse

  property real keyboardVelocity: 0
  property double keyboardTime: 0
  property double sampleTime: 0
  property real releaseVelocity: 0

  function clampY(y) {
    return Math.max(minimumY, Math.min(maximumY, y))
  }

  function stopMotion() {
    keyboardVelocity = 0
    keyboard.stop()
    trackpad.stop()
  }

  function clearSamples() {
    releaseTimer.stop()
    sampleTime = 0
    releaseVelocity = 0
  }

  function push(impulse) {
    trackpad.stop()
    viewport.cancelFlick()
    var limit = viewport.maximumFlickVelocity
    keyboardVelocity = Math.max(-limit, Math.min(limit, keyboardVelocity + impulse))
    keyboardTime = Date.now()
    keyboard.start()
  }

  // Repeated key presses add force to the current velocity. Integrate that
  // velocity each frame so auto-repeat does not restart an eased animation.
  property Timer keyboard: Timer {
    interval: 16
    repeat: true
    onTriggered: {
      var now = Date.now()
      var elapsed = Math.max(1, Math.min(40, now - motion.keyboardTime)) / 1000
      motion.keyboardTime = now
      var velocity = motion.keyboardVelocity
      var nextY = motion.clampY(motion.viewport.contentY + velocity * elapsed)
      motion.viewport.contentY = nextY
      var loss = motion.keyboardDeceleration * elapsed
      if ((nextY <= motion.minimumY && velocity < 0)
          || (nextY >= motion.maximumY && velocity > 0) || Math.abs(velocity) <= loss) {
        motion.keyboardVelocity = 0
        stop()
      } else {
        motion.keyboardVelocity = velocity > 0 ? velocity - loss : velocity + loss
      }
    }
  }

  property NumberAnimation trackpad: NumberAnimation {
    target: motion.viewport
    property: "contentY"
    easing.type: Easing.OutQuint
  }

  function stopAtBoundary() {
    if (!trackpad.running) return
    var minY = viewport.originY
    var maxY = Math.max(minY, minY + viewport.contentHeight - viewport.height)
    if (trackpad.to <= minY && viewport.contentY <= minY + 0.75) {
      trackpad.stop()
      viewport.contentY = minY
    } else if (trackpad.to >= maxY && viewport.contentY >= maxY - 0.75) {
      trackpad.stop()
      viewport.contentY = maxY
    }
  }

  // On Wayland a synthetic flick can be discarded with the wheel sequence.
  // Animate its stopping distance directly, including the soft release tail.
  function releaseTrackpad() {
    var velocity = -releaseVelocity
    clearSamples()
    trackpad.stop()
    var speed = Math.min(viewport.maximumFlickVelocity, Math.abs(velocity))
    if (speed <= 40) return
    var distance = speed * speed / (2 * viewport.flickDeceleration)
    var destination = clampY(viewport.contentY + (velocity < 0 ? -distance : distance))
    if (Math.abs(destination - viewport.contentY) <= 1) return
    trackpad.from = viewport.contentY
    trackpad.to = destination
    trackpad.duration = Math.max(900, Math.min(2800,
      Math.round(speed * 1800 / viewport.flickDeceleration)))
    trackpad.start()
  }

  property Timer releaseTimer: Timer {
    interval: 55
    onTriggered: motion.releaseTrackpad()
  }

  onWheel: function(wheel) {
    wheel.accepted = true
    // Qt may identify a precision touchpad as a mouse. Pixel deltas
    // distinguish its samples from a click wheel's angle-only steps.
    if (wheel.pixelDelta.x === 0 && wheel.pixelDelta.y === 0) {
      wheelNotched(wheel.angleDelta.x / 120, wheel.angleDelta.y / 120)
      return
    }
    pixelScrollStarted()
    stopMotion()
    viewport.cancelFlick()
    var now = Date.now()
    var first = wheel.phase === Qt.ScrollBegin || sampleTime === 0
    if (first) releaseVelocity = 0
    if (wheel.phase === Qt.ScrollEnd) {
      releaseTrackpad()
      return
    }

    var elapsed = first ? 16 : Math.max(1, Math.min(80, now - sampleTime))
    var dy = wheel.pixelDelta.y
    releaseVelocity = releaseVelocity * 0.55 + dy * 1000 / elapsed * 0.45
    sampleTime = now
    viewport.contentY = clampY(viewport.contentY - dy)
    releaseTimer.restart()
  }
}
