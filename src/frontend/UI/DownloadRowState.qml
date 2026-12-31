import QtQuick

QtObject {
    required property var job
    readonly property bool editable: backend.downloads.is_editable(job.status)
    readonly property bool active: backend.downloads.is_active(job.status)
    readonly property bool canAct: editable || (active && job.status !== "stopping" && job.status !== "finishing")
    readonly property string actionText: active ? qsTranslate("DownloadsPage", "Stop")
        : job.status === "failed" ? qsTranslate("DownloadsPage", "Retry")
        : job.status === "cancelled" ? qsTranslate("DownloadsPage", "Resume")
        : editable ? qsTranslate("DownloadsPage", "Download") : stateText
    readonly property string stateText: {
        switch (job.status) {
        case "pending":
            if (job.preparation === "loading") return qsTranslate("DownloadsPage", "Loading…")
            if (job.preparation === "listed") return qsTranslate("DownloadsPage", "Listed")
            return qsTranslate("DownloadsPage", "Ready")
        case "queued": return qsTranslate("DownloadsPage", "Queued")
        case "waiting": return qsTranslate("DownloadsPage", "Waiting for connection")
        case "downloading": return qsTranslate("DownloadsPage", "Downloading")
        case "remuxing": return qsTranslate("DownloadsPage", "Remuxing")
        case "finishing": return qsTranslate("DownloadsPage", "Finishing")
        case "stopping": return qsTranslate("DownloadsPage", "Stopping")
        case "cancelled": return qsTranslate("DownloadsPage", "Stopped")
        case "failed": return qsTranslate("DownloadsPage", "Failed")
        case "skipped": return qsTranslate("DownloadManagerPage", "Skipped existing file")
        case "completed": return qsTranslate("DownloadsPage", "Completed")
        default: return job.status
        }
    }

    function trigger(cleanup) {
        if (!canAct) return
        if (active) backend.stop_download(job.jobId)
        else backend.download_video(job.jobId, cleanup)
    }
}
