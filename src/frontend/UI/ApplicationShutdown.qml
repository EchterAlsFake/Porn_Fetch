import QtQuick

QtObject {
    id: root
    required property var targetWindow
    required property var backendController
    property bool active: true
    property bool safeToClose: false
    property bool requested: false
    readonly property bool closing: requested || backendController.shuttingDown === true

    function request() {
        if (!active || closing || safeToClose) return
        requested = true
        backendController.initiate_shutdown()
    }

    property Connections closeConnection: Connections {
        target: root.targetWindow
        enabled: root.active
        function onClosing(closeEvent) {
            if (!root.safeToClose) {
                closeEvent.accepted = false
                root.request()
            }
        }
    }
    property Connections completionConnection: Connections {
        target: root.backendController
        enabled: root.active
        function onShutdown_complete() {
            if (root.safeToClose) return
            root.safeToClose = true
            root.targetWindow.close()
        }
    }
}
