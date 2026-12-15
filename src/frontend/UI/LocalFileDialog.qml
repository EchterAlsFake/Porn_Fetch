import QtQuick
import QtQuick.Dialogs as Dialogs

Dialogs.FileDialog {
    id: picker
    signal fileChosen(url file)

    onAccepted: {
        if (mismatch.accepts(currentFolder, selectedFile))
            fileChosen(selectedFile)
    }

    readonly property PickerWarning mismatch: PickerWarning {
        parentWindow: picker.parentWindow
        title: picker.title
    }
}
