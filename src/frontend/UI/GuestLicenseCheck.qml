import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    // The window owns the automatic offer. Settings always keeps the manual action.
    property bool automatic: false
    property bool presentationBlocked: false
    property bool managingLicense: false
    property int offered: 0
    property bool reviewing: false
    property bool submitted: false
    readonly property bool available: typeof bridge !== "undefined" && bridge && bridge.canCheckAsGuest === true
    readonly property string result: (typeof bridge !== "undefined" && bridge && bridge.guestCheckState) || ""
    readonly property int urgency: !available ? 0 : bridge.isValid ? 1 : 2
    readonly property bool pending: automatic && urgency > offered && !bridge.busy && !presentationBlocked
    readonly property string explanation: !available ? "" :
        (bridge.isValid && bridge.permitExpiresAt
            ? qsTr("Premium works offline until %1.").arg(bridge.permitExpiresAt)
            : qsTr("Premium needs online verification."))
        + "\n\n" + qsTr("A guest check connects directly once without changing your settings.")
    readonly property real scaleFactor: appSettings.font_size / 12
    Layout.fillWidth: true
    spacing: 8
    visible: !automatic && (available || result !== "")

    function offerIfNeeded() {
        if (!pending) return
        // A refresh every minute must not reopen an offer the user dismissed.
        // Losing offline access merits one more offer during the same outage.
        offered = urgency
        if (managingLicense || consent.visible) return
        reviewing = false
        submitted = false
        consent.open()
    }

    Component.onCompleted: Qt.callLater(offerIfNeeded)
    onPendingChanged: if (pending) Qt.callLater(offerIfNeeded)
    onUrgencyChanged: if (!urgency) offered = 0
    onAvailableChanged: if (!available && !submitted && consent.visible) consent.reject()
    onResultChanged: if (submitted && result === "" && consent.visible) consent.close()

    component Action: AppButton {
        id: action
        Layout.fillWidth: true
        Layout.minimumHeight: Theme.carMode ? 64 : 48
        topInset: 0
        bottomInset: 0
        leftPadding: 10
        rightPadding: 10
        verticalPadding: 10
        contentItem: Label {
            text: action.text
            font.pixelSize: 14 * root.scaleFactor
            font.weight: Font.DemiBold
            color: !action.enabled ? Theme.disabledInk : action.highlighted ? Theme.surface : Theme.ink
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            wrapMode: Text.Wrap
        }
        background: Rectangle {
            radius: 12
            color: !action.enabled ? Qt.alpha(Theme.ink, 0.10)
                   : action.highlighted ? (action.down ? Qt.alpha(Theme.ink, 0.84) : Theme.ink)
                   : action.down ? Qt.alpha(Theme.ink, 0.3)
                   : action.hovered ? Qt.alpha(Theme.ink, 0.12) : "transparent"
            border.width: action.activeFocus ? 2 : 1
            border.color: action.activeFocus ? Theme.accent : Theme.outline
        }
    }

    Label {
        id: feedback
        objectName: root.automatic ? "" : "guestCheckResult"
        Layout.fillWidth: true
        visible: text.length > 0
        text: root.result === "checking" ? qsTr("Checking Premium directly…")
              : root.result === "verified" ? qsTr("Premium verified. The guest session has ended.")
              : root.result === "failed" ? qsTr("No new signed permit. Try again later.") : ""
        color: Theme.ink
        wrapMode: Text.Wrap
        font.pixelSize: 14 * root.scaleFactor
        Accessible.name: text
    }
    Action {
        id: launch
        objectName: root.automatic ? "" : "guestCheckButton"
        text: qsTr("Try a guest check…")
        visible: root.available && root.result !== "checking"
        enabled: root.available && !bridge.busy
        onClicked: {
            root.reviewing = true
            consent.open()
        }
    }

    Dialog {
        id: consent
        objectName: root.automatic ? "guestLicensePrompt" : "guestConsent"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(460, parent ? parent.width - 32 : 460)
        height: Math.min(implicitHeight, parent ? parent.height - 32 : implicitHeight)
        spacing: 0
        padding: parent && (parent.width < 360 || parent.height < 400) ? 16 : 20
        modal: true
        focus: true
        // A double tap on the offer or the last page must not authorize the request.
        Timer { id: reviewTransition; interval: Qt.styleHints.mouseDoubleClickInterval }
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onOpened: {
            scroll.contentItem.contentY = 0
            cancel.forceActiveFocus()
        }
        onClosed: {
            root.submitted = false
            if (launch.visible) launch.forceActiveFocus()
        }
        background: Rectangle {
            radius: 20
            color: Theme.surface
            border.color: Theme.settingsDivider
        }
        ContrastPopupBackground { popup: consent }
        contentItem: ColumnLayout {
            spacing: 16
            ScrollView {
                id: scroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 0
                Layout.preferredHeight: Math.ceil(details.implicitHeight)
                clip: true
                contentWidth: availableWidth
                rightPadding: 8
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical: ScrollBar {
                    parent: scroll
                    anchors.top: parent.top
                    anchors.bottom: parent.bottom
                    anchors.right: parent.right
                    width: 4
                    padding: 0
                    visible: size < 0.999
                    contentItem: Rectangle { radius: 2; color: Theme.outline }
                }
                ColumnLayout {
                    id: details
                    width: scroll.availableWidth
                    spacing: 12
                    Label {
                        Layout.fillWidth: true
                        objectName: "guestHeading"
                        text: root.submitted ? qsTr("Guest check") : root.reviewing
                              ? qsTr("Connect directly once?") : qsTr("Can’t reach the license server")
                        color: Theme.ink
                        font.pixelSize: 20 * root.scaleFactor
                        font.weight: Font.DemiBold
                        wrapMode: Text.Wrap
                        Accessible.role: Accessible.Heading
                    }
                    Label {
                        Layout.fillWidth: true
                        objectName: "guestDetails"
                        text: root.submitted ? feedback.text : !root.available ? ""
                              : root.reviewing ? bridge.guestNotice : root.explanation
                        textFormat: Text.PlainText
                        color: Theme.ink
                        font.pixelSize: 15 * root.scaleFactor
                        wrapMode: Text.Wrap
                        lineHeight: 1.15
                    }
                }
            }
            GridLayout {
                Layout.fillWidth: true
                Layout.fillHeight: false
                columnSpacing: 12
                rowSpacing: 8
                // Changing the action label must never change the reading area.
                columns: root.submitted || width < 284 * root.scaleFactor ? 1 : 2
                uniformCellWidths: true
                Action {
                    id: cancel
                    Layout.fillHeight: true
                    objectName: "cancelGuestCheck"
                    text: root.submitted ? qsTr("Close") : root.reviewing ? qsTr("Cancel") : qsTr("Not now")
                    onClicked: consent.reject()
                }
                Action {
                    id: confirm
                    Layout.fillHeight: true
                    objectName: "confirmGuestCheck"
                    readonly property bool more: scroll.contentItem.contentY + scroll.availableHeight < details.height - 1
                    text: more ? qsTr("Read more") : root.reviewing ? qsTr("Verify once") : qsTr("Review details")
                    highlighted: true
                    visible: !root.submitted
                    enabled: launch.enabled && !reviewTransition.running
                    onClicked: {
                        if (more) {
                            scroll.contentItem.contentY = Math.min(details.height - scroll.availableHeight,
                                                                   scroll.contentItem.contentY + 0.9 * scroll.availableHeight)
                            if (root.reviewing && !more) reviewTransition.restart()
                            return
                        }
                        if (!root.reviewing) {
                            reviewTransition.restart()
                            root.reviewing = true
                            scroll.contentItem.contentY = 0
                            cancel.forceActiveFocus()
                            return
                        }
                        if (root.automatic) {
                            root.submitted = true
                            scroll.contentItem.contentY = 0
                            cancel.forceActiveFocus()
                        } else {
                            consent.accept()
                        }
                        bridge.verifyAsGuest(true)
                    }
                }
            }
        }
    }
}
