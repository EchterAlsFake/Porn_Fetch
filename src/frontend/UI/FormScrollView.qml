import QtQuick
import QtQuick.Controls

SmoothScrollView {
    id: scroll
    clip: true
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
    // A form can reserve room for the focused field's inline validation.
    property real focusBottomMargin: 12

    function reveal(item) {
        if (!item || !visible) return
        const flick = contentItem
        let ancestor = item
        while (ancestor && ancestor !== flick.contentItem) ancestor = ancestor.parent
        if (!ancestor) return
        const y = item.mapToItem(flick.contentItem, 0, 0).y
        const target = Math.min(y - 12, Math.max(flick.contentY, y + item.height + focusBottomMargin - flick.height))
        flick.contentY = Math.max(0, Math.min(target, flick.contentHeight - flick.height))
    }

    function revealFocus() {
        if (visible && Window.window) reveal(Window.window.activeFocusItem)
    }

    onHeightChanged: Qt.callLater(revealFocus)
    onFocusBottomMarginChanged: Qt.callLater(revealFocus)
    // Validation text and newly loaded editors can move the target after focus changes.
    onContentHeightChanged: Qt.callLater(revealFocus)
    property Connections focusTracker: Connections {
        target: scroll.visible ? scroll.Window.window : null
        function onActiveFocusItemChanged() { Qt.callLater(scroll.revealFocus) }
    }
}
