import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts

Pane {
    id: root
    objectName: "downloadsPage"
    signal openManager()
    readonly property alias cleanupOnStop: cleanupStop.checked
    padding: width >= 840 ? 24 : 12
    readonly property int checkedCount: backend.downloads.selectedCount
    property bool selectionMode: false
    property string expandedJob: ""
    readonly property color pageColor: appSettings.high_contrast ? Theme.background : appSettings.dark_mode ? "#101319" : Theme.lightShade("#f7f8fc")
    readonly property color cardColor: appSettings.high_contrast ? Theme.background : appSettings.dark_mode ? "#1b202a" : Theme.lightShade("#ffffff")
    readonly property color textColor: appSettings.high_contrast ? Theme.ink : appSettings.dark_mode ? "#f0f2f8" : "#202431"
    readonly property color mutedColor: appSettings.high_contrast ? Theme.ink : appSettings.dark_mode ? "#aeb6c5" : "#616b7d"
    background: Rectangle {
        color: root.pageColor
    }

    readonly property string currentOutputFolderName: appSettings.anonymous_mode
        ? "" : AppStrings.outputFolderName(appSettings.android_output_folder)

    Dialogs.FolderDialog {
        id: outputFolderDialog
        title: qsTr("Choose where to save videos")
        onAccepted: backend.set_android_output_folder(selectedFolder.toString())
    }

    Connections {
        target: backend.downloads
        function onRowsAboutToBeRemoved(parentIndex, first, last) {
            var item = downloadList.Window.window.activeFocusItem
            while (item && item !== downloadList) {
                if (item.objectName === "downloadCard" && item.index >= first && item.index <= last) {
                    downloadList.forceActiveFocus()
                    return
                }
                item = item.parent
            }
        }
    }

    DownloadErrorDialog { id: downloadErrorDialog }

    DownloadLookup {
        id: lookup
        field: urlField
        titlePattern: customOptions
        editor: selection
        kind: ["video", "model", "playlist"][sourceType.currentIndex] || "video"
    }

    // Keep the queue visible; entry and advanced options are a separate task.
    Drawer {
        id: addSheet
        objectName: "mobileAddSheet"
        edge: Qt.BottomEdge
        parent: Overlay.overlay
        width: Math.min(parent.width, 640)
        x: (parent.width - width) / 2
        height: Math.min(parent.height, 720)
        modal: true
        focus: true
        dragMargin: 0
        padding: 0
        onOpened: if (lookup.feedback) entryScroll.contentItem.contentY = 0
        background: Rectangle {
            color: root.cardColor
            radius: 24
        }
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            RowLayout {
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    text: qsTr("Add videos")
                    font.bold: true
                    font.pixelSize: 22 * appSettings.font_size / 12
                }
                ToolButton {
                    text: qsTr("Close")
                    implicitHeight: 48
                    onClicked: addSheet.close()
                }
            }
            FormScrollView {
                id: entryScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                ColumnLayout {
                    width: entryScroll.availableWidth
                    spacing: 8
                    AppComboBox {
                        id: sourceType
                        objectName: "downloadSourceType"
                        onCurrentIndexChanged: if (lookup.pending || lookup.error) lookup.edited()
                        implicitHeight: 48
                        Layout.fillWidth: true
                        model: [qsTr("Video URL"), qsTr("Model URL"), qsTr("Playlist URL")]
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: sourceType.currentIndex > 0 && !bridge.isPremium
                        text: qsTr("Free preview: first 5 videos. Activate a premium license to load the full model, channel or playlist.")
                        wrapMode: Text.Wrap
                        color: root.mutedColor
                    }
                    AppTextField {
                        id: urlField
                        objectName: "videoUrlInput"
                        Accessible.description: lookup.error
                        echoMode: appSettings.anonymous_mode && !activeFocus ? TextInput.Password : TextInput.Normal
                        implicitHeight: 56
                        Layout.fillWidth: true
                        Accessible.name: qsTr("Paste a video, model or playlist URL")
                        placeholderText: width >= 320 ? qsTr("Paste a video, model or playlist URL") : qsTranslate("DownloadsPage", "Paste link")
                        inputMethodHints: Qt.ImhUrlCharactersOnly | Qt.ImhNoPredictiveText
                        onAccepted: fetchButton.clicked()
                    }
                    AppButton {
                        id: fetchButton
                        objectName: "getVideoButton"
                        implicitHeight: 48
                        highlighted: true
                        background: Rectangle {
                            radius: 24
                            color: Material.accent
                            opacity: parent.enabled ? 1 : 0.38
                        }
                        Layout.fillWidth: true
                        text: lookup.feedback ? qsTranslate("DownloadsPage", "Retry")
                            : sourceType.currentIndex === 0 ? qsTr("Get Video") : qsTr("Get Videos")
                        enabled: lookup.ready
                        onClicked: {
                            if (!lookup.submit()) return
                            Qt.inputMethod.hide()
                            addSheet.close()
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        text: !selection.valid ? selection.pendingMessage : lookup.error
                        Accessible.role: Accessible.AlertMessage
                        visible: text !== ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    VideoSelection {
                        id: selection
                        Layout.fillWidth: true
                    }
                    AppButton {
                        Layout.fillWidth: true
                        text: qsTr("Download behavior")
                        checkable: true
                        id: behavior
                        flat: true
                    }
                    ColumnLayout {
                        visible: behavior.checked
                        Layout.fillWidth: true
                        RowLayout {
                            CheckBox {
                                id: cleanupStop
                                objectName: "cleanupStopCheck"
                                text: qsTr("Delete partial files when stopping")
                            }
                            HelpButton { helpText: AppStrings.cleanupOnStopHelp }
                        }

                    }
                    AppButton {
                        id: outputOptions
                        Layout.fillWidth: true
                        text: qsTr("Output")
                        checkable: true
                        flat: true
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: outputOptions.checked
                        RowLayout {
                            Layout.fillWidth: true
                            Label {
                                Layout.fillWidth: true
                                visible: !appSettings.anonymous_mode
                                textFormat: Text.PlainText
                                text: qsTr("Output folder: %1").arg(root.currentOutputFolderName)
                                color: root.mutedColor
                                elide: Text.ElideRight
                            }
                            AppButton {
                                text: qsTr("Choose folder")
                                flat: true
                                onClicked: outputFolderDialog.open()
                            }
                        }

                        AppButton {
                            Layout.fillWidth: true
                            visible: backend.android_shared_downloads_available === true
                            text: qsTr("Use shared Downloads/Porn Fetch")
                            onClicked: backend.use_android_shared_downloads()
                        }
                        TitleFormatField {
                            id: customOptions
                            objectName: "downloadTitlePattern"
                            Layout.fillWidth: true
                        }
                        HelpButton {
                            text: qsTr("Title formatting options")
                            helpText: AppStrings.titleFormattingHelp
                        }
                    }
                }
            }
        }
    }

    // Keep both actions together when the translated heading needs its own row.
    component QueueBar: GridLayout {
        required property Item heading
        required property Item firstAction
        required property Item secondAction
        readonly property real actionsWidth: firstAction.implicitWidth + secondAction.implicitWidth + columnSpacing
        Layout.fillWidth: true
        columns: width < actionsWidth ? 1 : width < actionsWidth + heading.implicitWidth + columnSpacing ? 2 : 3
    }

    ColumnLayout {
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(parent.width, 960)
        spacing: 8
        QueueBar {
            id: queueHeader
            heading: queueTitle
            firstAction: transferButton
            secondAction: addVideosButton
            Label {
                id: queueTitle
                Layout.columnSpan: queueHeader.columns === 2 ? 2 : 1
                Layout.fillWidth: true
                text: qsTranslate("Main", "Queue")
                font.pixelSize: 24 * appSettings.font_size / 12
                fontSizeMode: Text.HorizontalFit
                minimumPixelSize: 16
                font.bold: true
                elide: Text.ElideRight
            }
            AppButton {
                id: transferButton
                objectName: "openDownloadManagerButton"
                Layout.fillWidth: queueHeader.columns < 3
                text: qsTranslate("DownloadManagerPage", "Transfers")
                leftPadding: root.width < 360 ? 6 : 12
                rightPadding: leftPadding
                onClicked: root.openManager()
            }
            AppButton {
                id: addVideosButton
                Layout.fillWidth: queueHeader.columns < 3
                text: qsTr("Add videos")
                leftPadding: root.width < 360 ? 6 : 12
                rightPadding: leftPadding
                highlighted: true
                background: Rectangle {
                    radius: 24
                    color: Material.accent
                    opacity: parent.enabled ? 1 : 0.38
                }
                implicitHeight: 48
                onClicked: addSheet.open()
            }
        }
        QueueBar {
            id: queueTools
            heading: queueStatus
            firstAction: clearButton
            secondAction: selectButton
            RowLayout {
                id: queueStatus
                Layout.columnSpan: queueTools.columns === 2 ? 2 : 1
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    visible: !backend.busy || root.width >= 420
                    text: qsTr("%1 videos").arg(downloadList.count)
                    color: root.mutedColor
                    elide: Text.ElideRight
                }
                ToolButton {
                    visible: backend.busy
                    Layout.fillWidth: root.width < 420
                    text: qsTr("Cancel loading")
                    leftPadding: 6
                    rightPadding: 6
                    implicitHeight: 48
                    onClicked: backend.cancel_fetching()
                }
            }
            ToolButton {
                id: clearButton
                objectName: "clearDownloadListButton"
                Layout.fillWidth: queueTools.columns < 3
                text: qsTr("Clear list")
                implicitHeight: 48
                enabled: downloadList.count > 0 || backend.busy
                Accessible.description: qsTr("Remove all video rows. Downloaded files and history are kept.")
                onClicked: backend.clear_download_list()
            }
            ToolButton {
                id: selectButton
                Layout.fillWidth: queueTools.columns < 3
                text: root.selectionMode ? qsTr("Done") : qsTr("Select")
                implicitHeight: 48
                enabled: root.selectionMode || backend.downloads.removableCount > 0
                onClicked: root.selectionMode = !root.selectionMode
            }
        }
        Label {
            objectName: "lookupStatus"
            Layout.fillWidth: true
            visible: !addSheet.visible && !!text
            text: backend.busy ? backend.preparationStatus || qsTranslate("DownloadsPage", "Looking up link…")
                : lookup.feedback
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.role: Accessible.AlertMessage
        }
        ListView {
            id: downloadList
            onCountChanged: {
                if (!count) {
                    root.selectionMode = false
                    root.expandedJob = ""
                }
            }
            // The shared remote navigator focuses the action within each row.
            keyNavigationEnabled: false
            objectName: "mobileDownloadList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            spacing: 8
            boundsBehavior: Flickable.StopAtBounds
            model: backend.downloads
            ScrollBar.vertical: ScrollBar {}
            delegate: Frame {
                id: card
                objectName: "downloadCard"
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
                DownloadRowState { id: rowState; job: card }
                width: ListView.view.width
                padding: 12
                background: Rectangle {
                    color: root.cardColor
                    radius: 16
                    border.width: card.selected && root.selectionMode ? 2 : 0
                    border.color: Material.accent
                }

                contentItem: ColumnLayout {
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        CheckBox {
                            objectName: "downloadSelectCheck"
                            visible: root.selectionMode
                            implicitWidth: 48
                            implicitHeight: 48
                            checked: card.selected
                            enabled: rowState.editable
                            Accessible.name: qsTr("Select %1").arg(appSettings.anonymous_mode ? qsTr("video") : card.title)
                            onToggled: backend.set_video_selected(card.jobId, checked)
                        }
                        ItemDelegate {
                            Layout.fillWidth: true
                            implicitHeight: Math.max(64, rowText.implicitHeight + 12)
                            padding: 4
                            Accessible.name: qsTr("Video details")
                            Accessible.description: appSettings.anonymous_mode ? qsTr("Video") : card.title
                            onClicked: root.expandedJob = root.expandedJob === card.jobId ? "" : card.jobId
                            contentItem: ColumnLayout {
                                id: rowText
                                spacing: 4
                                Label {
                                    Layout.fillWidth: true
                                    text: appSettings.anonymous_mode ? qsTr("[redacted]") : card.title
                                    textFormat: Text.PlainText
                                    color: root.textColor
                                    font.bold: true
                                    wrapMode: Text.Wrap
                                    maximumLineCount: root.expandedJob === card.jobId ? 20 : 2
                                    elide: Text.ElideRight
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: (appSettings.anonymous_mode ? qsTr("[redacted]") : (card.author || "—")) + " · " + card.duration
                                    textFormat: Text.PlainText
                                    color: root.mutedColor
                                    elide: Text.ElideLeft
                                }
                            }
                        }
                        DownloadDetailsButton {
                            expanded: root.expandedJob === card.jobId
                            onClicked: root.expandedJob = root.expandedJob === card.jobId ? "" : card.jobId
                        }
                    }
                    TransferProgress {
                        id: mobileProgress
                        visible: rowState.active
                        Layout.fillWidth: true
                        phase: card.status
                        value: card.progress
                        Accessible.name: qsTr("Download %1 progress").arg(card.index + 1)
                        Accessible.description: card.status
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        ToolButton {
                            objectName: "downloadRemoveButton"
                            enabled: !rowState.active
                            icon.source: "qrc:/images/graphics/settings/trash.svg"
                            display: AbstractButton.IconOnly
                            Accessible.name: qsTr("Remove video from list")
                            onClicked: {
                                downloadList.forceActiveFocus()
                                backend.remove_video(card.jobId)
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            color: root.mutedColor
                            wrapMode: Text.Wrap
                            textFormat: Text.PlainText
                            text: rowState.stateText + (!mobileProgress.indeterminate &&
                                (card.status === "downloading" || card.status === "remuxing")
                                ? " · " + mobileProgress.percentText + "%" : "")
                                + (card.selectedQuality ? " · " + card.selectedQuality : "")
                        }
                        AppButton {
                            objectName: "downloadStartButton"
                            implicitHeight: 48
                            flat: true
                            Accessible.name: qsTr("Download %1: %2").arg(card.index + 1).arg(text)
                            text: rowState.actionText
                            enabled: rowState.canAct
                            onClicked: rowState.trigger(cleanupStop.checked)
                        }
                    }
                    AppButton {
                        visible: card.status === "failed" && card.errorId !== ""
                        text: qsTr("Error details")
                        implicitHeight: 48
                        onClicked: downloadErrorDialog.showFor(card.jobId)
                    }
                    RowLayout {
                        visible: root.expandedJob === card.jobId
                        Layout.fillWidth: true
                        Label {
                            text: qsTr("Quality")
                            color: root.mutedColor
                        }
                        AppButton {
                            objectName: "loadQualityOptions"
                            visible: !!card.preparation
                            enabled: card.preparation === "listed" && rowState.editable
                            Layout.fillWidth: true
                            implicitHeight: 48
                            text: enabled ? qsTr("Load quality options") : qsTr("Loading…")
                            onClicked: backend.prepare_quality(card.jobId)
                        }
                        DownloadQuality {
                            job: card
                            enabled: rowState.editable
                            Layout.fillWidth: true
                            implicitHeight: 48
                        }
                    }
                }
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: Math.min(parent.width - 32, 360)
                visible: downloadList.count === 0 && !backend.busy
                spacing: 12
                Label {
                    objectName: "queueEmptyHint"
                    Layout.fillWidth: true
                    text: qsTr("Your downloads start here")
                    font.bold: true
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                }
                Label {
                    Layout.fillWidth: true
                    text: qsTr("Add a video, model or playlist link. Choose a quality, then download when you’re ready.")
                    color: root.mutedColor
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                }
                AppButton {
                    Layout.alignment: Qt.AlignHCenter
                    text: qsTr("Add videos")
                    implicitHeight: 48
                    onClicked: addSheet.open()
                }
            }
        }
        ColumnLayout {
            visible: root.selectionMode
            Layout.fillWidth: true
            spacing: 0
            RowLayout {
                Layout.fillWidth: true
                AppButton {
                    Layout.fillWidth: true
                    implicitHeight: 48
                    enabled: backend.downloads.removableCount > root.checkedCount
                    text: qsTr("Select all")
                    onClicked: backend.select_all_videos(true)
                }
                AppButton {
                    Layout.fillWidth: true
                    implicitHeight: 48
                    enabled: root.checkedCount > 0
                    text: qsTr("Clear selection")
                    onClicked: backend.select_all_videos(false)
                }
            }
            AppButton {
                Layout.fillWidth: true
                implicitHeight: 48
                highlighted: true
                background: Rectangle {
                    radius: 24
                    color: Material.accent
                    opacity: parent.enabled ? 1 : 0.38
                }
                objectName: "downloadSelectedButton"
                enabled: root.checkedCount > 0
                text: root.checkedCount ? qsTranslate("DownloadsPage", "Download selected (%1)").arg(root.checkedCount)
                                         : qsTr("Download selected")
                onClicked: backend.download_selected_videos(cleanupStop.checked)
            }
        }
    }
}
