import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: notice
    objectName: "accountNotice"
    signal dismissed()
    readonly property color warningColor: Theme.highContrast ? Theme.ink : Theme.dark ? "#f5c46e" : "#805400"
    padding: 8
    implicitHeight: body.implicitHeight + topPadding + bottomPadding
    background: Rectangle {
        color: Theme.surface
        radius: 10
        border.color: notice.warningColor
    }

    contentItem: SmoothScrollView {
        id: scroll
        clip: true
        contentHeight: body.implicitHeight
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: contentHeight > availableHeight ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff

        ColumnLayout {
            id: body
            width: scroll.availableWidth
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    color: notice.warningColor
                    text: qsTr("Your account could be banned")
                    font.bold: true
                    wrapMode: Text.Wrap
                    Accessible.role: Accessible.Heading
                }
                AppButton {
                    objectName: "accountNoticeDismiss"
                    Layout.minimumHeight: 44
                    text: qsTr("Got it")
                    onClicked: notice.dismissed()
                }
            }
            Label {
                Layout.fillWidth: true
                color: Theme.ink
                text: qsTr("Most sites prohibit automated access in their terms of service. A site may suspend or ban your account for using Porn Fetch.")
                wrapMode: Text.Wrap
            }
            Label {
                Layout.fillWidth: true
                color: Theme.ink
                text: qsTr("Site changes can interrupt sign-in and access to personal lists.")
                wrapMode: Text.Wrap
            }
            AppButton {
                objectName: "accountNoticeEmail"
                text: "support@echteralsfake.me"
                flat: true
                Layout.minimumHeight: 44
                palette.buttonText: Theme.ink
                font.underline: true
                onClicked: Qt.openUrlExternally("mailto:" + text)
            }
        }
    }
}
