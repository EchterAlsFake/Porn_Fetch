import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    objectName: "downloadManagerPage"
    padding: 12
    property bool cleanupOnStop: false
    property bool showHeading: true
    signal queueRequested()
    // Keep an action and its status usable on a phone even with very large application text.
    readonly property real windowTextSize: Window.window?.font.pointSize ?? appSettings.font_size
    font.pointSize: Math.min(windowTextSize > 0 ? windowTextSize : appSettings.font_size,
                            Math.max(16, Math.floor(width / 36)))
    background: Rectangle { color: Theme.background }

    DownloadErrorDialog { id: errorDialog; objectName: "sessionErrorDialog" }
    DownloadListFocus { view: sessionList }

    ColumnLayout {
        anchors.fill: parent
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Label {
                visible: root.showHeading
                Layout.minimumWidth: 0
                Layout.fillWidth: true
                Layout.maximumWidth: implicitWidth
                text: qsTr("Transfers")
                font.bold: true
                font.pointSize: root.font.pointSize + 4
                fontSizeMode: Text.HorizontalFit
                minimumPixelSize: 16
                elide: Text.ElideRight
                Accessible.role: Accessible.Heading
            }
            HelpButton {
                flat: true
                leftPadding: 8
                rightPadding: 8
                helpText: qsTr("Downloads from this session stay here when the main list is cleared. This list resets when you close Porn Fetch.")
            }
            Item { Layout.fillWidth: true }
            AppButton {
                objectName: "sessionOutputFolderButton"
                text: root.width < 420 * root.font.pointSize / 12 ? qsTr("Open folder") : qsTr("Open output folder")
                Accessible.name: qsTr("Open output folder")
                leftPadding: root.width < 420 ? 8 : 14
                rightPadding: leftPadding
                onClicked: backend.open_output_folder()
            }
        }
        Label {
            visible: sessionList.count > 0
            Layout.fillWidth: true
            text: sessionList.count === 1 ? qsTr("1 download this session") : qsTr("%1 downloads this session").arg(sessionList.count)
            color: Theme.muted
            wrapMode: Text.Wrap
        }
        ListView {
            id: sessionList
            objectName: "sessionDownloadList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            spacing: 8
            boundsBehavior: Flickable.StopAtBounds
            model: backend.sessionDownloads
            activeFocusOnTab: count > 0
            Accessible.role: Accessible.List
            Accessible.name: qsTr("Transfers")
            ScrollBar.vertical: ScrollBar { id: bar }
            SmoothWheelHandler { flickable: sessionList }

            delegate: Rectangle {
                id: entry
                objectName: "sessionDownloadRow"
                required property int index
                required property string jobId
                required property bool attached
                required property string filename
                required property string resultId
                required property bool hasErrorDetails
                required property string title
                required property string author
                required property string selectedQuality
                required property real progress
                required property string status
                property bool expanded: false
                readonly property bool compact: width < 540 * root.font.pointSize / 12
                readonly property bool canControl: attached && (rowState.active || rowState.editable)
                readonly property bool focused: ListView.isCurrentItem && sessionList.activeFocus
                readonly property string displayTitle: appSettings.anonymous_mode
                    ? qsTranslate("DownloadsPage", "Hidden video %1").arg(index + 1) : title
                width: sessionList.width - (bar.visible ? bar.width + 4 : 0)
                implicitHeight: entryContent.implicitHeight + 24
                radius: 10
                color: Theme.surface
                border.color: focused ? Theme.accent : Theme.outline
                border.width: focused || Theme.highContrast ? 2 : 1
                Accessible.role: Accessible.ListItem
                Accessible.name: displayTitle
                Accessible.description: statusLabel.text

                DownloadRowState { id: rowState; job: entry }
                ColumnLayout {
                    id: entryContent
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 6
                    GridLayout {
                        id: layout
                        Layout.fillWidth: true
                        columns: 2
                        columnSpacing: 8
                        rowSpacing: 2
                        readonly property bool stackActions: entry.compact && buttons.implicitWidth
                            + 180 * root.font.pointSize / 12 > width
                        RowLayout {
                            Layout.row: 0
                            Layout.column: 0
                            Layout.columnSpan: entry.compact ? 2 : 1
                            Layout.fillWidth: true
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                spacing: 2
                                Label {
                                    id: titleLabel
                                    Layout.fillWidth: true
                                    text: entry.displayTitle
                                    textFormat: Text.PlainText
                                    font.bold: true
                                    wrapMode: Text.Wrap
                                    maximumLineCount: entry.expanded ? undefined : 2
                                    elide: Text.ElideRight
                                    color: Theme.ink
                                }
                                Label {
                                    id: authorLabel
                                    Layout.fillWidth: true
                                    visible: !!text
                                    text: appSettings.anonymous_mode ? "" : entry.author
                                    textFormat: Text.PlainText
                                    color: Theme.muted
                                    wrapMode: Text.Wrap
                                    maximumLineCount: entry.expanded ? undefined : 1
                                    elide: Text.ElideRight
                                }
                                Label {
                                    id: filenameLabel
                                    Layout.fillWidth: true
                                    visible: !!text
                                    text: appSettings.anonymous_mode ? "" : entry.filename
                                    textFormat: Text.PlainText
                                    color: Theme.muted
                                    wrapMode: entry.expanded ? Text.Wrap : Text.NoWrap
                                    elide: entry.expanded ? Text.ElideNone : Text.ElideMiddle
                                }
                            }
                            DownloadDetailsButton {
                                objectName: "sessionExpandButton"
                                visible: !appSettings.anonymous_mode && (entry.expanded || titleLabel.truncated
                                         || authorLabel.truncated || filenameLabel.truncated)
                                expanded: entry.expanded
                                Accessible.description: entry.displayTitle
                                onClicked: entry.expanded = !entry.expanded
                            }
                        }
                        Label {
                            id: statusLabel
                            Layout.row: 1
                            Layout.column: 0
                            Layout.columnSpan: layout.stackActions ? 2 : 1
                            objectName: "sessionStatusLabel"
                            Layout.fillWidth: true
                            text: rowState.stateText
                                + (sessionProgress.visible && !sessionProgress.indeterminate
                                   ? " · " + sessionProgress.percentText + "%" : "")
                                + (entry.selectedQuality ? " · " + entry.selectedQuality
                                   + (/^\d+$/.test(entry.selectedQuality) ? "p" : "") : "")
                                + (!entry.attached && rowState.editable ? " · " + qsTr("Removed from queue") : "")
                            textFormat: Text.PlainText
                            color: Theme.ink
                            wrapMode: Text.Wrap
                        }
                        GridLayout {
                            id: buttons
                            Layout.row: entry.compact ? (layout.stackActions ? 2 : 1) : 0
                            Layout.rowSpan: entry.compact ? 1 : 2
                            Layout.column: layout.stackActions ? 0 : 1
                            Layout.columnSpan: layout.stackActions ? 2 : 1
                            columns: errorButton.visible && errorButton.implicitWidth + actionButton.implicitWidth
                                + columnSpacing > entryContent.width ? 1 : 2
                            Layout.alignment: Qt.AlignRight
                            visible: entry.canControl || !!entry.resultId
                            AppButton {
                                id: errorButton
                                objectName: "sessionErrorButton"
                                visible: entry.attached && entry.status === "failed" && entry.hasErrorDetails
                                         && !appSettings.anonymous_mode
                                flat: true
                                text: qsTranslate("DownloadsPage", "Error details")
                                onClicked: errorDialog.showFor(entry.jobId)
                            }
                            AppButton {
                                objectName: "sessionRevealButton"
                                visible: !!entry.resultId
                                text: qsTr("Show in folder")
                                Accessible.description: entry.displayTitle
                                onClicked: backend.show_in_folder(entry.resultId)
                            }
                            AppButton {
                                id: actionButton
                                objectName: "sessionActionButton"
                                visible: entry.canControl
                                enabled: entry.canControl && rowState.canAct
                                text: rowState.actionText
                                Accessible.name: qsTranslate("DownloadsPage", "Download %1: %2").arg(entry.index + 1).arg(text)
                                Accessible.description: entry.displayTitle
                                onClicked: if (enabled) rowState.trigger(root.cleanupOnStop)
                            }
                        }
                    }
                    TransferProgress {
                        id: sessionProgress
                        objectName: "sessionProgress"
                        Layout.fillWidth: true
                        visible: rowState.active || (rowState.editable && entry.progress > 0)
                        phase: entry.status
                        value: entry.progress
                        Accessible.name: qsTranslate("AndroidDownloadsPage", "Download %1 progress").arg(entry.index + 1)
                        Accessible.description: rowState.stateText
                    }
                }
            }

            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width
                visible: sessionList.count === 0
                spacing: 12
                Label {
                    objectName: "sessionEmptyHint"
                    Layout.fillWidth: true
                    text: qsTr("No downloads started this session.")
                    color: Theme.muted
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                }
                AppButton {
                    objectName: "sessionQueueButton"
                    Layout.alignment: Qt.AlignHCenter
                    text: qsTr("Go to queue")
                    highlighted: true
                    onClicked: root.queueRequested()
                }
            }
        }
    }
}
