import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    width: 390
    height: 640
    visible: true
    title: "Hello PySide6 on iOS"
    property int taps: 0
    ColumnLayout {
        anchors.centerIn: parent
        spacing: 20
        Label { text: "Hello Python + Qt!"; font.pixelSize: 24 }
        Button {
            Layout.alignment: Qt.AlignHCenter
            Layout.minimumWidth: 140
            Layout.minimumHeight: 44
            text: taps === 0 ? qsTr("Tap me")
                 : taps === 1 ? qsTr("Tapped once")
                 : qsTr("Tapped %1 times").arg(taps)
            onClicked: taps += 1
        }
    }
}
