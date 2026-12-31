import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    objectName: "statisticsPage"
    padding: width < 600 ? 12 : 24
    background: Rectangle { color: Theme.background }
    signal historyRequested()
    signal restartRequested()
    signal transfersRequested()

    readonly property real scaleFactor: Math.max(1, appSettings.font_size / 12)
    readonly property bool materialStyle: Theme.materialStyle
    readonly property color foregroundColor: Theme.ink
    readonly property color cardColor: Theme.surface
    readonly property color previewColor: Qt.tint(Theme.background, Qt.alpha(Theme.accent, 0.13))
    readonly property color successColor: Theme.highContrast ? Theme.ink : Theme.dark ? "#54d9a1" : "#126b49"
    readonly property color failureColor: Theme.highContrast ? Theme.ink : Theme.dark ? "#ff8397" : "#b51f3b"
    readonly property color pendingColor: Theme.highContrast ? Theme.ink : Theme.dark ? "#f5bd55" : "#865600"
    readonly property bool privacyMode: appSettings.anonymous_mode
    readonly property bool pending: typeof appSettings.track_videos === "boolean"
        && appSettings.track_videos !== !!statistics.enabled && typeof noticeCenter !== "undefined"
        && noticeCenter.restartRequired
    readonly property bool hasHistory: !!statistics.enabled && statistics.total > 0
    readonly property bool readFailed: statistics.enabled && databaseBridge.historyReadFailed
    // Saving a download also makes the bridge busy. Keep the header stable
    // during routine writes while still showing an explicit reload in progress.
    property bool refreshRequested: false
    readonly property bool reading: statistics.enabled && databaseBridge.busy && (!hasHistory || refreshRequested)
    readonly property bool compact: dashboardScroll.availableWidth < 570 * scaleFactor
    readonly property int outcomeTotal: statistics.successful + statistics.failed + statistics.other
    readonly property int finished: statistics.successful + statistics.failed
    readonly property real sizeMiB: statistics.totalSizeMb
    readonly property var lastActivity: {
        const stamp = statistics.lastDownloaded.replace(" ", "T")
        return new Date(stamp && stamp.includes("T") && !/([+-]\d\d:?\d\d|Z)$/.test(stamp) ? stamp + "Z" : stamp)
    }
    readonly property bool validDate: !!statistics.lastDownloaded && !isNaN(lastActivity.getTime())
    property var statistics: ({
        enabled: databaseBridge.trackingEnabled, total: 0, successful: 0, failed: 0, other: 0,
        successRate: 0, totalSizeMb: 0, lastDownloaded: "", sources: []
    })

    readonly property int pageSize: 10
    property int sourcePage: 0
    readonly property int firstSource: sourcePage * pageSize
    readonly property int sourceCount: statistics.sources.length
    readonly property int lastSource: Math.min(sourceCount, firstSource + pageSize)
    // The tracker ranks all sources. Keep one scale across every page.
    readonly property int largestSource: sourceCount ? Math.max(1, statistics.sources[0].total) : 1
    property bool dirty: false

    function refresh() {
        dirty = !visible
        if (visible && statistics.enabled) databaseBridge.requestDashboardStats()
    }
    Component.onCompleted: refresh()
    onVisibleChanged: if (visible && dirty) refresh()
    Connections {
        target: databaseBridge
        function onBusyChanged() { if (!databaseBridge.busy) root.refreshRequested = false }
        function onStatisticsChanged() { root.refresh() }
        function onDashboardReady(values) {
            root.statistics = values
            root.sourcePage = Math.min(root.sourcePage, Math.max(0, Math.ceil(root.sourceCount / root.pageSize) - 1))
        }
    }

    component BodyText: Label {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        color: Theme.muted
        font.pixelSize: 14 * root.scaleFactor
        wrapMode: Text.Wrap
    }

    component Heading: BodyText {
        font.pixelSize: 18 * root.scaleFactor
        font.weight: Font.DemiBold
        color: Theme.ink
        Accessible.role: Accessible.Heading
    }

    component Card: Rectangle {
        default property alias content: cardBody.data
        property int inset: root.compact ? 14 : 20
        Layout.fillWidth: true
        Layout.fillHeight: true
        implicitHeight: cardBody.implicitHeight + 2 * inset
        radius: 12
        color: root.cardColor
        border.color: Theme.settingsDivider
        ColumnLayout {
            id: cardBody
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: parent.inset
            spacing: 14
        }
    }

    component MetricCard: Card {
        id: metric
        required property string label
        required property var value
        required property string detail
        required property color highlight

        Layout.preferredWidth: 1
        inset: 16
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 5
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Rectangle { implicitWidth: 8; implicitHeight: 8; radius: 4; color: metric.highlight }
                BodyText { text: metric.label; color: Theme.ink; font.weight: Font.DemiBold }
            }
            BodyText { text: metric.value; font.pixelSize: 28 * root.scaleFactor; font.bold: true; color: Theme.ink }
            BodyText { text: metric.detail; font.pixelSize: 13 * root.scaleFactor }
        }
    }

    component OutcomeLegend: RowLayout {
        id: legend
        required property string label
        required property int value
        required property color markerColor
        Layout.fillWidth: true
        spacing: 10
        Rectangle { implicitWidth: 10; implicitHeight: 10; radius: 5; color: legend.markerColor }
        BodyText { text: legend.label }
        BodyText {
            Layout.fillWidth: false
            text: legend.value
            font.pixelSize: 17 * root.scaleFactor
            color: Theme.ink
            font.bold: true
        }
    }

    FormScrollView {
        id: dashboardScroll
        objectName: "statisticsScroll"
        anchors.fill: parent
        ScrollBar.vertical.visible: contentHeight > availableHeight

        ColumnLayout {
            width: dashboardScroll.availableWidth
            spacing: 16
            GridLayout {
                Layout.fillWidth: true
                columns: root.compact ? 1 : 2
                columnSpacing: 12
                rowSpacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Flow {
                        Layout.fillWidth: true
                        spacing: 10
                        Heading {
                            text: qsTr("Download insights")
                            width: Math.min(implicitWidth, parent.width)
                            font.pixelSize: (root.compact ? 24 : 28) * root.scaleFactor
                        }
                        Label {
                            text: qsTr("PREVIEW")
                            width: Math.min(implicitWidth, parent.width)
                            wrapMode: Text.Wrap
                            topPadding: 6; bottomPadding: 6
                            leftPadding: 10; rightPadding: 10
                            font.pixelSize: 11 * root.scaleFactor
                            font.bold: true
                            color: Theme.accentText(root.previewColor)
                            background: Rectangle { radius: 8; color: root.previewColor }
                        }
                    }
                    BodyText { text: qsTr("The latest recorded status for each item in your local history.") }
                }
                CreatorButton {
                    id: refreshButton
                    objectName: "statisticsRefreshButton"
                    visible: root.statistics.enabled
                    enabled: !root.reading
                    Layout.maximumWidth: dashboardScroll.availableWidth
                    text: root.reading ? qsTr("Refreshing…") : root.readFailed ? qsTr("Try again") : qsTr("Refresh")
                    onClicked: {
                        root.refreshRequested = true
                        databaseBridge.refresh()
                    }
                }
            }

            Card {
                objectName: "trackingDisabledNotice"
                visible: !root.hasHistory || root.pending || root.readFailed
                Layout.fillHeight: false
                Heading {
                    objectName: "statisticsNoticeTitle"
                    text: root.pending ? (appSettings.track_videos ? qsTr("Tracking starts after restart.") : qsTr("Tracking stops after restart."))
                        : !root.statistics.enabled ? qsTr("Download history is off")
                        : root.reading ? qsTr("Loading download history…")
                        : root.readFailed ? qsTr("Could not load download history")
                        : qsTr("History is on")
                }
                BodyText {
                    visible: !root.reading || root.hasHistory || root.pending
                    text: root.readFailed ? (root.hasHistory
                        ? qsTr("Showing the previous totals. Check your PocketBase settings and try again.")
                        : qsTr("Check your PocketBase settings and try again."))
                        : root.pending ? qsTr("Restart the app to apply your history settings.")
                        : root.statistics.enabled ? qsTr("Your first recorded transfer will appear here.")
                        : qsTr("Save download history on this device to see totals and outcomes. Open Transfers to see this session.")
                    Accessible.role: Accessible.StaticText
                }
                Flow {
                    Layout.fillWidth: true
                    visible: !root.reading || root.pending
                    spacing: 8
                    CreatorButton {
                        objectName: "openHistorySettings"
                        width: Math.min(implicitWidth, parent.width)
                        text: qsTr("Open history settings")
                        highlighted: !root.statistics.enabled && !root.pending
                        onClicked: root.historyRequested()
                    }
                    CreatorButton {
                        visible: root.pending
                        width: Math.min(implicitWidth, parent.width)
                        text: qsTr("Restart…")
                        highlighted: true
                        onClicked: root.restartRequested()
                    }
                    CreatorButton {
                        width: Math.min(implicitWidth, parent.width)
                        text: qsTr("Transfers")
                        onClicked: root.transfersRequested()
                    }
                }
            }

            GridLayout {
                visible: root.hasHistory
                Layout.fillWidth: true
                columns: width >= 870 * root.scaleFactor ? 4 : width >= 375 * root.scaleFactor ? 2 : 1
                columnSpacing: 12; rowSpacing: 12
                uniformCellWidths: true
                MetricCard {
                    objectName: "statisticsTotal"
                    label: qsTr("Tracked items")
                    value: root.statistics.total
                    detail: qsTr("Unique records")
                    highlight: Theme.accent
                }
                MetricCard {
                    objectName: "statisticsSuccessful"
                    label: qsTr("Successful")
                    value: root.statistics.successful
                    detail: qsTr("Completed downloads")
                    highlight: root.successColor
                }
                MetricCard {
                    objectName: "statisticsFailed"
                    label: qsTr("Failed")
                    value: root.statistics.failed
                    detail: qsTr("Downloads to revisit")
                    highlight: root.failureColor
                }
                MetricCard {
                    objectName: "statisticsSuccessRate"
                    label: qsTr("Success rate")
                    value: root.finished ? root.statistics.successRate + "%" : "—"
                    detail: root.finished ? qsTr("Finished items (%1)").arg(root.finished) : qsTr("No finished items")
                    highlight: root.pendingColor
                }
            }

            GridLayout {
                visible: root.hasHistory
                columns: width >= 850 * root.scaleFactor ? 2 : 1
                Layout.fillWidth: true
                rowSpacing: 12; columnSpacing: 12
                Card {
                    Layout.preferredWidth: 3
                    Heading { text: qsTr("Download outcomes") }
                    GridLayout {
                        id: outcomes
                        Layout.fillWidth: true
                        columns: width >= 420 * root.scaleFactor ? 2 : 1
                        columnSpacing: 28; rowSpacing: 12
                        Item {
                            Layout.alignment: Qt.AlignHCenter
                            Layout.preferredWidth: Math.min(outcomes.width, 164 * root.scaleFactor)
                            Layout.preferredHeight: width
                            Canvas {
                                id: outcomeChart
                                objectName: "statisticsOutcomeChart"
                                anchors.fill: parent
                                Accessible.role: Accessible.Graphic
                                Accessible.name: qsTr("Download outcomes")
                                Accessible.description: qsTr("%1 successful, %2 failed, %3 other")
                                    .arg(root.statistics.successful).arg(root.statistics.failed).arg(root.statistics.other)
                                onPaint: {
                                    const ctx = getContext("2d")
                                    ctx.reset()
                                    if (!root.outcomeTotal) return
                                    const center = width / 2
                                    const radius = width * 0.422
                                    const counts = [root.statistics.successful, root.statistics.failed, root.statistics.other]
                                    const colors = [root.successColor, root.failureColor, root.pendingColor]
                                    let start = -Math.PI / 2
                                    ctx.lineWidth = width * 0.11
                                    for (let i = 0; i < counts.length; i++) {
                                        if (!counts[i]) continue
                                        const angle = counts[i] * Math.PI * 2 / root.outcomeTotal
                                        const gap = counts[i] === root.outcomeTotal ? 0 : Math.min(angle / 6, 0.018)
                                        ctx.strokeStyle = colors[i]
                                        ctx.beginPath()
                                        ctx.arc(center, center, radius, start + gap, start + angle - gap)
                                        ctx.stroke()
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
                                width: parent.width * 0.68
                                Label {
                                    text: root.outcomeTotal
                                    width: parent.width
                                    color: Theme.ink
                                    font.pixelSize: 27 * root.scaleFactor
                                    font.bold: true
                                    fontSizeMode: Text.HorizontalFit
                                    minimumPixelSize: 12
                                    horizontalAlignment: Text.AlignHCenter
                                }
                                Label {
                                    width: parent.width
                                    color: Theme.muted
                                    text: qsTr("Tracked")
                                    font.pixelSize: 13 * root.scaleFactor
                                    horizontalAlignment: Text.AlignHCenter
                                    wrapMode: Text.Wrap
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 16
                            OutcomeLegend { label: qsTr("Successful"); value: root.statistics.successful; markerColor: root.successColor }
                            OutcomeLegend { label: qsTr("Failed"); value: root.statistics.failed; markerColor: root.failureColor }
                            OutcomeLegend { label: qsTr("Other or pending"); value: root.statistics.other; markerColor: root.pendingColor }
                        }
                    }
                }
                Card {
                    Layout.preferredWidth: 2
                    Heading { text: qsTr("At a glance") }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 4
                        BodyText { text: qsTr("Last activity") }
                        BodyText {
                            objectName: "statisticsLastActivity"
                            text: root.privacyMode ? qsTr("Hidden in anonymous mode")
                                : root.validDate ? root.lastActivity.toLocaleString(Qt.locale(), Locale.ShortFormat)
                                : qsTr("Date unavailable")
                            color: Theme.ink
                            font.pixelSize: 17 * root.scaleFactor
                            font.weight: Font.DemiBold
                            activeFocusOnTab: !root.privacyMode && root.validDate
                            ToolTip.visible: activeFocusOnTab && (dateHover.hovered || activeFocus)
                            ToolTip.text: activeFocusOnTab ? root.lastActivity.toLocaleString(Qt.locale(), Locale.LongFormat) : ""
                            HoverHandler { id: dateHover }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 4
                        BodyText { text: qsTr("Recorded file size") }
                        BodyText {
                            objectName: "statisticsFileSize"
                            text: root.sizeMiB >= 1024 ? qsTr("%1 GiB").arg((root.sizeMiB / 1024).toLocaleString(Qt.locale(), "f", 2))
                                : qsTr("%1 MiB").arg(root.sizeMiB.toLocaleString(Qt.locale(), "f", 1))
                            font.pixelSize: 22 * root.scaleFactor
                            font.bold: true
                            color: Theme.ink
                        }
                    }
                    BodyText { text: qsTr("Sizes reflect the files at the time each status was saved.") }
                }
            }
            Card {
                objectName: "statisticsSources"
                visible: root.hasHistory
                Layout.fillHeight: false
                Heading { text: qsTr("Downloads by source") }
                GridLayout {
                    visible: root.sourceCount > root.pageSize
                    Layout.fillWidth: true
                    columns: root.compact ? 1 : 2
                    rowSpacing: 6
                    BodyText {
                        objectName: "statisticsSourceRange"
                        text: qsTr("Sources %1–%2 of %3").arg(root.firstSource + 1).arg(root.lastSource).arg(root.sourceCount)
                    }
                    RowLayout {
                        spacing: 8
                        CreatorButton {
                            id: previousSources
                            objectName: "statisticsPreviousSources"
                            enabled: root.sourcePage > 0
                            text: qsTr("Previous")
                            Layout.maximumWidth: Math.max(0, (dashboardScroll.availableWidth - 48) / 2)
                            onClicked: {
                                root.sourcePage--
                                if (!enabled) nextSources.forceActiveFocus(Qt.TabFocusReason)
                            }
                        }
                        CreatorButton {
                            id: nextSources
                            objectName: "statisticsNextSources"
                            enabled: root.lastSource < root.sourceCount
                            text: qsTr("Next")
                            Layout.maximumWidth: Math.max(0, (dashboardScroll.availableWidth - 48) / 2)
                            onClicked: {
                                root.sourcePage++
                                if (!enabled) previousSources.forceActiveFocus(Qt.TabFocusReason)
                            }
                        }
                    }
                }
                Repeater {
                    model: root.visible && root.hasHistory ? root.statistics.sources.slice(root.firstSource, root.lastSource) : []
                    delegate: ColumnLayout {
                        id: source
                        objectName: "statisticsSourceRow"
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 6
                        GridLayout {
                            Layout.fillWidth: true
                            columns: root.compact ? 1 : 2
                            columnSpacing: 16; rowSpacing: 4
                            BodyText {
                                objectName: "statisticsSourceName"
                                text: root.privacyMode ? qsTr("Hidden source") : source.modelData.name
                                font.weight: Font.DemiBold
                                color: Theme.ink
                            }
                            BodyText {
                                objectName: "statisticsSourceCounts"
                                Layout.fillWidth: root.compact
                                font.pixelSize: 13 * root.scaleFactor
                                text: qsTr("%1 total · %2 successful · %3 failed · %4 other")
                                    .arg(source.modelData.total).arg(source.modelData.successful)
                                    .arg(source.modelData.failed).arg(source.modelData.other)
                            }
                        }
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: 8
                            color: Qt.alpha(Theme.ink, 0.09)
                            radius: 2
                            Row {
                                anchors.fill: parent
                                Repeater {
                                    model: [source.modelData.successful, source.modelData.failed, source.modelData.other]
                                    delegate: Rectangle {
                                        required property int modelData
                                        required property int index
                                        width: parent.width * modelData / root.largestSource
                                        height: parent.height
                                        color: [root.successColor, root.failureColor, root.pendingColor][index]
                                        border.width: Theme.highContrast && width > 2 ? 1 : 0
                                        border.color: Theme.surface
                                    }
                                }
                            }
                        }
                    }
                }
                BodyText {
                    visible: !root.sourceCount
                    objectName: "statisticsEmptySources"
                    text: qsTr("Source activity will appear here after tracked downloads.")
                }
            }
        }
    }
}
