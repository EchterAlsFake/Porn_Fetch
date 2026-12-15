import QtQuick
import QtQuick.Dialogs as Dialogs

Dialogs.MessageDialog {
    objectName: "folderMismatchWarning"
    text: qsTr("The selection is outside the folder shown. Choose a different folder and try again.")

    // Qt Quick's fallback picker can show the launch directory while the
    // breadcrumb points at a local folder containing #, ? or a literal %HH.
    function accepts(currentFolder: url, selection: url): bool {
        const folder = currentFolder.toString().replace(/\/+$/, "")
        const target = selection.toString().replace(/\/+$/, "")
        if (!folder.startsWith("file:") || !/%23|%3f|%25[\da-f]{2}/i.test(folder))
            return true
        if (target === folder || target.substring(0, target.lastIndexOf("/")) === folder)
            return true
        open()
        return false
    }
}
