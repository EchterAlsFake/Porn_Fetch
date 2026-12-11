import QtQuick

WheelHandler {
    required property var flickable
    property real wheelStep: 240

    target: null
    blocking: true
    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad

    onWheel: function(event) {
        if (!flickable || flickable.contentHeight <= flickable.height) {
            event.accepted = false
            return
        }

        // X11 wheel drivers can supply unreliable pixel deltas.
        const usePixels = event.pixelDelta.y !== 0
            && (Qt.platform.pluginName !== "xcb" || event.angleDelta.y === 0)
        const delta = usePixels ? event.pixelDelta.y : event.angleDelta.y / 120 * wheelStep
        if (delta === 0) {
            event.accepted = false
            return
        }

        const top = flickable.originY
        const bottom = top + flickable.contentHeight - flickable.height
        flickable.contentY = Math.max(top, Math.min(bottom, flickable.contentY - 1.5 * delta))
        event.accepted = true
    }
}
