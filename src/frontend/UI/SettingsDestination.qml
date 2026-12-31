import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl
import QtQuick.Layouts

ItemDelegate {
    id: control
    property string detail: ""
    property url detailIcon: ""
    property color detailIconColor: Theme.muted
    property string initials: ""
    property bool showArrow: false
    property bool divider: false

    Layout.fillWidth: true
    Layout.minimumWidth: 0
    leftPadding: 14
    rightPadding: 14
    topPadding: 9
    bottomPadding: 9
    implicitHeight: Math.max(Theme.carMode ? 64 : 48, contentItem.implicitHeight + topPadding + bottomPadding)
    Accessible.name: text
    Accessible.description: detail
    Accessible.selected: highlighted

    background: Rectangle {
        radius: 8
        color: control.pressed || control.highlighted
               ? Qt.alpha(Theme.accent, 0.18)
               : control.hovered ? Qt.alpha(Theme.accent, 0.08) : "transparent"
        border.width: control.visualFocus || (control.highlighted && Theme.highContrast) ? 2 : 0
        border.color: Theme.ink
        Rectangle {
            visible: control.divider
            anchors.bottom: parent.bottom
            anchors.left: parent.left
            anchors.leftMargin: 48
            anchors.right: parent.right
            height: 1
            color: Theme.settingsDivider
        }
    }
    contentItem: RowLayout {
        spacing: 14
        Rectangle {
            visible: control.initials !== ""
            Layout.preferredWidth: 32; Layout.preferredHeight: 32
            radius: 8
            color: Qt.alpha(Theme.accent, control.highlighted ? 0.26 : 0.12)
            Label {
                anchors.centerIn: parent
                text: control.initials; color: Theme.ink
                font.pixelSize: 13; font.weight: Font.DemiBold
                Accessible.ignored: true
            }
        }
        IconImage {
            visible: !control.initials
            Layout.preferredWidth: 20
            Layout.preferredHeight: 20
            source: control.icon.source
            color: control.highlighted ? Theme.ink : Theme.muted
            Accessible.ignored: true
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 2
            Label {
                Layout.fillWidth: true
                text: control.text
                font.weight: control.highlighted || control.detail ? Font.DemiBold : Font.Normal
                color: Theme.ink
                wrapMode: Text.WordWrap
                Accessible.ignored: true
            }
            RowLayout {
                Layout.fillWidth: true
                visible: control.detail !== ""
                spacing: 5
                IconImage {
                    visible: source.toString() !== ""
                    source: control.detailIcon
                    color: control.detailIconColor
                    Layout.preferredWidth: detailLabel.font.pixelSize + 1
                    Layout.preferredHeight: Layout.preferredWidth
                    Accessible.ignored: true
                }
                Label {
                    id: detailLabel
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    text: control.detail
                    textFormat: Text.PlainText
                    color: Theme.muted
                    font.pixelSize: Math.round(13 * appSettings.font_size / 12)
                    wrapMode: Text.WordWrap
                    Accessible.ignored: true
                }
            }
        }
        Label {
            visible: control.showArrow
            text: control.mirrored ? "‹" : "›"
            font.pixelSize: 22
            color: Theme.muted
            Accessible.ignored: true
        }
    }
}
