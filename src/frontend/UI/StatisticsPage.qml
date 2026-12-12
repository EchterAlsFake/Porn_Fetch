import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Pane {
    id: root
    objectName: "statisticsPage"
    padding: 0
    signal historyRequested()
    signal restartRequested()
    signal transfersRequested()
    readonly property bool hasHistory: !!statistics.enabled && statistics.total > 0
    readonly property bool pending: typeof appSettings.track_videos === "boolean"
        && appSettings.track_videos !== !!statistics.enabled && typeof noticeCenter !== "undefined"
        && noticeCenter.restartRequired
    readonly property real scaleFactor: Math.max(1, appSettings.font_size / 12)

    property var statistics: ({
        "enabled": false,
        "total": 0,
        "successful": 0,
        "failed": 0,
        "other": 0,
        "successRate": 0,
        "totalSizeMb": 0,
        "lastDownloaded": "",
        "sources": []
    })

    readonly property color accentColor: appSettings.high_contrast ? Theme.accent : (typeof appSettings !== "undefined" && appSettings)
                                         ? appSettings.accent_color : "#7c5cff"
    readonly property bool materialStyle: (typeof appSettings !== "undefined" && appSettings)
                                          && appSettings.core_style === "Material"
    readonly property bool darkMode: materialStyle
                                     ? Material.theme === Material.Dark
                                     : ((typeof appSettings !== "undefined" && appSettings)
                                        ? appSettings.dark_mode : false)
    readonly property color successColor: appSettings.high_contrast ? Theme.ink : darkMode ? "#35d07f" : "#168352"
    readonly property color failureColor: appSettings.high_contrast ? Theme.ink : darkMode ? "#ff627d" : "#c62845"
    readonly property color pendingColor: appSettings.high_contrast ? Theme.ink : darkMode ? "#f5b942" : "#9a6500"
    readonly property color foregroundColor: appSettings.high_contrast ? Theme.ink : materialStyle ? Material.foreground : palette.text
    readonly property color cardColor: appSettings.high_contrast || !darkMode ? Theme.surface : materialStyle
                                       ? Material.dialogColor
                                       : (darkMode ? Qt.lighter(palette.window, 1.18) : palette.base)
    readonly property color subtleTextColor: appSettings.high_contrast ? Theme.ink : Qt.rgba(foregroundColor.r,
                                                     foregroundColor.g,
                                                     foregroundColor.b, 0.62)
    readonly property bool privacyMode: (typeof appSettings !== "undefined" && appSettings)
                                        ? appSettings.anonymous_mode : false
    readonly property int outcomeTotal: statistics.successful + statistics.failed + statistics.other

    function refresh() {
        statistics = databaseBridge.getDashboardStats()
    }

    function formattedDate(value) {
        if (!value)
            return qsTr("No downloads recorded yet")
        var parsed = new Date(value)
        return isNaN(parsed.getTime()) ? value : parsed.toLocaleString(Qt.locale(), Locale.ShortFormat)
    }

    function largestSourceTotal() {
        var largest = 1
        var sources = statistics.sources || []
        for (var index = 0; index < sources.length; ++index)
            largest = Math.max(largest, sources[index].total)
        return largest
    }

    Component.onCompleted: refresh()

    Connections {
        target: databaseBridge

        function onStatisticsChanged() {
            root.refresh()
        }
    }

    background: Rectangle {
        color: "transparent"
    }

    SmoothScrollView {
        id: dashboardScroll
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

        ColumnLayout {
            width: dashboardScroll.availableWidth
            spacing: 16

            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 8
                Layout.rightMargin: 8
                spacing: 12

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3

                    RowLayout {
                        spacing: 10

                        Label {
                            text: qsTr("Download insights")
                            font.pixelSize: 28 * appSettings.font_size / 12
                            font.bold: true
                        }

                        Rectangle {
                            implicitWidth: previewLabel.implicitWidth + 16
                            implicitHeight: 25
                            radius: height / 2
                            color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.18)

                            Label {
                                id: previewLabel
                                anchors.centerIn: parent
                                text: qsTr("PREVIEW")
                                color: root.accentColor
                                font.pixelSize: 11 * appSettings.font_size / 12
                                font.bold: true
                            }
                        }
                    }

                    Label {
                        text: qsTr("A quick look at your local download history")
                        color: root.subtleTextColor
                    }
                }

                AppButton {
                    objectName: "statisticsRefreshButton"
                    visible: root.hasHistory
                    text: qsTr("Refresh")
                    enabled: !databaseBridge.busy
                    onClicked: databaseBridge.refresh()
                }
            }

            Rectangle {
                objectName: "trackingDisabledNotice"
                Layout.fillWidth: true
                Layout.leftMargin: 8
                Layout.rightMargin: 8
                implicitHeight: trackingNotice.implicitHeight + 24
                radius: 10
                visible: !root.hasHistory || root.pending
                color: Qt.rgba(root.pendingColor.r, root.pendingColor.g, root.pendingColor.b, 0.12)
                border.color: Qt.rgba(root.pendingColor.r, root.pendingColor.g, root.pendingColor.b, 0.45)

                Label {
                    id: trackingNotice
                    anchors.fill: parent
                    anchors.margins: 12
                    verticalAlignment: Text.AlignVCenter
                    wrapMode: Text.WordWrap
                    text: root.pending ? (appSettings.track_videos ? qsTr("Tracking starts after restart.") : qsTr("Tracking stops after restart."))
                        : root.statistics.enabled ? qsTr("History is on. Your first recorded transfer will appear here.")
                        : qsTr("Download history is off. Save download history on this device to see totals and trends. Transfers shows this session.")
                }
            }

            Flow {
                Layout.fillWidth: true
                visible: !root.hasHistory || root.pending
                spacing: 12
                AppButton {
                    objectName: "openHistorySettings"
                    text: qsTr("Open history settings")
                    onClicked: root.historyRequested()
                }
                AppButton {
                    visible: root.pending
                    text: qsTr("Restart…")
                    onClicked: root.restartRequested()
                }
                AppButton { text: qsTr("Transfers"); onClicked: root.transfersRequested() }
            }
            GridLayout {
                visible: root.hasHistory
                Layout.fillWidth: true
                Layout.leftMargin: 8
                Layout.rightMargin: 8
                columns: width >= 920 * root.scaleFactor ? 4 : width >= 460 * root.scaleFactor ? 2 : 1
                columnSpacing: 12
                rowSpacing: 12

                MetricCard {
                    objectName: "statisticsTotal"
                    label: qsTr("Tracked videos")
                    value: root.statistics.total
                    detail: qsTr("all database records")
                    highlight: root.accentColor
                }

                MetricCard {
                    objectName: "statisticsSuccessful"
                    label: qsTr("Successful")
                    value: root.statistics.successful
                    detail: qsTr("completed downloads")
                    highlight: root.successColor
                }

                MetricCard {
                    objectName: "statisticsFailed"
                    label: qsTr("Failed")
                    value: root.statistics.failed
                    detail: qsTr("downloads to revisit")
                    highlight: root.failureColor
                }

                MetricCard {
                    objectName: "statisticsSuccessRate"
                    label: qsTr("Success rate")
                    value: root.statistics.successful + root.statistics.failed > 0 ? root.statistics.successRate + "%" : "—"
                    detail: qsTr("finished attempts")
                    highlight: root.pendingColor
                }
            }

            GridLayout {
                visible: root.hasHistory
                columns: width >= 1100 * root.scaleFactor ? 2 : 1
                Layout.fillWidth: true
                Layout.leftMargin: 8
                Layout.rightMargin: 8
                columnSpacing: 12

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 2
                    Layout.preferredHeight: 285 * root.scaleFactor
                    radius: 14
                    color: root.cardColor
                    border.color: appSettings.high_contrast ? Theme.outline : Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.2)

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 18
                        spacing: 10

                        Label {
                            text: qsTr("Download outcomes")
                            font.pixelSize: 18 * appSettings.font_size / 12
                            font.bold: true
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 24

                            Item {
                                Layout.preferredWidth: 210
                                Layout.fillHeight: true

                                Canvas {
                                    id: outcomeChart
                                    objectName: "statisticsOutcomeChart"
                                    anchors.centerIn: parent
                                    width: 180
                                    height: 180

                                    onPaint: {
                                        var context = getContext("2d")
                                        context.reset()
                                        var center = width / 2
                                        var radius = 66
                                        var start = -Math.PI / 2
                                        var values = [root.statistics.successful, root.statistics.failed, root.statistics.other]
                                        var colors = [root.successColor, root.failureColor, root.pendingColor]

                                        context.lineWidth = 22
                                        context.lineCap = "round"
                                        if (root.outcomeTotal === 0) {
                                            context.strokeStyle = Qt.rgba(root.foregroundColor.r, root.foregroundColor.g, root.foregroundColor.b, 0.12)
                                            context.beginPath()
                                            context.arc(center, center, radius, 0, Math.PI * 2)
                                            context.stroke()
                                            return
                                        }

                                        context.lineCap = "butt"
                                        for (var index = 0; index < values.length; ++index) {
                                            if (values[index] === 0)
                                                continue
                                            var angle = (values[index] / root.outcomeTotal) * Math.PI * 2
                                            context.strokeStyle = colors[index]
                                            context.beginPath()
                                            context.arc(center, center, radius, start, start + angle)
                                            context.stroke()
                                            start += angle
                                        }
                                    }

                                    Connections {
                                        target: root
                                        function onStatisticsChanged() { outcomeChart.requestPaint() }
                                        function onSuccessColorChanged() { outcomeChart.requestPaint() }
                                        function onFailureColorChanged() { outcomeChart.requestPaint() }
                                        function onPendingColorChanged() { outcomeChart.requestPaint() }
                                    }
                                }

                                Column {
                                    anchors.centerIn: parent
                                    spacing: 1

                                    Label {
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        text: root.outcomeTotal
                                        font.pixelSize: 28 * appSettings.font_size / 12
                                        font.bold: true
                                    }

                                    Label {
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        text: root.outcomeTotal === 1 ? qsTr("attempt") : qsTr("attempts")
                                        color: root.subtleTextColor
                                        font.pixelSize: 12 * appSettings.font_size / 12
                                    }
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 14

                                OutcomeLegend {
                                    label: qsTr("Successful")
                                    value: root.statistics.successful
                                    markerColor: root.successColor
                                }

                                OutcomeLegend {
                                    label: qsTr("Failed")
                                    value: root.statistics.failed
                                    markerColor: root.failureColor
                                }

                                OutcomeLegend {
                                    label: qsTr("Other / pending")
                                    value: root.statistics.other
                                    markerColor: root.pendingColor
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.preferredHeight: 285 * root.scaleFactor
                    radius: 14
                    color: root.cardColor
                    border.color: appSettings.high_contrast ? Theme.outline : Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.2)

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 20
                        spacing: 18

                        Label {
                            text: qsTr("At a glance")
                            font.pixelSize: 18 * appSettings.font_size / 12
                            font.bold: true
                        }

                        ColumnLayout {
                            spacing: 4

                            Label {
                                text: qsTr("Last activity")
                                color: root.subtleTextColor
                            }

                            Label {
                                Layout.fillWidth: true
                                text: root.formattedDate(root.statistics.lastDownloaded)
                                objectName: "statisticsLastActivity"
                                ToolTip.visible: dateHover.hovered || activeFocus
                                ToolTip.text: new Date(root.statistics.lastDownloaded).toLocaleString(Qt.locale(), Locale.LongFormat)
                                HoverHandler { id: dateHover }
                                activeFocusOnTab: true
                                font.pixelSize: 16 * appSettings.font_size / 12
                                font.bold: true
                                wrapMode: Text.Wrap
                            }
                        }

                        ColumnLayout {
                            spacing: 4

                            Label {
                                text: qsTr("Recorded file size")
                                color: root.subtleTextColor
                            }

                            Label {
                                text: root.statistics.totalSizeMb.toLocaleString(Qt.locale(), "f", 1) + " MB"
                                objectName: "statisticsFileSize"
                                font.pixelSize: 22 * appSettings.font_size / 12
                                font.bold: true
                            }
                        }

                        Item { Layout.fillHeight: true }

                        Label {
                            Layout.fillWidth: true
                            text: qsTr("Statistics stay on this device in your configured PocketBase data folder.")
                            color: root.subtleTextColor
                            wrapMode: Text.WordWrap
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.leftMargin: 8
                Layout.rightMargin: 8
                Layout.bottomMargin: 8
                visible: root.hasHistory
                implicitHeight: sourcesColumn.implicitHeight + 36
                radius: 14
                color: root.cardColor
                border.color: appSettings.high_contrast ? Theme.outline : Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.2)

                ColumnLayout {
                    id: sourcesColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 18
                    spacing: 14

                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Downloads by source")
                        font.pixelSize: 18 * appSettings.font_size / 12
                        font.bold: true
                        wrapMode: Text.Wrap
                    }

                    Repeater {
                        model: root.statistics.sources || []

                        delegate: ColumnLayout {
                            objectName: "statisticsSourceRow"
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: 6

                            RowLayout {
                                Layout.fillWidth: true

                                Label {
                                    Layout.fillWidth: true
                                    text: root.privacyMode ? qsTr("Hidden source") : modelData.name
                                    objectName: "statisticsSourceName"
                                    font.bold: true
                                    elide: Text.ElideRight
                                }

                                Label {
                                    text: modelData.total === 1 ? qsTr("1 video") : qsTr("%1 videos").arg(modelData.total)
                                    color: root.subtleTextColor
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: 10
                                radius: height / 2
                                color: Qt.rgba(root.foregroundColor.r, root.foregroundColor.g, root.foregroundColor.b, 0.08)
                                clip: true

                                Rectangle {
                                    width: parent.width * (modelData.total / root.largestSourceTotal())
                                    height: parent.height
                                    radius: parent.radius
                                    color: "transparent"
                                    clip: true

                                    Row {
                                        anchors.fill: parent

                                        Rectangle {
                                            width: parent.width * (modelData.successful / modelData.total)
                                            height: parent.height
                                            color: root.successColor
                                        }

                                        Rectangle {
                                            width: parent.width * (modelData.failed / modelData.total)
                                            height: parent.height
                                            color: root.failureColor
                                        }

                                        Rectangle {
                                            width: parent.width * (modelData.other / modelData.total)
                                            height: parent.height
                                            color: root.pendingColor
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Label {
                        Layout.fillWidth: true
                        visible: !root.statistics.sources || root.statistics.sources.length === 0
                        objectName: "statisticsEmptySources"
                        text: qsTr("Source activity will appear here after tracked downloads.")
                        color: root.subtleTextColor
                        horizontalAlignment: Text.AlignHCenter
                        padding: 24
                    }
                }
            }
        }
    }

    component MetricCard: Rectangle {
        required property string label
        required property var value
        required property string detail
        required property color highlight

        Layout.fillWidth: true
        Layout.preferredHeight: Math.max(112 * root.scaleFactor, metricColumn.implicitHeight + 24)
        radius: 13
        color: root.cardColor
        border.color: appSettings.high_contrast ? Theme.outline : Qt.rgba(highlight.r, highlight.g, highlight.b, 0.34)

        Rectangle {
            width: 4
            height: parent.height - 28
            anchors.left: parent.left
            anchors.leftMargin: 10
            anchors.verticalCenter: parent.verticalCenter
            radius: 2
            color: parent.highlight
        }

        Column {
            id: metricColumn
            anchors.left: parent.left
            anchors.leftMargin: 28
            anchors.right: parent.right
            anchors.rightMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2

            Label {
                width: parent.width
                wrapMode: Text.Wrap
                text: parent.parent.label
                color: root.subtleTextColor
            }

            Label {
                width: parent.width
                wrapMode: Text.Wrap
                text: parent.parent.value
                font.pixelSize: 27 * appSettings.font_size / 12
                font.bold: true
            }

            Label {
                width: parent.width
                wrapMode: Text.Wrap
                text: parent.parent.detail
                color: root.subtleTextColor
                font.pixelSize: 11 * appSettings.font_size / 12
            }
        }
    }

    component OutcomeLegend: RowLayout {
        required property string label
        required property int value
        required property color markerColor

        spacing: 10

        Rectangle {
            implicitWidth: 11
            implicitHeight: 11
            radius: width / 2
            color: parent.markerColor
        }

        Label {
            Layout.fillWidth: true
            text: parent.label
            color: root.subtleTextColor
        }

        Label {
            text: parent.value
            font.pixelSize: 17 * appSettings.font_size / 12
            font.bold: true
        }
    }
}
