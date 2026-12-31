import QtQuick

// Keep keyboard focus visible, even when a wrapped row is taller than the viewport.
Connections {
    required property ListView view
    target: view.visible ? view.Window.window : null

    function onActiveFocusItemChanged() {
        const item = view.Window.window.activeFocusItem
        let row = item
        while (row && row.parent !== view.contentItem) row = row.parent
        if (!row || typeof row.index !== "number") return
        view.currentIndex = row.index
        if (row.height <= view.height) {
            view.positionViewAtIndex(row.index, ListView.Contain)
            return
        }
        const y = item.mapToItem(view.contentItem, 0, 0).y
        const top = Math.min(y - 6, Math.max(view.contentY, y + item.height + 6 - view.height))
        view.contentY = Math.max(view.originY, Math.min(view.originY + view.contentHeight - view.height, top))
    }
}
