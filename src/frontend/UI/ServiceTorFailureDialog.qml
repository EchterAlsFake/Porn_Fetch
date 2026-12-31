import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollableMessageDialog {
    id: root
    objectName: "serviceTorFailureDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(parent.width - 32, 540)
    height: Math.min(parent.height - 32, implicitHeight)
    z: 200
    modal: true
    title: qsTr("Porn Fetch over Tor")
    property bool presentationBlocked: false
    property bool pendingNotice: false
    function clearNotice() {
        pendingNotice = false
        close()
        message = ""
    }
    // Give the scroll view a layout pass before displaying a startup notice.
    Timer {
        interval: 1
        running: root.pendingNotice && !root.presentationBlocked && appSettings.service_transport !== "direct"
        onTriggered: {
            root.measureText()
            root.pendingNotice = false
            root.open()
        }
    }

    Connections {
        target: torStatus
        function onNoticeCleared() { root.clearNotice() }
        function onFailure(message) {
            if (appSettings.service_transport !== "direct") {
                root.message = message
                root.pendingNotice = true
            }
        }
    }
    Connections {
        target: appSettings
        function onServiceTransportChanged() {
            torStatus.resetFailureNotice()
            root.clearNotice()
        }
    }
    footer: ColumnLayout {
        spacing: 8
        AppButton {
            Layout.fillWidth: true
            objectName: "disableServiceTorButton"
            text: qsTr("Turn off Tor for Porn Fetch")
            onClicked: { appSettings.service_transport = "direct"; root.close() }
        }
        AppButton {
            Layout.fillWidth: true
            text: qsTr("Keep Tor enabled")
            onClicked: root.close()
        }
    }
}
