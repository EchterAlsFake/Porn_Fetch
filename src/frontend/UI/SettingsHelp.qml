import QtQuick
import QtQuick.Controls

HelpButton {
    flat: true
    contentItem: Label {
        id: glyph
        text: "?"
        color: Theme.muted
        font.pixelSize: 13
        font.weight: Font.DemiBold
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        Accessible.ignored: true
        background: Item {
            Rectangle {
                anchors.centerIn: parent
                width: 18
                height: width
                radius: width / 2
                color: "transparent"
                border.color: glyph.color
            }
        }
    }
}
