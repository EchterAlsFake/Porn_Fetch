import QtQuick
import QtQuick.Controls

TextArea {
    objectName: "updateChangelogText"
    readOnly: true
    selectByMouse: true
    wrapMode: TextEdit.Wrap
    renderType: TextEdit.NativeRendering
    leftPadding: 0
    rightPadding: 0
    topPadding: 0
    bottomPadding: 0
    background: null
    color: Theme.ink
    palette.link: Theme.highContrast ? Theme.accent : Theme.dark ? "#9dc9ff" : "#155eaa"

    function loadNotes(details) {
        const notes = String(details.changelog || "").replace(/^\uFEFF/, "")
        const format = String(details.changelog_format || "").trim().toLowerCase().split(";")[0]
        // Older feeds sometimes omitted the format. Preserve legacy HTML and
        // use Markdown for release notes without an explicit format.
        const html = format === "html" || format === "text/html"
                  || (!format && /^\s*<(?:!doctype|html|body|h[1-6]|p|ul|ol|div|b|strong)\b/i.test(notes))
        clear()
        textFormat = html ? TextEdit.RichText : TextEdit.MarkdownText
        text = notes
        cursorPosition = 0
    }

    onLinkActivated: (link) => {
        if (/^https?:\/\//i.test(link)) Qt.openUrlExternally(link)
    }
}
