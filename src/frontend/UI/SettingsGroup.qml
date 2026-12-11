import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: group
    required property string heading
    property string description: ""
    property int inset: 14
    property int rowSpacing: 6
    default property alias controls: rows.data

    Layout.alignment: Qt.AlignTop
    Layout.fillWidth: true
    spacing: 7

    Label {
        Layout.fillWidth: true
        text: group.heading
        font.pixelSize: Math.round(16 * appSettings.font_size / 12)
        font.weight: Font.DemiBold
        color: Theme.ink
        wrapMode: Text.Wrap
        Accessible.role: Accessible.Heading
    }

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: rows.implicitHeight + 2 * group.inset
        radius: 12
        color: Theme.surface
        border.color: Theme.settingsDivider
        ColumnLayout {
            id: rows
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: group.inset
            spacing: group.rowSpacing
            Label {
                Layout.fillWidth: true
                visible: text.length > 0
                text: group.description
                font.pixelSize: Math.round(14 * appSettings.font_size / 12)
                color: Theme.muted
                wrapMode: Text.Wrap
            }
        }
    }
}
