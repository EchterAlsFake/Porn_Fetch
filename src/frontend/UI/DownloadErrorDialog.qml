import QtQuick

ScrollableMessageDialog {
    id: dialog
    title: qsTranslate("DownloadsPage", "Download failed")
    modal: true

    function showFor(jobId) {
        message = backend.download_error_details(jobId)
        open()
    }

    Connections {
        target: appSettings
        function onAnonymousModeChanged() {
            if (appSettings.anonymous_mode) {
                dialog.message = ""
                dialog.close()
            }
        }
    }
}
