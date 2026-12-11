// qml/pages/DownloadsPage.qml

import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Pane {
    id: root
    objectName: "downloadsPage"
    padding: 0
    readonly property bool materialStyle: (typeof appSettings !== "undefined" && appSettings)
                                          && appSettings.core_style === "Material"
    FontMetrics { id: tableFont; font: root.font }
    readonly property real downloadButtonMaximumWidth: Math.max(140, tableFont.advanceWidth(qsTr("Download")) + 48)
    readonly property real actionColumnWidth: downloadButtonMaximumWidth + 56
    readonly property real stopColumnWidth: Math.max(120, tableFont.advanceWidth(qsTr("Stop / Resume")) + 16)
    readonly property real removeColumnWidth: Math.max(80, tableFont.advanceWidth(qsTr("Remove")) + 16)
    readonly property real minimumTableWidth: actionColumnWidth + 100 + 80 + 130 + 100
                                                   + stopColumnWidth + 180 + removeColumnWidth + 72

    ScrollableMessageDialog {
        id: titleOptionsDialog
        objectName: "titleOptionsDialog"
        title: qsTr("Title formatting options")
        message: AppStrings.titleFormattingHelp
        modal: true
    }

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
        const input = {video: videoUrlField, model: modelUrlField, playlist: playlistUrlField, title: customOptions}[field]
        if (input === customOptions) contentStack.currentIndex = 1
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
            if (item === downloadList || item === queuePane) { region = 1; break }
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
            var item = downloadList.Window.window.activeFocusItem
            while (item && item !== downloadList) {
                if (item.objectName === "downloadRow" && item.index >= first && item.index <= last) {
                    videoUrlField.forceActiveFocus()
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
        border.width: 2
        border.color: Theme.outline
        radius: 10
    }

    readonly property var inputErrors: backend.inputErrors || ({})

    function getFilters() {
        return selection.filters
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 10
        spacing: 5

        // ------------------------------------------
        // URL input area
        // ------------------------------------------

        GridLayout {
            Layout.fillWidth: true

            columns: 3
            columnSpacing: 4
            rowSpacing: 5

            Label {
                text: qsTr("Video URL:")
            }

            UrlInput {
                id: videoUrlField
                ToolTip.visible: hovered && root.urlShortcut !== ""
                ToolTip.text: root.urlShortcut
                Accessible.description: root.inputErrors.video || ""
                onTextEdited: backend.clear_input_error("video")
                objectName: "videoUrlInput"
                focus: true // This automatically focuses the element when the app starts cuz you probably gotta download a video xD
                Layout.fillWidth: true

                Accessible.name: placeholderText
                placeholderText: qsTr("Enter a video URL")
                selectByMouse: true

                onAccepted: {
                    if (!selection.valid || backend.busy || !text.trim()) return
                    if (backend.process_single_url(videoUrlField.text, customOptions.text, root.getFilters()))
                        videoUrlField.text = ""
                }
            }

            AppButton {
                objectName: "getVideoButton"
                text: qsTr("Get Video")

                enabled: selection.valid && videoUrlField.text.trim().length > 0
                         && !backend.busy

                onClicked: {
                    if (backend.process_single_url(videoUrlField.text, customOptions.text, getFilters()))
                        videoUrlField.text = ""
                }
            }

            Label {
                Layout.columnSpan: 3
                Layout.fillWidth: true
                visible: text !== ""
                text: root.inputErrors.video || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }

            Label {
                text: qsTr("Model URL:")
            }

            UrlInput {
                id: modelUrlField
                Accessible.description: root.inputErrors.model || ""
                onTextEdited: backend.clear_input_error("model")
                objectName: "modelUrlInput"

                Layout.fillWidth: true

                Accessible.name: placeholderText
                placeholderText: qsTr("Enter a model or channel URL")
                selectByMouse: true

                onAccepted: {
                    if (!selection.valid || backend.busy || !text.trim()) return
                    if (backend.process_model_url(text, customOptions.text, getFilters()))
                        modelUrlField.text = ""
                }
            }

            AppButton {
                objectName: "getModelVideosButton"
                text: qsTr("Get Videos")

                enabled: selection.valid && modelUrlField.text.trim().length > 0
                         && !backend.busy

                onClicked: {
                    if (backend.process_model_url(modelUrlField.text, customOptions.text, getFilters()))
                        modelUrlField.text = ""
                }
            }


            Label {
                Layout.columnSpan: 3
                Layout.fillWidth: true
                visible: text !== ""
                text: root.inputErrors.model || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }

            Label {
                text: qsTr("Playlist URL:")
            }

            UrlInput {
                id: playlistUrlField
                Accessible.description: root.inputErrors.playlist || ""
                onTextEdited: backend.clear_input_error("playlist")
                objectName: "playlistUrlInput"

                Layout.fillWidth: true

                Accessible.name: placeholderText
                placeholderText: qsTr("Enter a playlist URL")
                selectByMouse: true

                onAccepted: {
                    if (!selection.valid || backend.busy || !text.trim()) return
                    if (backend.process_playlist_url(text, customOptions.text, getFilters()))
                        playlistUrlField.text = ""
                }
            }

            AppButton {
                objectName: "getPlaylistVideosButton"
                text: qsTr("Get Videos")

                enabled: selection.valid && playlistUrlField.text.trim().length > 0
                         && !backend.busy

                onClicked: {
                    if (backend.process_playlist_url(playlistUrlField.text, customOptions.text, getFilters()))
                        playlistUrlField.text = ""
                }
            }

        }

        Label {
            Layout.fillWidth: true
            visible: text !== ""
            text: root.inputErrors.playlist || root.inputErrors.filters || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }

        Label {
            Layout.fillWidth: true
            visible: !bridge.isPremium
            text: qsTr("Free preview: model, channel and playlist URLs show their first 5 videos. Activate a premium license for bulk downloading.")
            wrapMode: Text.Wrap
        }

        // ------------------------------------------
        // Sub-page controls
        // ------------------------------------------

        RowLayout {
            Layout.fillWidth: true
            spacing: 2

            AppButton {
                Layout.fillWidth: true

                text: qsTr("Downloads")
                objectName: "downloadListButton"
                highlighted: contentStack.currentIndex === 0

                onClicked: {
                    contentStack.currentIndex = 0
                }
            }

            AppButton {
                Layout.fillWidth: true

                text: selection.valid ? qsTr("Video selection") + (selection.count ? " (" + selection.count + ")" : "")
                        + (selection.scoped ? " · " + selection.scopeSummary : "") : qsTr("Check video selection")
                id: advancedButton
                objectName: "downloadAdvancedButton"
                highlighted: contentStack.currentIndex === 1

                onClicked: {
                    contentStack.currentIndex = 1
                }
            }

            AppButton {
                Layout.fillWidth: true

                text: qsTr("Cancel Loading")
                id: cancelLoading
                objectName: "cancelLoadingButton"
                enabled: backend.busy

                onClicked: {
                    backend.cancel_fetching()
                }
            }
        }

        StackLayout {
            id: contentStack

            Layout.fillWidth: true
            Layout.fillHeight: true

            currentIndex: 0

            // --------------------------------------
            // Download list
            // --------------------------------------

            Item {
                id: queuePane
                ColumnLayout {
                    anchors.fill: parent
                    spacing: 0

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: 8
                        Layout.rightMargin: 8
                        Layout.topMargin: 4
                        Layout.bottomMargin: 4
                        spacing: 8

                        AppButton {
                            text: qsTr("Select All")
                            id: selectAll
                            objectName: "downloadSelectAllButton"
                            enabled: downloadList.count > 0
                            onClicked: backend.select_all_videos(true)
                        }

                        AppButton {
                            text: qsTr("Clear Selection")
                            id: clearSelection
                            objectName: "downloadClearSelectionButton"
                            enabled: downloadList.count > 0
                            onClicked: backend.select_all_videos(false)
                        }

                        AppButton {
                            objectName: "clearDownloadListButton"
                            text: qsTr("Clear list")
                            enabled: downloadList.count > 0 || backend.busy
                            Accessible.description: qsTr("Remove all video rows. Downloaded files and history are kept.")
                            ToolTip.visible: hovered
                            ToolTip.text: Accessible.description
                            onClicked: backend.clear_download_list()
                        }

                        Item {
                            Layout.fillWidth: true
                        }

                        AppButton {
                            id: downloadSelected
                            objectName: "downloadSelectedButton"
                            readonly property int checkedCount: backend.downloads.selectedCount || 0
                            text: checkedCount ? qsTr("Download selected (%1)").arg(checkedCount) : qsTr("Download Selected")
                            enabled: checkedCount > 0
                            ToolTip.visible: hovered && root.downloadShortcut !== ""
                            ToolTip.text: text + "  " + root.downloadShortcut
                            onClicked: backend.download_selected_videos(cleanupStopCheck.checked)
                        }
                    }

                    Flickable {
                        id: tableViewport
                        objectName: "downloadTableViewport"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        contentWidth: Math.max(width, root.minimumTableWidth)
                        contentHeight: height
                        flickableDirection: Flickable.HorizontalFlick
                        boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }

                        ColumnLayout {
                            width: tableViewport.contentWidth
                            height: tableViewport.height - (tableViewport.contentWidth > tableViewport.width ? 16 : 0)
                            spacing: 0
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: headerLayout.implicitHeight + 16
                                color: "transparent"

                                RowLayout {
                                    id: headerLayout
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    spacing: 8

                                    Label {
                                        Layout.minimumWidth: root.actionColumnWidth
                                        Layout.preferredWidth: root.actionColumnWidth
                                        Layout.maximumWidth: root.actionColumnWidth
                                        text: qsTr("Select / Download")
                                    }

                                    Label {
                                        Layout.fillWidth: true
                                        Layout.preferredWidth: 60
                                        Layout.minimumWidth: 100
                                        text: qsTr("Title")
                                    }

                                    Label {
                                        Layout.fillWidth: true
                                        Layout.preferredWidth: 40
                                        Layout.minimumWidth: 80
                                        text: qsTr("Author")
                                    }

                                    Label {
                                        Layout.preferredWidth: 130
                                        Layout.minimumWidth: 130
                                        Layout.maximumWidth: 130
                                        text: qsTr("Duration")
                                    }

                                    Label {
                                        Layout.preferredWidth: 100
                                        Layout.minimumWidth: 100
                                        Layout.maximumWidth: 100
                                        text: qsTr("Quality")
                                    }

                                    Label {
                                        Layout.preferredWidth: root.stopColumnWidth
                                        Layout.minimumWidth: root.stopColumnWidth
                                        Layout.maximumWidth: root.stopColumnWidth
                                        text: qsTr("Stop / Resume")
                                    }

                                    Label {
                                        Layout.preferredWidth: 180
                                        Layout.minimumWidth: 180
                                        Layout.maximumWidth: 180
                                        text: qsTr("Progress")
                                    }
                                    Label {
                                        Layout.preferredWidth: root.removeColumnWidth
                                        Layout.minimumWidth: root.removeColumnWidth
                                        Layout.maximumWidth: root.removeColumnWidth
                                        text: qsTr("Remove")
                                    }
                                }
                            }

                            ListView {
                                id: downloadList
                                objectName: "downloadList"

                                Layout.fillWidth: true
                                Layout.fillHeight: true

                                clip: true
                                spacing: 1

                                model: backend.downloads
                                activeFocusOnTab: true
                                keyNavigationEnabled: false
                                Accessible.role: Accessible.List
                                Accessible.name: qsTr("Download queue")
                                Accessible.description: currentItem ? currentItem.accessibleRow : ""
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

                                    readonly property string stateText: ({pending: qsTr("Ready"), queued: qsTr("Queued"), downloading: qsTr("Downloading"), stopping: qsTr("Stopping"), cancelled: qsTr("Stopped"), failed: qsTr("Failed"), completed: qsTr("Completed")})[status] || status
                                    readonly property bool downloadActive: status === "queued"
                                                                           || status === "downloading"
                                                                           || status === "stopping"
                                    readonly property bool canResume: status === "cancelled"
                                                                      || status === "failed"

                                    width: ListView.view.width
                                    implicitHeight: Math.max(48, rowLayout.implicitHeight + 16)
                                    readonly property string accessibleRow: titleLabel.text + " · " + stateText
                                    Accessible.role: Accessible.ListItem
                                    Accessible.name: accessibleRow
                                    Accessible.checkable: true
                                    Accessible.checked: selected
                                    Accessible.onToggleAction: if (!downloadActive) backend.set_video_selected(jobId, !selected)
                                    readonly property bool cursorHere: root.queueFocused && ListView.isCurrentItem
                                    color: cursorHere ? Qt.tint(Theme.surface, Qt.alpha(Theme.accent, 0.14)) : "transparent"
                                    border.width: cursorHere ? 2 : 0
                                    border.color: Theme.accent
                                    RowLayout {
                                        id: rowLayout
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.verticalCenter: parent.verticalCenter
                                        anchors.leftMargin: 8
                                        anchors.rightMargin: 8
                                        spacing: 8

                                        RowLayout {
                                            Layout.minimumWidth: root.actionColumnWidth
                                            Layout.preferredWidth: root.actionColumnWidth
                                            Layout.maximumWidth: root.actionColumnWidth
                                            spacing: 4

                                            CheckBox {
                                                objectName: "downloadSelectCheck"
                                                Accessible.name: qsTr("Select video")
                                                checked: downloadRow.selected
                                                enabled: !downloadRow.downloadActive
                                                onToggled: backend.set_video_selected(
                                                               downloadRow.jobId, checked)
                                            }

                                            AppButton {
                                                objectName: "downloadStartButton"
                                                Layout.fillWidth: true
                                                Layout.maximumWidth: root.downloadButtonMaximumWidth
                                                text: downloadRow.status === "failed" ? qsTr("Retry") : downloadRow.status === "cancelled" ? qsTr("Resume") : qsTr("Download")
                                                Accessible.name: qsTr("Download %1: %2").arg(downloadRow.index + 1).arg(text)
                                                enabled: !downloadRow.downloadActive
                                                onClicked: backend.download_video(
                                                               downloadRow.jobId,
                                                               cleanupStopCheck.checked)
                                            }
                                        }

                                        Label {
                                            id: titleLabel
                                            objectName: "downloadTitleLabel"
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 60
                                            Layout.minimumWidth: 100
                                            text: (appSettings.anonymous_mode === true || appSettings.anonymous_mode === "true" || appSettings.anonymous_mode === 1) ? qsTr("[redacted]") : downloadRow.title
                                            textFormat: Text.PlainText
                                            clip: true
                                            maximumLineCount: 1
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideRight

                                            ToolTip.visible: titleHover.hovered
                                                                 && titleLabel.truncated
                                            ToolTip.delay: 500
                                            ToolTip.text: titleLabel.text

                                            HoverHandler {
                                                id: titleHover
                                            }
                                        }

                                        Label {
                                            id: authorLabel
                                            objectName: "downloadAuthorLabel"
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 40
                                            Layout.minimumWidth: 80
                                            text: (appSettings.anonymous_mode === true || appSettings.anonymous_mode === "true" || appSettings.anonymous_mode === 1) ? qsTr("[redacted]") : downloadRow.author
                                            textFormat: Text.PlainText
                                            clip: true
                                            maximumLineCount: 1
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideRight

                                            ToolTip.visible: authorHover.hovered
                                                                 && authorLabel.truncated
                                            ToolTip.delay: 500
                                            ToolTip.text: authorLabel.text

                                            HoverHandler {
                                                id: authorHover
                                            }
                                        }

                                        Label {
                                            Layout.preferredWidth: 130
                                            Layout.minimumWidth: 130
                                            Layout.maximumWidth: 130
                                            text: downloadRow.duration
                                        }

                                        AppComboBox {
                                            id: qualityCombo
                                            Accessible.name: qsTr("Video quality")
                                            objectName: "downloadQualityCombo"
                                            Layout.preferredWidth: 100
                                            Layout.minimumWidth: 100
                                            Layout.maximumWidth: 100

                                            // 1. Feed the list of qualities from Python to the dropdown
                                            model: availableQualities

                                            // 2. Set the currently displayed item
                                            function findQualityIndex() {
                                                var qs = availableQualities || [];
                                                for (var i = 0; i < qs.length; i++) {
                                                    if (String(qs[i]) === String(selectedQuality)) return i;
                                                }
                                                return -1;
                                            }
                                            currentIndex: findQualityIndex()

                                            // 3. Send the change back to Python when the user picks a new option
                                            onActivated: {
                                                if (!root.qualityRequiresLicense(currentValue)
                                                        || (bridge && bridge.isPremium))
                                                    backend.update_video_quality(jobId, currentValue)
                                            }

                                            contentItem: Text {
                                                text: qualityCombo.currentIndex >= 0
                                                      ? availableQualities[qualityCombo.currentIndex]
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

                                        AppButton {
                                            objectName: "downloadStopResumeButton"
                                            Layout.preferredWidth: root.stopColumnWidth
                                            Layout.minimumWidth: root.stopColumnWidth
                                            Layout.maximumWidth: root.stopColumnWidth

                                            text: downloadRow.downloadActive ? qsTr("Stop") : downloadRow.status === "failed" ? qsTr("Retry") : qsTr("Resume")
                                            Accessible.name: qsTr("Download %1: %2").arg(downloadRow.index + 1).arg(text)
                                            enabled: downloadRow.downloadActive
                                                     || downloadRow.canResume
                                            ToolTip.visible: hovered
                                            ToolTip.text: downloadRow.downloadActive
                                                          ? qsTr("Stop download")
                                                          : qsTr("Resume download")

                                            onClicked: {
                                                if (downloadRow.downloadActive) {
                                                    backend.stop_download(downloadRow.jobId)
                                                } else {
                                                    backend.resume_download(
                                                        downloadRow.jobId,
                                                        cleanupStopCheck.checked)
                                                }
                                            }
                                        }

                                        ColumnLayout {
                                            Layout.preferredWidth: 180
                                            Layout.minimumWidth: 180
                                            Layout.maximumWidth: 180
                                            spacing: 4
                                            Label {
                                                objectName: "downloadStatusLabel"
                                                Layout.fillWidth: true
                                                text: downloadRow.stateText + (downloadRow.status === "downloading" ? " · " + qsTr("%1%").arg(downloadRow.progress) : "")
                                                textFormat: Text.PlainText
                                                wrapMode: Text.Wrap
                                            }
                                            ProgressBar {
                                                id: rowProgress
                                                objectName: "downloadProgressBar"
                                                Layout.fillWidth: true
                                                Accessible.name: qsTr("Download %1 progress").arg(downloadRow.index + 1)
                                                Accessible.description: downloadRow.stateText
                                                from: 0
                                                to: 100
                                                value: downloadRow.progress
                                                indeterminate: downloadRow.status === "queued"
                                            }
                                            AppButton {
                                                visible: downloadRow.status === "failed" && downloadRow.errorId !== ""
                                                text: qsTr("Error details")
                                                onClicked: {
                                                    root.showError(downloadRow.jobId)
                                                }
                                            }
                                        }
                                        AppButton {
                                            objectName: "downloadRemoveButton"
                                            Layout.preferredWidth: root.removeColumnWidth
                                            Layout.minimumWidth: root.removeColumnWidth
                                            Layout.maximumWidth: root.removeColumnWidth
                                            icon.source: "qrc:/images/graphics/settings/trash.svg"
                                            display: AbstractButton.IconOnly
                                            Accessible.name: qsTr("Remove video from list")
                                            ToolTip.visible: hovered
                                            ToolTip.text: qsTr("Remove from list. An active download will stop first.")
                                            onClicked: {
                                                videoUrlField.forceActiveFocus()
                                                backend.remove_video(downloadRow.jobId)
                                            }
                                        }
                                    }
                                }

                                ScrollBar.vertical: ScrollBar {
                                    policy: ScrollBar.AsNeeded
                                    active: size < 1.0 || hovered || pressed
                                            || downloadWheelHandler.active
                                }

                                Label {
                                    anchors.centerIn: parent
                                    padding: 8
                                    background: Rectangle {
                                        color: "transparent"
                                        border.width: root.queueFocused ? 2 : 0
                                        border.color: Theme.accent
                                    }
                                    visible: downloadList.count === 0

                                    text: qsTr("No downloads")
                                }
                            }
                        }
                    }
                }
            }

            // --------------------------------------
            // Advanced configuration
            // --------------------------------------

            // --------------------------------------
            // Advanced configuration
            // --------------------------------------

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
                            CheckBox {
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

        // ------------------------------------------
        // Status and total area
        // ------------------------------------------

    }
}
