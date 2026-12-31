import QtQuick
import QtQuick.Controls

ToolButton {
    id: control
    required property bool expanded
    implicitWidth: 48
    implicitHeight: 48
    Accessible.name: expanded ? qsTranslate("AndroidDownloadsPage", "Hide details")
                              : qsTranslate("AndroidDownloadsPage", "Show details")
    contentItem: Item {
        // Geometry avoids depending on the device font's symbol coverage.
        Item {
            anchors.centerIn: parent
            width: 14
            height: 14
            rotation: control.expanded ? 180 : 0
            Rectangle { x: 1; y: 5; width: 9; height: 2; radius: 1; rotation: 45; color: Theme.ink }
            Rectangle { x: 6; y: 5; width: 9; height: 2; radius: 1; rotation: -45; color: Theme.ink }
        }
    }
}
