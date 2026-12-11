import QtQuick
import QtQuick.Controls
import QtQuick.Templates as T

Item {
    id: history
    objectName: "navigationHistory"
    readonly property var overlay: Overlay.overlay
    readonly property bool gesturesEnabled: enabled && visible && overlay
        && !overlay.children.some(item => item instanceof T.Control && item.visible)
    required property var location
    signal restore(var destination)
    readonly property int maximumEntries: 100
    property var entries: []
    property int cursor: -1
    property bool restoring: false
    readonly property bool canGoBack: cursor > 0
    readonly property bool canGoForward: cursor >= 0 && cursor < entries.length - 1

    function previewSwipe(direction, progress, sceneY, transient) {
        if (!gesturesEnabled || !(direction < 0 ? canGoBack : canGoForward)) {
            endSwipe()
            return
        }
        dismiss.stop()
        if (!indicator.showing || indicator.back !== (direction < 0)) {
            indicator.showing = false
            indicator.progress = 0
        }
        indicator.back = direction < 0
        indicator.centerY = sceneY
        indicator.showing = true
        indicator.progress = Math.min(1, progress)
        if (transient) {
            dismiss.interval = 180
            dismiss.start()
        }
    }

    function endSwipe() {
        dismiss.stop()
        indicator.showing = false
    }

    function completeSwipe(direction) {
        if (step(direction)) {
            dismiss.interval = indicator.reducedMotion ? 180 : 420
            dismiss.restart()
        } else endSwipe()
    }

    onGesturesEnabledChanged: if (!gesturesEnabled) endSwipe()
    Timer {
        id: dismiss
        onTriggered: indicator.showing = false
    }

    Item {
        id: indicator
        objectName: "historySwipeIndicator"
        parent: history.overlay
        property bool showing: false
        property bool back: true
        property real progress: 0
        property real displayedProgress: progress
        Behavior on displayedProgress {
            enabled: indicator.showing && !indicator.reducedMotion
            NumberAnimation { duration: 150; easing.type: Easing.OutQuad }
        }
        property real centerY: 0
        readonly property bool ready: progress >= 1
        readonly property bool reducedMotion: appSettings.reduced_motion
        readonly property real inset: reducedMotion ? 32
            : 12 + Math.min(136, (parent ? parent.width : 0) * 0.22) * displayedProgress
        width: 64
        height: width
        x: (back ? inset : (parent ? parent.width : 0) - inset) - width / 2
        y: Math.max(0, Math.min((parent ? parent.height : 0) - height, centerY - height / 2))
        z: 120
        visible: opacity > 0 && history.gesturesEnabled
        opacity: showing ? 1 : 0
        Accessible.ignored: true
        Behavior on opacity {
            NumberAnimation { duration: indicator.reducedMotion ? 0 : (indicator.showing ? 90 : 220) }
        }
        Rectangle {
            anchors.centerIn: parent
            width: indicator.reducedMotion ? 56 : 44 + 20 * indicator.displayedProgress
            height: width
            radius: width / 2
            color: Qt.tint(Theme.surface, Qt.alpha(Theme.accent, 0.32))
            border.color: Qt.alpha(Theme.ink, 0.24)
        }
        Rectangle {
            anchors.centerIn: parent
            width: 38
            height: width
            radius: width / 2
            color: indicator.ready ? Theme.accent : Theme.ink
            Canvas {
                anchors.centerIn: parent
                width: 16
                height: 20
                rotation: indicator.back ? 0 : 180
                readonly property real accentBrightness: 0.299 * Theme.accent.r
                    + 0.587 * Theme.accent.g + 0.114 * Theme.accent.b
                readonly property color ink: indicator.ready
                    ? (accentBrightness > 0.5 ? "#14141a" : "#ffffff") : Theme.background
                onInkChanged: requestPaint()
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    ctx.strokeStyle = ink
                    ctx.lineWidth = 2.4
                    ctx.lineCap = "round"
                    ctx.lineJoin = "round"
                    ctx.beginPath()
                    ctx.moveTo(11.5, 3.5)
                    ctx.lineTo(5, 10)
                    ctx.lineTo(11.5, 16.5)
                    ctx.stroke()
                }
            }
        }
    }

    function reset() {
        entries = [location]
        cursor = 0
    }

    function same(a, b) {
        return a.page === b.page && a.section === b.section && a.creator === b.creator && a.provider === b.provider
    }

    Component.onCompleted: reset()
    onLocationChanged: {
        if (cursor < 0 || restoring || same(entries[cursor], location)) return
        // A detail page's own Back button returns to the preceding overview.
        const current = entries[cursor]
        if (canGoBack && current.page === location.page && ((current.creator && !location.creator) || (current.provider && !location.provider))
                && same(entries[cursor - 1], location)) {
            --cursor
            return
        }
        entries = entries.slice(Math.max(0, cursor + 2 - maximumEntries), cursor + 1).concat([location])
        cursor = entries.length - 1
    }

    function keepPages(allowed) {
        const kept = []
        let position = -1
        for (let i = 0; i < entries.length; ++i) {
            const entry = entries[i]
            if (!allowed(entry.page)) continue
            if (!kept.length || !same(kept[kept.length - 1], entry)) kept.push(entry)
            if (i <= cursor) position = kept.length - 1
        }
        entries = kept
        cursor = position
    }

    function step(offset) {
        if (offset < 0 ? !canGoBack : !canGoForward) return false
        restoring = true
        try {
            cursor += offset
            restore(entries[cursor])
        } finally {
            restoring = false
        }
        return true
    }
}
