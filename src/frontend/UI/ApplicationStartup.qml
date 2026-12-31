import QtQuick

// Both shells use the same order. Only the backend starts asynchronous services.
QtObject {
    id: root
    objectName: "applicationStartup"
    required property var migrationDialog
    required property var setupDialog
    required property var shutdown
    property bool startupContinued: false
    property bool firstSession: false
    readonly property bool onboardingActive: setupDialog.active || migrationDialog.pending || migrationDialog.visible
    readonly property bool blocked: onboardingActive || shutdown.closing
    signal importRequested()

    function begin() {
        if (startupContinued || shutdown.closing || appSettings.smoke_test) return
        if (migrationDialog.pending) {
            if (!migrationDialog.visible) migrationDialog.open()
            return
        }
        if (!setupDialog.begin()) continueStartup()
    }

    function continueStartup() {
        if (startupContinued || shutdown.closing || appSettings.smoke_test
                || migrationDialog.pending || !appSettings.setup_completed) return
        startupContinued = true
        backend.start_configured_services()
        if (!shutdown.closing && appSettings.update_checks)
            backend.check_for_updates_background()
    }

    function shouldShowUpdate(automatic) {
        return !blocked && (!automatic || (appSettings.update_prompts && !firstSession))
    }

    property Connections migrationEvents: Connections {
        target: root.migrationDialog
        function onSaved() { root.begin() }
        function onQuitRequested() { root.shutdown.request() }
    }

    property Connections setupEvents: Connections {
        target: root.setupDialog
        function onFinished() {
            if (root.shutdown.closing || root.startupContinued) return
            root.firstSession = true
            root.continueStartup()
            if (root.startupContinued && root.setupDialog.importAfterSetup)
                root.importRequested()
        }
        function onQuitRequested() { root.shutdown.request() }
    }
}
