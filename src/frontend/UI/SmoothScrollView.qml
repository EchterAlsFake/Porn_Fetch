import QtQuick
import QtQuick.Controls

ScrollView {
    id: control
    contentWidth: availableWidth
    rightPadding: ScrollBar.vertical.visible ? ScrollBar.vertical.width + 6 : 0

    property alias wheelStep: wheelHandler.wheelStep

    // Callers opt in where the focused child would otherwise consume page keys.
    function handlePageKey(event) {
        if (event.modifiers & Qt.ShiftModifier) return
        const view = contentItem
        const start = view.originY
        const end = start + Math.max(0, view.contentHeight - view.height)
        if (event.key === Qt.Key_PageDown)
            view.contentY = Math.min(end, view.contentY + view.height * 0.8)
        else if (event.key === Qt.Key_PageUp)
            view.contentY = Math.max(start, view.contentY - view.height * 0.8)
        else if (event.key === Qt.Key_Home && (event.modifiers & Qt.ControlModifier))
            view.contentY = start
        else if (event.key === Qt.Key_End && (event.modifiers & Qt.ControlModifier))
            view.contentY = end
        else return
        event.accepted = true
    }

    SmoothWheelHandler {
        id: wheelHandler
        flickable: control.contentItem
    }

    ScrollBar.vertical: ScrollBar {
        parent: control
        anchors.top: control.top
        anchors.bottom: control.bottom
        anchors.right: control.right
        orientation: Qt.Vertical
        policy: ScrollBar.AsNeeded
        active: size < 1.0 || hovered || pressed || wheelHandler.active
    }
}
