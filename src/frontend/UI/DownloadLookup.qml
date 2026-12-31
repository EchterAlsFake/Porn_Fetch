import QtQuick

QtObject {
    id: lookup
    required property TextInput field
    required property VideoSelection editor
    required property TitleFormatField titlePattern
    property string kind: field.text.trim() && backend.link_kind ? backend.link_kind(field.text) : "video"
    readonly property var inputErrors: backend.inputErrors || ({})
    readonly property string error: titlePattern.validationError || inputErrors[kind || "video"]
                                    || inputErrors.filters || feedback
    readonly property bool ready: editor.valid && field.text.trim().length > 0 && !backend.busy
    property string feedback
    property bool pending: false
    signal added()

    function edited() {
        // A late completion belongs to the previous input, even if the user retypes it.
        pending = false
        feedback = ""
        for (const key of Object.keys(inputErrors)) {
            if (key !== "template") backend.clear_input_error(key)
        }
    }

    function submit() {
        if (!ready) return false
        const url = field.text.trim()
        feedback = ""
        pending = kind === "model" ? backend.process_model_url(url, titlePattern.text, editor.filters)
                : kind === "playlist" ? backend.process_playlist_url(url, titlePattern.text, editor.filters)
                : backend.process_single_url(url, titlePattern.text, editor.filters)
        return pending
    }

    property Connections edits: Connections {
        target: lookup.field
        function onTextChanged() { lookup.edited() }
    }

    property Connections results: Connections {
        target: backend
        ignoreUnknownSignals: true
        function onLookupFinished(outcome) {
            if (!lookup.pending) return
            lookup.pending = false
            if (outcome === "added") {
                lookup.field.clear()
                lookup.added()
            } else {
                lookup.feedback = outcome === "stopped" ? qsTranslate("DownloadsPage", "Lookup stopped.")
                    : outcome === "empty" ? qsTranslate("DownloadsPage", "No results. Check the link and load filters.")
                    : qsTranslate("DownloadsPage", "Media unavailable. Edit the link or retry.")
            }
        }
    }
}
