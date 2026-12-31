import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var controller: typeof noticeCenter !== "undefined" ? noticeCenter : null
    property bool blocked: false
    property bool canRestart: false
    property bool restartPending: false
    readonly property bool available: !blocked && !!controller && !controller.shuttingDown
    readonly property bool presenting: activityDialog.visible || feedbackDialog.visible
                                       || decisionDialog.visible || restartDialog.visible
    function offerRestart() {
        restartPending = true
        presentNext()
    }

    ScrollableMessageDialog {
        id: restartDialog
        objectName: "restartDialog"
        onClosed: Qt.callLater(root.presentNext)
        title: qsTr("Restart required")
        message: qsTr("Restart to apply your changes. Your queue is saved. Transfers stay paused. Finish or stop active work first.")
        modal: true
        font.pointSize: Math.min(appSettings.font_size, 20)
        standardButtons: Dialog.NoButton
        footer: RowLayout {
            ActivityButton {
                Layout.fillWidth: true
                Layout.leftMargin: restartDialog.leftPadding
                Layout.bottomMargin: 12
                text: qsTr("Later")
                onClicked: restartDialog.close()
            }
            ActivityButton {
                Layout.fillWidth: true
                Layout.rightMargin: restartDialog.rightPadding
                Layout.bottomMargin: 12
                text: qsTr("Restart now")
                onClicked: { restartDialog.close(); backend.restart_application() }
            }
        }
    }
    readonly property int entryCount: controller ? controller.entryCount : 0
    readonly property var decision: controller ? controller.pendingDecision : ({})
    property string pendingAnnouncement: ""
    property bool pendingUrgent: false
    function clearAnnouncement() {
        announcementTimer.stop()
        pendingAnnouncement = ""
        pendingUrgent = false
    }
    readonly property int feedbackLimit: 8
    property var feedbackQueue: []
    function enqueueFeedback(title, message) {
        // Overflow remains available in Recent activity.
        if (feedbackQueue.length < feedbackLimit)
            feedbackQueue.push({title, message})
        presentNext()
    }
    function openActivity() {
        if (available && !presenting)
            activityDialog.open()
    }
    spacing: 0
    Accessible.role: Accessible.Grouping
    Accessible.name: qsTr("Application notifications")
    function presentNext() {
        if (!available || presenting)
            return
        if (decision.action) {
            decisionDialog.action = decision.action;
            decisionDialog.title = decision.title;
            decisionDialog.message = decision.message;
            decisionDialog.open();
        } else if (restartPending) {
            restartPending = false
            if (canRestart) {
                restartDialog.open()
            } else {
                feedbackDialog.restartNotice = true
                feedbackDialog.title = qsTr("Restart required")
                feedbackDialog.message = qsTr("Restart Porn Fetch to apply your changed settings.")
                feedbackDialog.open()
            }
        } else if (feedbackQueue.length) {
            const next = feedbackQueue.shift()
            feedbackDialog.restartNotice = false
            feedbackDialog.title = next.title
            feedbackDialog.message = next.message
            feedbackDialog.open()
        }
    }
    onDecisionChanged: Qt.callLater(presentNext)

    Connections {
        target: appSettings
        function onAnonymousModeChanged() {
            activityDialog.pendingAction = ""
            activityDialog.close();
            activityDialog.displayedEntries = [];
            root.clearAnnouncement()
            root.feedbackQueue = [];
            feedbackDialog.message = "";
            feedbackDialog.title = "";
            feedbackDialog.close();
        }
    }

    function performAction(action) {
        if (!available || !activityDialog.opened || activityDialog.pendingAction)
            return
        activityDialog.pendingAction = action;
        activityDialog.close();
    }

    function dispatchAction(action) {
        if (action === "retry")
            backend.retry_failed_downloads();
        else if (action === "metadata")
            backend.retry_library_exports();
        else if (action === "output")
            backend.open_output_folder();
        else if (action === "updates")
            backend.review_update();
    }

    Connections {
        target: root.controller
        function onEntriesChanged() {
            // A repeated failure or an eviction can change history without changing its size.
            if (activityDialog.visible && root.controller.entryCount)
                activityDialog.updates++
        }
        function onEntryCountChanged() {
            if (root.controller.entryCount === 0) {
                root.clearAnnouncement()
                activityDialog.displayedEntries = []
                activityDialog.updates = 0
            }
        }
        function onRestartPrompt() { root.offerRestart() }
        function onRestartRequiredChanged() {
            if (!root.controller.restartRequired) {
                root.restartPending = false
                restartDialog.close()
                if (feedbackDialog.restartNotice)
                    feedbackDialog.close()
            }
        }
        function onDirectRequested(title, message) {
            root.enqueueFeedback(title, message)
        }
        function onAnnounced(message, urgent) {
            if (root.pendingUrgent && !urgent && !root.controller.shuttingDown)
                return
            root.pendingAnnouncement = message;
            root.pendingUrgent = urgent;
            if (!root.blocked && !announcementTimer.running)
                announcementTimer.start();
        }
    }
    Timer {
        id: announcementTimer
        interval: root.controller ? root.controller.announcementWindow : 650
        onTriggered: {
            if (!root.blocked) {
                root.Accessible.announce(root.pendingAnnouncement, root.pendingUrgent ? Accessible.Assertive : Accessible.Polite);
                root.pendingAnnouncement = "";
                root.pendingUrgent = false;
            }
        }
    }
    onBlockedChanged: {
        if (!blocked && pendingAnnouncement)
            announcementTimer.restart();
        Qt.callLater(presentNext);
    }

    RowLayout {
        AppButton {
            id: activityButton
            font.pointSize: Math.min(20, appSettings?.font_size || 12)
            objectName: "recentActivityButton"
            Layout.minimumWidth: 0
            text: qsTr("Activity (%1)").arg(root.entryCount)
            Accessible.name: qsTr("Recent activity (%1)").arg(root.entryCount)
            ToolTip.visible: !root.presenting && (hovered || visualFocus)
            ToolTip.text: qsTr("View messages and errors")
            implicitHeight: Math.max(48, contentItem.implicitHeight + topPadding + bottomPadding)
            enabled: root.available
            onClicked: root.openActivity()
        }
    }

    ScrollableMessageDialog {
        id: feedbackDialog
        objectName: "directFeedbackDialog"
        property bool restartNotice: false
        font.pointSize: Math.min(appSettings.font_size, Math.max(16, Math.floor(width / 28)))
        modal: true
        onClosed: Qt.callLater(root.presentNext)
    }

    ScrollableMessageDialog {
        id: decisionDialog
        objectName: "notificationDecisionDialog"
        property string action: ""
        font.pointSize: Math.min(appSettings.font_size, Math.max(16, Math.floor(width / 28)))
        modal: true
        // Keep the entire question and both answers readable on narrow screens.
        header: Label {
            text: decisionDialog.title
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.role: Accessible.Heading
            font.weight: Font.DemiBold
            font.pointSize: Math.max(14, Math.min(22, decisionDialog.font.pointSize * 1.2))
            leftPadding: decisionDialog.leftPadding
            rightPadding: decisionDialog.rightPadding
            topPadding: 16
        }
        standardButtons: Dialog.Yes | Dialog.No
        footer: DialogButtonBox {
            standardButtons: decisionDialog.standardButtons
        }
        onAccepted: root.controller.resolve_decision(action, true)
        onRejected: root.controller.resolve_decision(action, false)
        onClosed: Qt.callLater(root.presentNext)
    }

    component ActivityButton: AppButton {
        id: actionButton
        leftPadding: 12
        rightPadding: 12
        implicitHeight: Math.max(Theme.carMode ? 64 : 48, contentItem.implicitHeight + 20)
        contentItem: Label {
            text: actionButton.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            color: actionButton.enabled ? Theme.ink : Theme.disabledInk
        }
        ContrastOutline {
            control: actionButton
            parent: actionButton
            visible: actionButton.visualFocus && !Theme.highContrast
            border.color: Theme.accentText(Theme.background)
        }
    }

    Dialog {
        id: activityDialog
        ContrastPopupBackground { popup: activityDialog }
        objectName: "recentActivityDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        readonly property bool compact: width < 500 || height < 480
        width: Math.max(1, Math.min(680, parent.width - (parent.width < 500 ? 16 : 32)))
        height: Math.max(1, Math.min(640, parent.height - (parent.height < 480 ? 16 : 32)))
        padding: compact ? 12 : 20
        topPadding: 8
        font.pointSize: Math.max(11, Math.min(appSettings.font_size, compact ? 16 : 20))
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        title: qsTr("Recent activity")
        property var previousFocus: null
        property var displayedEntries: []
        property string pendingAction: ""
        property int updates: 0
        function refresh() {
            displayedEntries = root.controller ? root.controller.activity_snapshot() : []
            updates = 0
            activityList.positionViewAtBeginning()
        }
        onAboutToShow: {
            previousFocus = root.ApplicationWindow.window.activeFocusItem;
            refresh()
        }
        onOpened: {
            activityList.forceActiveFocus(Qt.TabFocusReason)
            activityList.positionViewAtBeginning()
        }
        onClosed: {
            var item = previousFocus;
            previousFocus = null
            var action = pendingAction;
            pendingAction = "";
            displayedEntries = [];
            if (root.controller)
                root.controller.release_snapshot()
            Qt.callLater(function () {
                // Finish closing Activity before opening another modal dialog.
                if (!root.available || root.presenting) return
                if (action) {
                    root.dispatchAction(action);
                } else if (item && item.visible && item.enabled) {
                    item.focus = false;
                    item.forceActiveFocus(Qt.TabFocusReason);
                }
                root.presentNext()
            });
        }
        header: RowLayout {
            Label {
                Layout.fillWidth: true
                Layout.leftMargin: activityDialog.leftPadding
                Layout.topMargin: 8
                text: activityDialog.title
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pointSize: Math.max(14, activityDialog.font.pointSize + 1)
                font.weight: Font.DemiBold
                Accessible.role: Accessible.Heading
            }
            ToolButton {
                objectName: "closeActivity"
                Layout.topMargin: 8
                Layout.rightMargin: 8
                Layout.preferredWidth: Theme.carMode ? 64 : 48
                Layout.preferredHeight: Layout.preferredWidth
                text: "×"
                font.pixelSize: 28
                Accessible.name: qsTranslate("ActionPicker", "Close")
                ToolTip.visible: hovered || visualFocus
                ToolTip.text: Accessible.name
                onClicked: activityDialog.close()
            }
        }
        contentItem: ColumnLayout {
            spacing: 8
            ListView {
                id: activityList
                objectName: "recentActivityList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                activeFocusOnTab: true
                keyNavigationEnabled: false
                spacing: 8
                // Keep reading position and keyboard focus stable when background
                // tasks publish messages. Refresh is an explicit user action.
                model: activityDialog.displayedEntries
                Accessible.role: Accessible.List
                Accessible.name: qsTr("Recent application messages")
                ScrollBar.vertical: ScrollBar { id: messagesBar }
                function reveal(button) {
                    if (!button.activeFocus) return
                    const top = button.mapToItem(contentItem, 0, 0).y
                    const bottom = top + button.height
                    if (top < contentY)
                        contentY = Math.max(originY, top - 8)
                    else if (bottom > contentY + height)
                        contentY = Math.min(top, bottom - height + 8)
                }
                Keys.onPressed: event => {
                    let step
                    if (event.key === Qt.Key_PageDown) step = height * 0.8
                    else if (event.key === Qt.Key_PageUp) step = -height * 0.8
                    else if (Window.activeFocusItem !== activityList && Window.activeFocusItem !== currentItem) return
                    else if (event.key === Qt.Key_Down) step = 64
                    else if (event.key === Qt.Key_Up) step = -64
                    else return
                    const bottom = originY + Math.max(0, contentHeight - height)
                    const target = Math.max(originY, Math.min(bottom, contentY + step))
                    event.accepted = target !== contentY
                    contentY = target
                }
                footer: Column {
                    width: activityList.width - messagesBar.width
                    Label {
                        width: parent.width
                        visible: !activityList.count
                        padding: 12
                        text: qsTr("No messages yet.")
                        wrapMode: Text.Wrap
                        horizontalAlignment: Text.AlignHCenter
                    }
                    Label {
                        width: parent.width
                        padding: 8
                        color: Theme.muted
                        text: qsTr("Messages are kept for this session only. Downloaded videos use the output folder in Settings.")
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                }
                delegate: Pane {
                    id: activityRow
                    required property var modelData
                    width: ListView.view.width - messagesBar.width
                    padding: 12
                    background: Rectangle {
                        radius: 8
                        color: Theme.settingsCanvas
                        border.color: activityRow.visualFocus ? Theme.accent : Theme.settingsDivider
                        border.width: activityRow.visualFocus ? 2 : 1
                    }
                    contentItem: ColumnLayout {
                        spacing: 6
                        Label {
                            Layout.fillWidth: true
                            font.bold: true
                            Accessible.role: Accessible.Heading
                            text: activityRow.modelData.title + (activityRow.modelData.count > 1
                                  ? qsTr(" (%1 occurrences)").arg(activityRow.modelData.count) : "")
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        Label {
                            Layout.fillWidth: true
                            text: activityRow.modelData.message
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        Label {
                            Layout.fillWidth: true
                            text: activityRow.modelData.details
                            color: Theme.muted
                            visible: text !== ""
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            ActivityButton {
                                id: copyMessageButton
                                objectName: "copyActivityMessage"
                                property bool copied: false
                                width: Math.min(implicitWidth, parent.width)
                                onActiveFocusChanged: activityList.reveal(this)
                                text: !copiedTimer.running ? qsTr("Copy message")
                                      : copied ? qsTr("Copied") : qsTr("Copy failed")
                                Accessible.name: qsTr("Copy message")
                                onClicked: {
                                    copied = root.controller.copy(activityRow.modelData.id)
                                    copiedTimer.restart()
                                    if (!copied)
                                        Accessible.announce(qsTr("Copy failed"), Accessible.Polite)
                                }
                                Timer {
                                    id: copiedTimer
                                    interval: 3000
                                    onTriggered: copyMessageButton.copied = false
                                }
                            }
                            ActivityButton {
                                objectName: "activityAction"
                                width: Math.min(implicitWidth, parent.width)
                                onActiveFocusChanged: activityList.reveal(this)
                                readonly property string actionName: activityRow.modelData.action
                                visible: text !== ""
                                text: {
                                    switch (actionName) {
                                    case "retry": return qsTr("Retry failed downloads")
                                    case "metadata": return qsTr("Retry metadata export")
                                    case "updates": return qsTr("Review update")
                                    case "output": return qsTr("Open output folder")
                                    default: return ""
                                    }
                                }
                                onClicked: root.performAction(actionName)
                            }
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ActivityButton {
                    id: refreshButton
                    objectName: "refreshActivity"
                    Layout.fillWidth: true
                    font.pointSize: Math.min(activityDialog.font.pointSize, activityDialog.width < 360 ? 14 : 18)
                    leftPadding: 8
                    rightPadding: 8
                    text: activityDialog.updates ? qsTr("Refresh (%1)").arg(activityDialog.updates)
                          : activityDialog.compact ? qsTr("Refresh") : qsTr("Refresh messages")
                    Accessible.name: activityDialog.updates ? text : qsTr("Refresh messages")
                    font.bold: activityDialog.updates > 0
                    onClicked: activityDialog.refresh()
                }
                ActivityButton {
                    objectName: "clearActivity"
                    Layout.fillWidth: true
                    Layout.minimumWidth: Math.min(implicitWidth, parent.width * 0.42)
                    font.pointSize: refreshButton.font.pointSize
                    leftPadding: 8
                    rightPadding: 8
                    text: activityDialog.compact ? qsTr("Clear") : qsTr("Clear messages")
                    Accessible.name: qsTr("Clear messages")
                    enabled: activityList.count > 0
                    onClicked: {
                        refreshButton.forceActiveFocus(Qt.TabFocusReason)
                        root.controller.clear_displayed()
                        activityDialog.refresh()
                    }
                }
            }
        }
    }

    Popup {
        id: shutdownPopup
        ContrastPopupBackground { popup: shutdownPopup }
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.max(1, Math.min(480, parent.width - 32))
        modal: true
        focus: true
        visible: root.controller && root.controller.shuttingDown
        closePolicy: Popup.NoAutoClose
        contentItem: Label {
            text: qsTr("Closing…\nStopping downloads and saving application state.")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
    }
}
