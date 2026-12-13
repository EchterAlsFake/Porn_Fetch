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
    readonly property bool materialStyle: (typeof appSettings !== "undefined" && appSettings)
                                          && appSettings.core_style === "Material"
    signal websitesRequested()
    property bool submitting: false
    property string submittedText
    property string feedback
    property string resultJob
    property string resultName
    property bool skipped
    property int restored: backend.restoredCount || 0
    // The header and every ListView delegate share the same column measurements.
    FontMetrics { id: cellMetrics; font: root.font }
    readonly property int checkWidth: 42
    readonly property int actionWidth: Math.ceil(Math.max(
        actionHeader.implicitWidth - checkWidth,
        Math.max(...[qsTr("Download"), qsTr("Resume"), qsTr("Stop"), qsTr("Retry")]
                 .map(label => cellMetrics.advanceWidth(label))) + 48))
    readonly property int qualityWidth: Math.max(110, Math.ceil(cellMetrics.advanceWidth("2160p")) + 62)
    readonly property int durationWidth: Math.ceil(Math.max(cellMetrics.advanceWidth(qsTr("Duration")),
        cellMetrics.advanceWidth("120 min"))) + 20
    readonly property int statusWidth: Math.ceil(Math.max(cellMetrics.advanceWidth(qsTr("Downloading")),
        cellMetrics.advanceWidth(qsTr("Remuxing")), cellMetrics.advanceWidth(qsTr("Finishing")),
        cellMetrics.advanceWidth(qsTr("Stopped")), cellMetrics.advanceWidth(qsTr("Progress")))) + 20
    readonly property int removeWidth: Math.ceil(Math.max(56, cellMetrics.advanceWidth(qsTr("Remove")) + 16))
    readonly property int tableWidth: Math.max(0, downloadList.width - 16)
    readonly property bool twoLines: tableWidth < checkWidth + actionWidth + durationWidth + qualityWidth
                                     + statusWidth + removeWidth + Math.max(230, cellMetrics.height * 12)
    readonly property real toolbarSize: Math.min(root.font.pointSize, Math.max(12, Math.floor(root.width / 54)))
    readonly property bool hasRows: downloadList.count > 0
    readonly property string linkType: videoUrlField.text.trim() && backend.link_kind
                                       ? backend.link_kind(videoUrlField.text) : ""
    readonly property string linkError: inputErrors.video || inputErrors.model || inputErrors.playlist
                                         || inputErrors.filters || feedback

    function submit() {
        const url = videoUrlField.text.trim()
        if (!url || !selection.valid || backend.busy) return
        submittedText = videoUrlField.text
        feedback = ""
        submitting = linkType === "model" ? backend.process_model_url(url, customOptions.text, getFilters())
                   : linkType === "playlist" ? backend.process_playlist_url(url, customOptions.text, getFilters())
                   : backend.process_single_url(url, customOptions.text, getFilters())
        if (submitting) {
            contentStack.currentIndex = 0
            if (backend.busy) cancelLoading.forceActiveFocus()
        }
    }
    Connections {
        target: backend
        ignoreUnknownSignals: true
        function onLookupFinished(outcome) {
            if (!root.submitting) return
            root.submitting = false
            if (root.submittedText !== videoUrlField.text) return
            root.submittedText = ""
            if (outcome === "added") {
                videoUrlField.clear()
                root.focusQueue()
            } else {
                root.feedback = outcome === "stopped" ? qsTr("Lookup stopped.")
                               : outcome === "empty" ? qsTr("No results. Check the link and load filters.")
                               : qsTr("Media unavailable. Edit the link or retry.")
            }
        }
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
        if (input === customOptions) {
            const flick = optionsScroll.contentItem
            flick.contentY = Math.max(0, Math.min(input.mapToItem(flick.contentItem, 0, 0).y,
                                                  flick.contentHeight - flick.height))
        }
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
        downloadErrorDialog.message = backend.download_error_details(jobId)
        downloadErrorDialog.open()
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

    ScrollableMessageDialog { id: downloadErrorDialog; title: qsTr("Download failed"); modal: true }
    Connections {
        target: appSettings
        function onAnonymousModeChanged() {
            if (appSettings.anonymous_mode) {
                detailsDialog.close()
                detailsDialog.message = ""
                downloadErrorDialog.close()
                downloadErrorDialog.message = ""
            }
        }
    }

    function qualityRequiresLicense(quality) {
        var normalized = String(quality || "").trim().toLowerCase()
        if (["best", "half", "4k", "uhd", "2k", "qhd", "fullhd", "fhd"]
                .indexOf(normalized) !== -1)
            return true
        var resolution = parseInt(normalized)
        return !isNaN(resolution) && resolution > 720
    }

    background: Rectangle {
        color: "transparent"
        border.width: 1
        border.color: Theme.outline
        radius: 10
    }

    readonly property var inputErrors: backend.inputErrors || ({})

    function getFilters() {
        return selection.filters
    }

    ScrollableMessageDialog { id: detailsDialog; title: qsTr("Video details"); modal: true }
    Shortcut {
        sequences: [StandardKey.Undo]
        enabled: root.visible && !!backend.canUndoRemoval && !videoUrlField.activeFocus && contentStack.currentIndex === 0
        onActivated: backend.undo_removal()
    }

    // Scroll the actual focus target into view, even when the row is taller than the viewport.
    Connections {
        target: root.Window.window
        function onActiveFocusItemChanged() {
            const item = root.Window.window.activeFocusItem
            if (!item || !root.visible) return
            const list = downloadList
            let row = item
            while (row && row.parent !== list.contentItem) row = row.parent
            if (!row || row.objectName !== "downloadRow") return
            list.currentIndex = row.index
            if (row.height <= list.height) {
                list.positionViewAtIndex(row.index, ListView.Contain)
                return
            }
            const y = item.mapToItem(list.contentItem, 0, 0).y
            const top = Math.min(y - 6, Math.max(list.contentY, y + item.height + 6 - list.height))
            list.contentY = Math.max(list.originY, Math.min(list.originY + list.contentHeight - list.height, top))
        }
    }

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
                Accessible.description: root.linkError
                ToolTip.visible: hovered && root.urlShortcut !== ""
                ToolTip.text: root.urlShortcut
                selectByMouse: true
                onTextEdited: {
                    root.feedback = ""
                    for (const key of Object.keys(root.inputErrors)) backend.clear_input_error(key)
                }
                onAccepted: root.submit()
            }
            AppButton {
                id: fetch
                objectName: "getVideoButton"
                highlighted: true
                text: root.feedback ? qsTr("Retry") : root.linkType === "model" ? qsTr("Load channel")
                    : root.linkType === "playlist" ? qsTr("Load playlist") : qsTr("Get Video")
                enabled: selection.valid && videoUrlField.text.trim().length > 0 && !backend.busy
                onClicked: root.submit()
            }
        }
        Label {
            Layout.fillWidth: true
            visible: !!text
            text: backend.busy ? backend.preparationStatus || qsTr("Looking up link…")
                : root.linkError || (selection.count || selection.scoped ? qsTr("For new links only · %1").arg(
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
                enabled: root.hasRows
                onClicked: backend.select_all_videos(true)
            }
            AppButton {
                id: clearSelection
                objectName: "downloadClearSelectionButton"
                text: qsTr("Clear Selection")
                font.pointSize: root.toolbarSize
                leftPadding: 14
                rightPadding: 14
                enabled: root.hasRows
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
                    if (index < 0 || index >= count) return false
                    currentIndex = index
                    positionViewAtIndex(index, ListView.Contain)
                    forceLayout()
                    const row = itemAtIndex(index)
                    if (!row) return false
                    row.focusEdge(reverse)
                    return true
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
                        if (!event.isAutoRepeat && currentItem && !currentItem.downloadActive)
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
                    required property int progress
                    required property bool selected
                    required property string status

                    readonly property string stateText: ({pending: qsTr("Ready"), queued: qsTr("Queued"), waiting: qsTr("Waiting for connection"), downloading: qsTr("Downloading"),
                        remuxing: qsTr("Remuxing"), finishing: qsTr("Finishing"), stopping: qsTr("Stopping"), cancelled: qsTr("Stopped"), failed: qsTr("Failed"), completed: qsTr("Completed")})[status] || status
                    readonly property bool downloadActive: status === "queued" || status === "waiting"
                                                           || status === "downloading"
                                                           || status === "remuxing"
                                                           || status === "finishing"
                                                           || status === "stopping"
                    readonly property bool canResume: status === "cancelled"
                                                      || status === "failed"

                    function focusEdge(reverse) {
                        const target = reverse ? (removeAction.enabled ? removeAction : primaryAction)
                                     : rowCheck.enabled ? rowCheck : primaryAction
                        target.forceActiveFocus(reverse ? Qt.BacktabFocusReason : Qt.TabFocusReason)
                    }
                    width: root.tableWidth
                    readonly property real actionHeight: Math.max(primaryAction.implicitHeight, qualityCombo.implicitHeight,
                        removeAction.implicitHeight, statusLabel.implicitHeight, rowCheck.implicitHeight)
                    readonly property real actionY: root.twoLines ? rowCheck.implicitHeight + 2 : 2
                    readonly property real metadataHeight: root.twoLines ? rowCheck.implicitHeight : actionHeight
                    implicitHeight: actionY + actionHeight + rowProgress.height + 5
                    readonly property string accessibleRow: [titleLabel.text, authorLabel.text, duration, stateText].join(" · ")
                    Accessible.role: Accessible.ListItem
                    Accessible.name: accessibleRow
                    Accessible.checkable: true
                    Accessible.checked: selected
                    Accessible.onToggleAction: if (!downloadActive) backend.set_video_selected(jobId, !selected)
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
                        enabled: !downloadRow.downloadActive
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
                        text: downloadRow.downloadActive ? qsTr("Stop")
                            : downloadRow.status === "failed" ? qsTr("Retry")
                            : downloadRow.canResume ? qsTr("Resume") : qsTr("Download")
                        Accessible.name: qsTr("Download %1: %2").arg(downloadRow.index + 1).arg(text)
                        enabled: downloadRow.status !== "stopping" && downloadRow.status !== "finishing"
                        onClicked: {
                            if (downloadRow.downloadActive) backend.stop_download(downloadRow.jobId)
                            else backend.download_video(downloadRow.jobId, cleanupStopCheck.checked)
                        }
                        Keys.onTabPressed: event => event.accepted = downloadRow.downloadActive && !details.visible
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
                        text: appSettings.anonymous_mode ? qsTr("[redacted]") : downloadRow.author
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.ink
                    }
                    Button {
                        id: details
                        Keys.onTabPressed: event => event.accepted = downloadRow.downloadActive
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
                    AppComboBox {
                        id: qualityCombo
                        Accessible.name: qsTr("Video quality")
                        objectName: "downloadQualityCombo"
                        enabled: !downloadRow.downloadActive
                        x: root.twoLines ? primaryAction.x + primaryAction.width + 12 : qualityHeader.x
                        width: root.qualityWidth
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2

                        // 1. Feed the list of qualities from Python to the dropdown
                        model: downloadRow.availableQualities

                        // 2. Set the currently displayed item
                        function findQualityIndex() {
                            var qs = downloadRow.availableQualities || [];
                            for (var i = 0; i < qs.length; i++) {
                                if (String(qs[i]) === String(downloadRow.selectedQuality)) return i;
                            }
                            return -1;
                        }
                        currentIndex: findQualityIndex()

                        // 3. Send the change back to Python when the user picks a new option
                        onActivated: {
                            if (!root.qualityRequiresLicense(currentValue)
                                    || (bridge && bridge.isPremium))
                                backend.update_video_quality(downloadRow.jobId, currentValue)
                        }

                        contentItem: Text {
                            text: qualityCombo.currentIndex >= 0
                                  ? downloadRow.availableQualities[qualityCombo.currentIndex]
                                  : qsTr("License required")
                            color: root.materialStyle
                                   ? qualityCombo.Material.foreground
                                   : qualityCombo.palette.buttonText
                            font: qualityCombo.font
                            verticalAlignment: Text.AlignVCenter
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                        }

                        // 4. Custom look for the dropdown items (Freemium logic)
                        delegate: ItemDelegate {
                            id: qualityDelegate
                            width: parent.width

                            readonly property bool isPremiumRes: root.qualityRequiresLicense(modelData)

                            // Disable the row entirely if it's premium AND the user isn't premium
                            enabled: !isPremiumRes || (bridge && bridge.isPremium)

                            contentItem: RowLayout {
                                spacing: 5

                                Text {
                                    Layout.fillWidth: true
                                    text: modelData
                                    // Gray out the text if it's disabled
                                    color: root.materialStyle
                                           ? (qualityDelegate.enabled
                                              ? qualityDelegate.Material.foreground
                                              : qualityDelegate.Material.hintTextColor)
                                           : (qualityDelegate.enabled
                                              ? qualityDelegate.palette.text
                                              : qualityDelegate.palette.mid)
                                    verticalAlignment: Text.AlignVCenter
                                }

                                // Show a padlock icon for locked qualities
                                Image {
                                    source: "qrc:/images/graphics/lock.png"
                                    visible: isPremiumRes && !(bridge && bridge.isPremium)
                                    Layout.preferredWidth: 16
                                    Layout.preferredHeight: 16
                                    fillMode: Image.PreserveAspectFit
                                    Layout.alignment: Qt.AlignVCenter
                                }
                            }
                        }
                    }
                    Label {
                        id: statusLabel
                        objectName: "downloadStatusLabel"
                        x: root.twoLines ? qualityCombo.x + qualityCombo.width + 6 : statusHeader.x
                        width: root.twoLines ? removeAction.x - x : statusHeader.width
                        y: downloadRow.actionY + (downloadRow.actionHeight - height) / 2
                        horizontalAlignment: Text.AlignHCenter
                        font.pointSize: root.toolbarSize
                        text: downloadRow.stateText + (downloadRow.progress && downloadRow.status !== "pending" && downloadRow.status !== "finishing"
                            ? "\n" + qsTr("%1%").arg(downloadRow.progress) : "")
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
                        enabled: !downloadRow.downloadActive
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
                        Accessible.description: downloadRow.stateText
                        phase: downloadRow.status
                        value: downloadRow.progress
                        opacity: downloadRow.status === "pending" ? 0.35 : 1
                    }
                }
                ColumnLayout {
                    visible: !root.hasRows && !backend.busy && !root.linkError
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
            SmoothScrollView {
                id: optionsScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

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
