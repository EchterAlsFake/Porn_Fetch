import QtQuick
import QtQuick.Dialogs as Dialogs

Dialogs.FolderDialog {
    id: picker
    signal folderChosen(url folder)

    onAccepted: submitFolder(selectedFolder)
    function submitFolder(selection: url) {
        const target = selection.toString() ? selection : currentFolder
        if (mismatch.accepts(currentFolder, target))
            folderChosen(target)
    }

    readonly property PickerWarning mismatch: PickerWarning {
        parentWindow: picker.parentWindow
        title: picker.title
    }
}
