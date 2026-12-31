import QtQuick
import QtQuick.Window

Window {
    id: splashWindow
    width: 600
    height: 400
    title: qsTr("PornFetch-Splash")
    // SplashController sizes and positions the window before showing it.
    visible: false
    flags: Qt.SplashScreen | Qt.FramelessWindowHint
    color: "#1e1e1e"
    property string message

    Column {
        anchors.centerIn: parent
        width: Math.max(1, parent.width - 48)
        spacing: 15

        Image {
            source: "qrc:/images/graphics/logo.png"
            width: parent.width
            height: Math.max(0, Math.min(240, splashWindow.height - statusText.implicitHeight - 80))
            anchors.horizontalCenter: parent.horizontalCenter
            fillMode: Image.PreserveAspectFit

            sourceSize.width: width * Screen.devicePixelRatio
            sourceSize.height: height * Screen.devicePixelRatio
        }

        Text {
            id: statusText
            text: splashWindow.message || qsTr("Initializing...")
            color: "#ffffff"
            font.pointSize: 10
            width: parent.width
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            anchors.horizontalCenter: parent.horizontalCenter
        }
    }
}
