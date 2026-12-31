// qml/pages/DownloadsPage.qml

import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Pane {
    id: root
    objectName: "downloadsPage"
    padding: 0
    implicitWidth: 640
    implicitHeight: 480
    // Keep the link, actions and at least one queue row reachable in a short window.
    font.pointSize: Math.min(appSettings.font_size, Math.max(16, Math.floor(Math.min(height / 20, width / 36))))
    readonly property bool materialStyle: Theme.materialStyle
    signal websitesRequested()
    property string resultJob
    property string resultName
    property bool skipped
    property int restored: backend.restoredCount || 0
    // The header and every ListView delegate share the same column measurements.
    FontMetrics { id: cellMetrics; font: root.font }
    readonly property int checkWidth: 42
    readonly property int actionWidth: Math.ceil(Math.max(
        actionHeader.implicitWidth - checkWidth,
        Math.max(...[qsTr("Download"), qsTr("Resume"), qsTr("Stop"), qsTr("Retry"), qsTr("Completed")]
                 .map(label => cellMetrics.advanceWidth(label))) + 48))
    readonly property int qualityWidth: Math.max(110, Math.ceil(cellMetrics.advanceWidth("2160p")) + 62)
    readonly property int durationWidth: Math.ceil(Math.max(durationHeader.implicitWidth,
        cellMetrics.advanceWidth("120 min") + 16))
    Label {
        id: statusMeasure
        visible: false
        font.pointSize: root.toolbarSize
        text: [qsTr("Downloading"), qsTr("Remuxing"), qsTr("Finishing"), qsTr("Stopped"),
               qsTr("Loading…"), qsTr("Listed")].join("\n")
    }
    readonly property int statusWidth: Math.ceil(Math.max(statusHeader.implicitWidth, statusMeasure.implicitWidth + 16))
    readonly property int removeWidth: Math.ceil(Math.max(56, removeHeader.implicitWidth))
    readonly property int tableWidth: Math.max(0, downloadList.width - 16)
    readonly property bool twoLines: tableWidth < checkWidth + actionWidth + durationWidth + qualityWidth
                                     + statusWidth + removeWidth + Math.max(230, cellMetrics.height * 12)
    readonly property real toolbarSize: Math.min(root.font.pointSize, Math.max(12, Math.floor(root.width / 54)))
    readonly property bool hasRows: downloadList.count > 0

    DownloadLookup {
        id: lookup
        field: videoUrlField
        titlePattern: customOptions
        editor: selection
        onAdded: {
            // Disabling Cancel when the request finishes returns focus to the containing Pane.
            if (root.visible && contentStack.currentIndex === 0
                    && (cancelLoading.activeFocus || root.Window.window?.activeFocusItem === root))
                root.focusQueue()
        }
    }

    function submit() {
        if (lookup.submit()) {
            contentStack.currentIndex = 0
            if (backend.busy) cancelLoading.forceActiveFocus()
        }
    }
    Connections {
        target: backend
        ignoreUnknownSignals: true
        function onQueueResult(job, filename, skipped) {
            root.resultJob = job
            root.resultName = filename
            root.skipped = skipped
        }
    }

    ScrollableMessageDialog {
        id: titleOptionsDialog
        objectName: "titleOptionsDialog"
        title: qsTr("Title formatting options")
        message: AppStrings.titleFormattingHelp
        modal: true
    }

    readonly property alias cleanupOnStop: cleanupStopCheck.checked
    signal shortcutsRequested()
    property string urlShortcut: ""
    property string downloadShortcut: ""
    property alias selectAllButton: selectAll
    property alias clearSelectionButton: clearSelection
    property alias downloadButton: downloadSelected
    property alias cancelButton: cancelLoading
    readonly property bool queueFocused: downloadList.activeFocus && (downloadList.Window.window?.activeFocusItem === downloadList
                                         || downloadList.Window.window?.activeFocusItem === downloadList.currentItem)
    readonly property bool rowHasError: downloadList.currentItem?.status === "failed"
                                         && Boolean(downloadList.currentItem.errorId)

    component UrlInput: AppTextField {
        Keys.onPressed: function(event) {
            if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
                    && (event.isAutoRepeat || (event.modifiers & ~Qt.KeypadModifier) !== Qt.NoModifier))
                event.accepted = true
        }
    }

    function focusInput(field) {
        const input = {video: videoUrlField, model: videoUrlField, playlist: videoUrlField, title: customOptions}[field]
        contentStack.currentIndex = input === customOptions ? 1 : 0
        input.forceActiveFocus(Qt.ShortcutFocusReason)
        input.selectAll()
    }

    function focusQueue() {
        contentStack.currentIndex = 0
        if (downloadList.currentIndex < 0 && downloadList.count) downloadList.currentIndex = 0
        downloadList.forceActiveFocus(Qt.ShortcutFocusReason)
        if (downloadList.currentIndex >= 0) downloadList.positionViewAtIndex(downloadList.currentIndex, ListView.Contain)
    }

    function focusSelection() {
        contentStack.currentIndex = 1
        optionsScroll.contentItem.contentY = 0
        selection.focusEditor()
    }

    function cycleRegion(direction) {
        let region = 0
        for (let item = root.Window.window.activeFocusItem; item; item = item.parent) {
            if (item === downloadList) { region = 1; break }
            if (item === optionsScroll || item === advancedButton) { region = 2; break }
        }
        const next = (region + direction + 3) % 3
        if (next === 0) focusInput("video")
        else if (next === 1) focusQueue()
        else focusSelection()
    }

    function showError(jobId) {
        downloadErrorDialog.showFor(jobId)
    }
    function showCurrentError() {
        if (rowHasError) showError(downloadList.currentItem.jobId)
    }

    Connections {
        target: backend.downloads
        function onRowsAboutToBeRemoved(parentIndex, first, last) {
            if (first === 0 && last === downloadList.count - 1) root.restored = 0
            var item = downloadList.Window.window.activeFocusItem
            while (item && item !== downloadList) {
                if (item.objectName === "downloadRow" && item.index >= first && item.index <= last) {
                    downloadList.forceActiveFocus(Qt.TabFocusReason)
                    return
                }
                item = item.parent
            }
        }
    }

    DownloadErrorDialog { id: downloadErrorDialog }
    Connections {
        target: appSettings
        function onAnonymousModeChanged() {
            if (appSettings.anonymous_mode) {
                detailsDialog.close()
                detailsDialog.message = ""
            }
        }
    }

    background: Rectangle {
        color: "transparent"
        border.width: 1
        border.color: Theme.outline
        radius: 10
    }

    function getFilters() {
        return selection.filters
    }

    ScrollableMessageDialog { id: detailsDialog; title: qsTr("Video details"); modal: true }
    Shortcut {
        sequences: [StandardKey.Undo]
        enabled: root.visible && !!backend.canUndoRemoval && !videoUrlField.activeFocus && contentStack.currentIndex === 0
        onActivated: backend.undo_removal()
    }

    DownloadListFocus { view: downloadList }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 6
        RowLayout {
            Layout.fillWidth: true
            Label {
                text: "URL"
                font.bold: true
            }
            UrlInput {
                id: videoUrlField
                objectName: "videoUrlInput"
                Layout.fillWidth: true
                Layout.minimumWidth: 60
                focus: true
                echoMode: appSettings.anonymous_mode && !activeFocus ? TextInput.Password : TextInput.Normal
                readonly property string prompt: qsTr("Paste a video, channel or playlist link")
                FontMetrics { id: promptMetrics; font: videoUrlField.font }
                placeholderText: width - leftPadding - rightPadding >= promptMetrics.advanceWidth(prompt)
                                 ? prompt : qsTr("Paste link")
                Accessible.name: prompt
                Accessible.description: lookup.error
                ToolTip.visible: hovered && root.urlShortcut !== ""
                ToolTip.text: root.urlShortcut
                selectByMouse: true
                onAccepted: root.submit()
            }
            AppButton {
                id: fetch
                objectName: "getVideoButton"
                highlighted: true
                text: lookup.feedback ? qsTr("Retry") : lookup.kind === "model" ? qsTr("Load channel")
                    : lookup.kind === "playlist" ? qsTr("Load playlist") : qsTr("Get Video")
                enabled: lookup.ready
                onClicked: root.submit()
            }
        }
        Label {
            Layout.fillWidth: true
            visible: !!text
            text: backend.busy ? backend.preparationStatus || qsTr("Looking up link…")
                : !selection.valid ? selection.pendingMessage
                : lookup.error || (selection.count || selection.scoped ? qsTr("For new links only · %1").arg(
                    selection.names.filter((name, i) => selection.draft[selection.fields[i]] !== undefined)
                    .concat(selection.scoped ? [selection.scopeSummary] : []).join(", ")) : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pointSize: root.toolbarSize
            Accessible.role: Accessible.AlertMessage
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 4
            AppButton {
                objectName: "downloadListButton"
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                font.pointSize: root.toolbarSize
                text: qsTr("Downloads")
                highlighted: contentStack.currentIndex === 0
                onClicked: contentStack.currentIndex = 0
            }
            AppButton {
                id: advancedButton
                objectName: "downloadAdvancedButton"
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                font.pointSize: root.toolbarSize
                text: selection.valid ? qsTr("Video selection") : qsTr("Check filters")
                highlighted: contentStack.currentIndex === 1
                onClicked: root.focusSelection()
            }
            AppButton {
                id: cancelLoading
                objectName: "cancelLoadingButton"
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                font.pointSize: root.toolbarSize
                text: qsTr("Cancel Loading")
                enabled: backend.busy
                onClicked: backend.cancel_fetching()
            }
        }
        RowLayout {
            id: notice
            visible: !!backend.canUndoRemoval || !!root.resultJob || (root.restored > 0 && contentStack.currentIndex === 0)
            Layout.fillWidth: true
            Label {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                font.pointSize: Math.min(18, root.font.pointSize)
                wrapMode: root.resultJob && !backend.canUndoRemoval ? Text.NoWrap : Text.Wrap
                elide: root.resultJob && !backend.canUndoRemoval ? Text.ElideMiddle : Text.ElideNone
                text: backend.canUndoRemoval ? qsTr("Removed from queue. Files kept.")
                    : root.resultJob ? (root.skipped ? qsTr("Skipped existing file") : qsTr("Download finished"))
                        + (appSettings.anonymous_mode ? "" : " · " + root.resultName)
                    : root.restored === 1 ? qsTr("Restored 1 saved item. No transfer started.")
                    : qsTr("Restored %1 saved items. No transfers started.").arg(root.restored)
            }
            AppButton {
                visible: !!backend.canUndoRemoval || !!root.resultJob
                text: backend.canUndoRemoval ? qsTr("Undo") : qsTr("Show in folder")
                onClicked: backend.canUndoRemoval ? backend.undo_removal() : backend.show_in_folder(root.resultJob)
            }
            AppButton {
                visible: !backend.canUndoRemoval
                text: "×"
                font.pointSize: root.toolbarSize
                Accessible.name: qsTr("Dismiss")
                onClicked: { root.restored = 0; root.resultJob = "" }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: contentStack.currentIndex === 0
            spacing: 6
            AppButton {
                id: selectAll
                objectName: "downloadSelectAllButton"
                text: qsTr("Select All")
                font.pointSize: root.toolbarSize
                leftPadding: 14
                rightPadding: 14
                enabled: backend.downloads.removableCount > downloadSelected.checkedCount
                onClicked: backend.select_all_videos(true)
            }
            AppButton {
                id: clearSelection
                objectName: "downloadClearSelectionButton"
                text: qsTr("Clear Selection")
                font.pointSize: root.toolbarSize
                leftPadding: 14
                rightPadding: 14
                enabled: downloadSelected.checkedCount > 0
                onClicked: backend.select_all_videos(false)
            }
            AppButton {
                objectName: "clearDownloadListButton"
                text: qsTr("Clear list")
                font.pointSize: root.toolbarSize
                leftPadding: 14
                rightPadding: 14
                enabled: !!backend.downloads?.removableCount
                Accessible.description: qsTr("Running transfers, saved files and history are kept.")
                ToolTip.visible: hovered
                ToolTip.delay: 600
                ToolTip.text: Accessible.description
                onClicked: backend.remove_prepared("")
            }
            Item { Layout.fillWidth: true }
            AppButton {
                id: downloadSelected
                objectName: "downloadSelectedButton"
                readonly property int checkedCount: backend.downloads?.selectedCount || 0
                font.pointSize: root.toolbarSize
                leftPadding: 14
                rightPadding: 14
                text: checkedCount ? qsTr("Download selected (%1)").arg(checkedCount) : qsTr("Download Selected")
                enabled: checkedCount > 0
                highlighted: enabled
                ToolTip.visible: hovered && root.downloadShortcut !== ""
                ToolTip.text: root.downloadShortcut
                onClicked: backend.download_selected_videos(cleanupStopCheck.checked)
            }
        }
        RowLayout {
            id: tableHeader
            objectName: "downloadTableHeader"
            visible: contentStack.currentIndex === 0
            Layout.fillWidth: true
            Layout.rightMargin: 16
            spacing: 0

            component Heading: Label {
                font.bold: true
                font.pointSize: root.toolbarSize
                leftPadding: 6
                rightPadding: 6
                elide: Text.ElideRight
                Accessible.role: Accessible.ColumnHeader
            }
            Heading {
                id: actionHeader
                text: qsTr("Select / Download")
                opacity: root.twoLines ? 0 : 1
                Layout.preferredWidth: root.checkWidth + (root.twoLines ? 0 : root.actionWidth)
            }
            Heading {
                id: titleHeader
                objectName: "downloadTitleHeader"
                text: qsTr("Title")
                Layout.preferredWidth: 3
                Layout.fillWidth: true
            }
            Heading {
                id: authorHeader
                objectName: "downloadAuthorHeader"
                text: qsTr("Author")
                Layout.preferredWidth: 2
                Layout.fillWidth: true
            }
            Heading {
                id: durationHeader
                objectName: "downloadDurationHeader"
                text: qsTr("Duration")
                Layout.preferredWidth: root.durationWidth
                horizontalAlignment: Text.AlignHCenter
            }
            Heading {
                id: qualityHeader
                visible: !root.twoLines
                text: qsTr("Quality")
                Layout.preferredWidth: root.qualityWidth
                horizontalAlignment: Text.AlignHCenter
            }
            Heading {
                id: statusHeader
                visible: !root.twoLines
                text: qsTr("Progress")
                Layout.preferredWidth: root.statusWidth
                horizontalAlignment: Text.AlignHCenter
            }
            Heading {
                id: removeHeader
                visible: !root.twoLines
                text: qsTr("Remove")
                Layout.preferredWidth: root.removeWidth
                horizontalAlignment: Text.AlignHCenter
            }
        }
        Rectangle {
            visible: tableHeader.visible
            Layout.fillWidth: true
            implicitHeight: 1
            color: Theme.outline
        }
        StackLayout {
            id: contentStack
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: 0
            ListView {
                id: downloadList
                function focusNeighbor(index, reverse) {
                    while (index >= 0 && index < count) {
                        currentIndex = index
                        positionViewAtIndex(index, ListView.Contain)
                        forceLayout()
                        const row = itemAtIndex(index)
                        if (!row) return false
                        if (row.focusEdge(reverse)) return true
                        index += reverse ? -1 : 1
                    }
                    return false
                }
                objectName: "downloadList"

                Layout.fillWidth: true
                Layout.fillHeight: true

                clip: true
                spacing: 1
                ScrollBar.vertical: ScrollBar {}
                boundsBehavior: Flickable.StopAtBounds

                model: backend.downloads
                activeFocusOnTab: true
                keyNavigationEnabled: false
                Accessible.role: Accessible.List
                Accessible.name: qsTr("Download queue")
                Accessible.description: currentItem ? currentItem.accessibleRow : ""
                Keys.onTabPressed: event => event.accepted = root.queueFocused && focusNeighbor(currentIndex, false)
                Keys.onPressed: function(event) {
                    if (!root.queueFocused || event.modifiers !== Qt.NoModifier) return
                    if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                        if (count) {
                            currentIndex = Math.max(0, Math.min(count - 1, currentIndex + (event.key === Qt.Key_Down ? 1 : -1)))
                            positionViewAtIndex(currentIndex, ListView.Contain)
                        }
                    } else if (event.key === Qt.Key_Space) {
                        if (!event.isAutoRepeat && currentItem && currentItem.editable)
                            backend.set_video_selected(currentItem.jobId, !currentItem.selected)
                    } else return
                    event.accepted = true
                }

                SmoothWheelHandler {
                    id: downloadWheelHandler
                    flickable: downloadList
                }

                delegate: Rectangle {
                    id: downloadRow
                    objectName: "downloadRow"

                    required property int index
                    required property string errorId
                    required property string jobId
                    required property string title
                    required property string author
                    required property string duration
                    required property var availableQualities
                    required property string selectedQuality
                    required property real progress
                    required property string preparation
                    required property bool selected
                    required property string status

                    DownloadRowState { id: rowState; job: downloadRow }
                    readonly property bool editable: rowState.editable
                    function focusEdge(reverse) {
                        const target = rowState.editable ? (reverse ? removeAction : rowCheck)
                                     : primaryAction.enabled ? primaryAction : details.visible ? details : null
                        if (!target) return false
                        target.forceActiveFocus(reverse ? Qt.BacktabFocusReason : Qt.TabFocusReason)
                        return true
                    }
                    width: root.tableWidth
                    readonly property real actionHeight: Math.max(primaryAction.implicitHeight, qualityCombo.implicitHeight,
                        removeAction.implicitHeight, statusLabel.implicitHeight, rowCheck.implicitHeight)
                    readonly property real actionY: root.twoLines ? rowCheck.implicitHeight + 2 : 2
                    readonly property real metadataHeight: root.twoLines ? rowCheck.implicitHeight : actionHeight
                    implicitHeight: actionY + actionHeight + rowProgress.height + 5
                    readonly property string accessibleRow: [titleLabel.text, authorLabel.text, duration, rowState.stateText].join(" · ")
                    Accessible.role: Accessible.ListItem
                    Accessible.name: accessibleRow
                    Accessible.checkable: rowState.editable
                    Accessible.checked: selected
                    Accessible.onToggleAction: if (rowState.editable) backend.set_video_selected(jobId, !selected)
                    readonly property bool cursorHere: root.queueFocused && ListView.isCurrentItem
                    color: selected || cursorHere ? Qt.tint(Theme.surface, Qt.alpha(Theme.accent, 0.12)) : "transparent"
                    border.width: cursorHere ? 2 : 0
                    border.color: Theme.accent

                    AppCheckBox {
                        id: rowCheck
                        objectName: "downloadSelectCheck"
                        x: 5
                        y: 2 + (downloadRow.metadataHeight - height) / 2
                        width: root.checkWidth - x
                        enabled: rowState.editable
                        Accessible.name: titleLabel.text
                        checked: downloadRow.selected
                        onToggled: backend.set_video_selected(downloadRow.jobId, checked)
                        Keys.onBacktabPressed: event => event.accepted = downloadList.focusNeighbor(downloadRow.index - 1, true)
                    }
                    AppButton {
                        id: primaryAction
                        objectName: "downloadStartButton"
                        x: root.checkWidth
                        width: root.actionWidth - 6
                        leftPadding: 12
                        rightPadding: 12
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                        text: rowState.actionText
                        Accessible.name: qsTr("Download %1: %2").arg(downloadRow.index + 1).arg(text)
                        enabled: rowState.canAct
                        onClicked: rowState.trigger(cleanupStopCheck.checked)
                        Keys.onTabPressed: event => event.accepted = !rowState.editable && !details.visible
                            && downloadList.focusNeighbor(downloadRow.index + 1, false)
                        Keys.onBacktabPressed: event => event.accepted = !rowCheck.enabled
                            && downloadList.focusNeighbor(downloadRow.index - 1, true)
                    }
                    Label {
                        id: titleLabel
                        objectName: "downloadTitleLabel"
                        x: titleHeader.x
                        width: titleHeader.width
                        y: 2 + (downloadRow.metadataHeight - height) / 2
                        leftPadding: 6
                        rightPadding: 6
                        text: appSettings.anonymous_mode ? qsTr("Hidden video %1").arg(downloadRow.index + 1) : downloadRow.title
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.ink
                    }
                    Label {
                        id: authorLabel
                        objectName: "downloadAuthorLabel"
                        x: authorHeader.x
                        width: authorHeader.width
                        y: 2 + (downloadRow.metadataHeight - height) / 2
                        leftPadding: 6
                        rightPadding: 6
                        text: appSettings.anonymous_mode ? qsTr("[redacted]") : (downloadRow.author || "—")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.ink
                    }
                    Button {
                        id: details
                        Keys.onTabPressed: event => event.accepted = !rowState.editable
                            && downloadList.focusNeighbor(downloadRow.index + 1, false)
                        objectName: "downloadDetailsButton"
                        flat: true
                        x: titleHeader.x
                        width: durationHeader.x - x
                        y: 2
                        height: downloadRow.metadataHeight
                        visible: !appSettings.anonymous_mode && (titleLabel.truncated || authorLabel.truncated)
                        Accessible.name: qsTr("Video details") + " · " + titleLabel.text
                        background: Rectangle {
                            color: details.hovered ? Qt.alpha(Theme.accent, 0.09) : "transparent"
                            border.width: details.visualFocus ? 2 : 0
                            border.color: Theme.accent
                        }
                        onClicked: {
                            detailsDialog.message = downloadRow.title + "\n" + downloadRow.author
                            detailsDialog.open()
                        }
                    }
                    Label {
                        objectName: "downloadDurationLabel"
                        x: durationHeader.x
                        width: durationHeader.width
                        y: 2 + (downloadRow.metadataHeight - height) / 2
                        text: downloadRow.duration
                        textFormat: Text.PlainText
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                    }
                    AppButton {
                        objectName: "loadQualityOptions"
                        visible: !!downloadRow.preparation
                        enabled: downloadRow.preparation === "listed" && rowState.editable
                        x: qualityCombo.x
                        width: qualityCombo.width
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                        text: enabled ? (root.twoLines ? qsTr("Quality") + "…" : qsTr("Load")) : "…"
                        leftPadding: 8
                        rightPadding: 8
                        Accessible.name: qsTr("Load quality options")
                        ToolTip.visible: hovered
                        ToolTip.text: Accessible.name
                        ToolTip.delay: 500
                        onClicked: backend.prepare_quality(downloadRow.jobId)
                    }
                    DownloadQuality {
                        id: qualityCombo
                        job: downloadRow
                        enabled: rowState.editable
                        x: root.twoLines ? primaryAction.x + primaryAction.width + 12 : qualityHeader.x
                        width: root.qualityWidth
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                    }
                    Label {
                        id: statusLabel
                        objectName: "downloadStatusLabel"
                        x: root.twoLines ? qualityCombo.x + qualityCombo.width + 6 : statusHeader.x
                        width: root.twoLines ? removeAction.x - x : statusHeader.width
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                        horizontalAlignment: Text.AlignHCenter
                        font.pointSize: root.toolbarSize
                        wrapMode: Text.Wrap
                        textFormat: Text.PlainText
                        text: rowState.stateText + (downloadRow.progress && downloadRow.status !== "pending" && downloadRow.status !== "finishing"
                            ? "\n" + qsTr("%1%").arg(rowProgress.percentText) : "")
                        visible: !errorDetails.visible
                    }
                    AppButton {
                        id: errorDetails
                        objectName: "downloadErrorButton"
                        x: statusLabel.x
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                        width: statusLabel.width
                        visible: downloadRow.status === "failed" && !!downloadRow.errorId
                        text: qsTr("Failed")
                        Accessible.name: qsTr("Error details")
                        onClicked: root.showError(downloadRow.jobId)
                    }
                    AppButton {
                        id: removeAction
                        objectName: "downloadRemoveButton"
                        width: root.twoLines ? 64 : root.removeWidth
                        x: downloadRow.width - width
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                        enabled: rowState.editable
                        icon.source: "qrc:/images/graphics/settings/trash.svg"
                        icon.color: enabled ? Theme.ink : Theme.disabledInk
                        display: AbstractButton.IconOnly
                        Accessible.name: qsTr("Remove video from list")
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: Accessible.name
                        onClicked: backend.remove_prepared(downloadRow.jobId)
                        Keys.onTabPressed: event => event.accepted = downloadList.focusNeighbor(downloadRow.index + 1, false)
                    }
                    TransferProgress {
                        id: rowProgress
                        objectName: "downloadProgressBar"
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 2
                        Accessible.name: qsTr("Download %1 progress").arg(downloadRow.index + 1)
                        Accessible.description: rowState.stateText
                        phase: downloadRow.status
                        value: downloadRow.progress
                        opacity: downloadRow.status === "pending" ? 0.35 : 1
                    }
                }
                ColumnLayout {
                    visible: !root.hasRows && !backend.busy && !lookup.error
                    anchors.centerIn: parent
                    width: parent.width - 24
                    spacing: 10
                    Label {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        font.bold: true
                        text: qsTr("No downloads")
                    }
                    Label {
                        Layout.fillWidth: true
                        objectName: "queueEmptyHint"
                        horizontalAlignment: Text.AlignHCenter
                        text: appSettings.anonymous_mode ? qsTr("Paste a link from a supported website.")
                            : qsTr("Paste a link from a supported website, for example https://www.pornhub.com/channels/pornhub")
                        textFormat: Text.PlainText
                        color: Theme.muted
                        font.pointSize: root.toolbarSize
                        wrapMode: Text.Wrap
                    }
                    AppButton {
                        Layout.alignment: Qt.AlignHCenter
                        text: qsTr("Supported websites")
                        font.pointSize: root.toolbarSize
                        onClicked: root.websitesRequested()
                    }
                }
            }
            FormScrollView {
                id: optionsScroll
                Layout.fillWidth: true
                Layout.fillHeight: true

                ColumnLayout {
                    width: optionsScroll.availableWidth
                    spacing: 15

                    VideoSelection {
                        id: selection
                        Layout.fillWidth: true
                    }
                    GroupBox {
                        title: qsTr("Download behavior")
                        Layout.fillWidth: true
                        RowLayout {
                            AppCheckBox {
                                id: cleanupStopCheck
                                objectName: "cleanupStopCheck"
                                text: qsTr("Delete partial files when stopping")
                            }
                            HelpButton { helpText: AppStrings.cleanupOnStopHelp }
                        }
                    }
                    // --- 3. FORMATTING & SHORTCUTS ---
                    GroupBox {
                        title: qsTr("Output")
                        Layout.fillWidth: true

                        GridLayout {
                            anchors.fill: parent
                            columns: 2
                            columnSpacing: 15

                            Label { text: qsTr("Custom Title formatting:") }
                            RowLayout {
                                Layout.fillWidth: true
                                TitleFormatField {
                                    id: customOptions
                                    objectName: "downloadTitlePattern"
                                    Layout.fillWidth: true
                                }
                                AppButton {
                                    objectName: "downloadTitleOptionsButton"
                                    text: qsTr("Options")
                                    onClicked: titleOptionsDialog.open()
                                }
                            }
                        }
                    }

                    AppButton {
                        objectName: "downloadKeyboardButton"
                        text: qsTr("Keyboard shortcuts")
                        onClicked: root.shortcutsRequested()
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                    }

                    // Spacer item to push everything up
                    Item {
                        Layout.fillHeight: true
                    }
                }
            }
        }
    }
}
