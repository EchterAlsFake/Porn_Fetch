import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import "CreatorFocus.js" as CreatorFocus

Dialog {
    id: root
    objectName: "libraryStorageDialog"
    property var storageBridge: typeof creatorBridge !== "undefined" ? creatorBridge : null
    property Item returnFocusItem
    readonly property bool busy: !!storageBridge && storageBridge.transferBusy
    readonly property bool supported: !!storageBridge && storageBridge.transferSupported
    readonly property real progress: storageBridge && typeof storageBridge.transferProgress === "number" ? storageBridge.transferProgress : -1
    readonly property real fontScale: typeof appSettings !== "undefined" && appSettings ? Math.max(1, appSettings.font_size / 12) : 1
    readonly property bool privateMode: typeof appSettings !== "undefined" && !!appSettings.anonymous_mode
    readonly property bool masked: privateMode && !detailsRevealed
    property bool detailsRevealed: false
    property string migrationAction: ""
    readonly property bool migrationOnly: migrationAction !== ""
    property string awaitingPreview: ""
    property string pendingKind: ""
    property var pendingDetails: ({})
    property bool replacing: false
    property string statusText: ""
    readonly property bool reviewing: pendingKind !== ""
    readonly property bool importing: pendingKind === "import"
    readonly property bool moving: pendingDetails.mode === "move"
    readonly property bool hasRecords: (pendingDetails.existingRecords || pendingDetails.existing || pendingDetails.history || 0) > 0
    property bool completed: false
    readonly property bool canPreview: supported && !busy && !masked && !!oldFolder.text.trim() && !!newFolder.text.trim()
    readonly property int inset: width < 440 ? 16 : 24

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(640, parent ? parent.width - 24 : 640)
    height: Math.min(parent ? parent.height - 24 : 760,
                     Math.max(280, Math.ceil(header.implicitHeight + body.implicitHeight + footer.implicitHeight + topPadding + bottomPadding)))
    horizontalPadding: inset
    verticalPadding: 8
    spacing: 0
    modal: true
    focus: true
    enter: Transition {}
    exit: Transition {}
    closePolicy: Popup.NoAutoClose
    title: replacing ? qsTr("Replace your library?")
        : importing ? qsTr("Review library import")
        : reviewing ? (moving ? qsTr("Review file move") : qsTr("Review new location"))
        : migrationAction === "export" ? qsTr("Export library")
        : migrationAction === "import" ? qsTr("Import library") : qsTr("Move or locate videos")
    background: Rectangle { color: Theme.surface; radius: 12; border.width: 1; border.color: Theme.outline }
    Overlay.modal: Rectangle { color: "#99000000" }
    header: Label {
        text: root.title
        color: Theme.ink
        padding: root.inset
        bottomPadding: 8
        font.pixelSize: (root.parent && root.parent.height < 384 ? 17 : 21) * root.fontScale
        font.bold: true
        wrapMode: Text.Wrap
        Accessible.role: Accessible.Heading
    }

    function restoreFocus() {
        const item = returnFocusItem
        returnFocusItem = null
        Qt.callLater(function() {
            if (root.visible || !item || !item.visible || !item.enabled) return
            const window = item.Window.window
            if (window) window.requestActivate()
            item.forceActiveFocus(Qt.TabFocusReason)
        })
    }
    function presentMigration(action, item) {
        if (visible || busy || importPicker.visible || exportPicker.visible) return
        if (action !== "import" && action !== "export") return
        migrationAction = action
        returnFocusItem = item
        if (!supported) open()
        else if (action === "export") exportPicker.open()
        else importPicker.open()
    }
    function startMigration(filename) {
        if (!migrationOnly || visible || busy || !supported) return
        open()
        if (!filename) {
            statusText = qsTr("Choose an archive on the local filesystem.")
            return
        }
        if (migrationAction === "export") storageBridge.exportLibrary(filename)
        else {
            awaitingPreview = "import"
            storageBridge.previewImport(filename)
        }
    }
    function present(folder, item) {
        if (visible || busy || importPicker.visible || exportPicker.visible) return
        migrationAction = ""
        returnFocusItem = item
        oldFolder.text = folder || ""
        open()
    }
    function previewLocation(mode) {
        if (!canPreview || reviewing || awaitingPreview) return
        statusText = ""
        awaitingPreview = "relocate"
        storageBridge.previewRelocation(oldFolder.text, newFolder.text, mode)
    }
    function resetReview() {
        pendingKind = ""
        pendingDetails = {}
        replacing = false
        awaitingPreview = ""
    }
    function reviewFocus() {
        if (!opened || !reviewing) return
        form.contentItem.contentY = 0
        confirmCancel.forceActiveFocus(Qt.TabFocusReason)
    }
    function dismiss() {
        if (busy) return
        if (replacing) {
            replacing = false
            reviewFocus()
        } else if (reviewing && !importing) {
            const item = moving ? moveButton : locateButton
            storageBridge.cancelTransfer()
            resetReview()
            Qt.callLater(function() { if (root.opened) item.forceActiveFocus(Qt.TabFocusReason) })
        } else close()
    }
    function applyReview() {
        if (!reviewing || busy) return
        const mode = importing ? (replacing ? "replace" : "merge") : ""
        resetReview()
        storageBridge.confirmTransfer(mode)
    }
    function handleKey(event, released) {
        if (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown) {
            const flick = form.contentItem
            const offset = (event.key === Qt.Key_PageDown ? 1 : -1) * flick.height * 0.85
            if (!released) flick.contentY = Math.max(0, Math.min(flick.contentHeight - flick.height, flick.contentY + offset))
            event.accepted = true
            return true
        }
        if (event.key !== Qt.Key_Escape && event.key !== Qt.Key_Back) return false
        event.accepted = true
        if (released && !event.isAutoRepeat) dismiss()
        return true
    }
    onPrivateModeChanged: detailsRevealed = false
    onBusyChanged: if (busy && opened) form.contentItem.contentY = 0
    onOpened: {
        form.contentItem.contentY = 0
        if (supported && !migrationOnly) (masked ? revealButton : oldFolder).forceActiveFocus(Qt.TabFocusReason)
        else closeButton.forceActiveFocus(Qt.TabFocusReason)
    }
    onClosed: {
        if (storageBridge && (reviewing || awaitingPreview)) storageBridge.cancelTransfer()
        resetReview()
        detailsRevealed = false
        oldFolder.text = ""
        newFolder.text = ""
        completed = false
        statusText = ""
        folderPicker.field = null
        restoreFocus()
    }
    Connections {
        target: root.storageBridge
        function onTransferPreview(kind, details) {
            if (!root.opened || !root.awaitingPreview || root.awaitingPreview !== kind) return
            root.awaitingPreview = ""
            root.pendingDetails = details
            root.pendingKind = kind
            Qt.callLater(root.reviewFocus)
        }
        function onTransferFinished(message) {
            if (!root.opened || root.reviewing) return
            root.awaitingPreview = ""
            root.completed = root.progress === 1
            root.statusText = message
            Qt.callLater(function() {
                if (!root.opened || root.reviewing) return
                form.contentItem.contentY = 0
                closeButton.forceActiveFocus(Qt.TabFocusReason)
            })
        }
    }
    LocalFolderDialog {
        id: folderPicker
        property Item field
        title: qsTr("Choose a video folder")
        onFolderChosen: function(folder) {
            if (!field || !root.opened || root.masked) return
            field.text = appSettings.local_path_from_url(folder)
            field.forceActiveFocus(Qt.TabFocusReason)
        }
        onRejected: if (field) field.forceActiveFocus(Qt.TabFocusReason)
    }
    LocalFileDialog {
        id: exportPicker
        objectName: "storageExportPicker"
        parentWindow: root.parent ? root.parent.Window.window : null
        fileMode: Dialogs.FileDialog.SaveFile
        options: Dialogs.FileDialog.DontConfirmOverwrite
        title: qsTr("Export private library archive")
        nameFilters: [qsTr("Porn Fetch library (*.zip)")]
        defaultSuffix: "zip"
        onFileChosen: function(file) { root.startMigration(appSettings.local_path_from_url(file)) }
        onRejected: root.restoreFocus()
    }
    LocalFileDialog {
        id: importPicker
        objectName: "storageImportPicker"
        parentWindow: root.parent ? root.parent.Window.window : null
        fileMode: Dialogs.FileDialog.OpenFile
        title: qsTr("Import PocketBase library")
        nameFilters: [qsTr("Porn Fetch library (*.zip)")]
        onFileChosen: function(file) { root.startMigration(appSettings.local_path_from_url(file)) }
        onRejected: root.restoreFocus()
    }

    component CopyLabel: Label {
        Layout.fillWidth: true
        font.pixelSize: 14 * root.fontScale
        textFormat: Text.PlainText
        color: font.bold ? Theme.ink : Theme.muted
        wrapMode: Text.Wrap
    }
    component PathField: AppTextField {
        Layout.fillWidth: true
        Layout.minimumHeight: 48
        font.pixelSize: 14 * root.fontScale
        color: Theme.ink
        echoMode: root.masked ? TextInput.Password : TextInput.Normal
        readOnly: root.masked
        inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
        selectByMouse: true
        onTextChanged: if (root.opened && !root.busy && !root.completed) root.statusText = ""
    }
    component BrowseButton: CreatorButton {
        required property Item field
        text: qsTr("Browse…")
        enabled: !root.masked
        onClicked: { folderPicker.field = field; folderPicker.open() }
    }
    component Summary: ColumnLayout {
        required property string heading
        required property string value
        Layout.fillWidth: true
        spacing: 4
        CopyLabel { text: parent.heading; font.bold: true }
        CopyLabel { text: parent.value; color: Theme.ink }
    }
    contentItem: FormScrollView {
        id: form
        ScrollBar.vertical.visible: form.contentHeight > form.availableHeight
        Keys.priority: Keys.AfterItem
        Keys.onReleased: function(event) { root.handleKey(event, true) }
        Keys.onPressed: function(event) {
            if (root.handleKey(event, false)) return
            if (event.key !== Qt.Key_Up && event.key !== Qt.Key_Down) return
            const item = root.parent.Window.window.activeFocusItem
            if (item && item !== form) { CreatorFocus.move(item, event.key === Qt.Key_Down); event.accepted = true }
        }
        ColumnLayout {
            id: body
            width: form.availableWidth
            spacing: 16
            CopyLabel {
                visible: !root.supported
                text: qsTr("Moving files and transferring a library require the desktop app and local folders.")
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: !root.reviewing && (root.busy || !!root.statusText)
                spacing: 10
                CopyLabel {
                    objectName: "storageProgressLabel"
                    font.bold: true
                    text: (root.statusText && !root.completed ? qsTr("Storage operation stopped")
                        : root.storageBridge && root.storageBridge.transferStage ? root.storageBridge.transferStage : qsTr("Working…"))
                        + (root.busy && !root.statusText && root.progress >= 0 ? " " + Math.round(root.progress * 100) + "%" : "")
                }
                ProgressBar {
                    objectName: "storageProgressBar"
                    visible: root.busy && !root.statusText
                    Layout.fillWidth: true
                    from: 0; to: 1
                    value: Math.max(0, root.progress)
                    indeterminate: root.busy && root.progress < 0
                    Accessible.name: qsTr("Library storage progress")
                }
                CopyLabel {
                    objectName: "storageStatus"
                    visible: !!root.statusText
                    text: !visible ? "" : root.masked ? qsTr("Operation details hidden in anonymous mode.") : root.statusText
                    color: Theme.ink
                    Accessible.role: Accessible.AlertMessage
                }
            }
            CreatorButton {
                id: revealButton
                objectName: "storageReveal"
                visible: root.privateMode && root.supported && !root.busy && (!root.migrationOnly || !!root.statusText)
                Layout.maximumWidth: body.width
                text: root.detailsRevealed ? qsTr("Hide details") : qsTr("Reveal details")
                onClicked: root.detailsRevealed = !root.detailsRevealed
            }
            ColumnLayout {
                objectName: "storageRelocationSection"
                Layout.fillWidth: true
                spacing: 10
                visible: root.supported && !root.migrationOnly && !root.reviewing && !root.completed && !root.busy
                CopyLabel {
                    text: qsTr("Stop scans and pause downloads first. Keep filenames and subfolders unchanged.")
                }
                CopyLabel { text: qsTr("Old folder"); font.bold: true; Layout.topMargin: 6 }
                GridLayout {
                    Layout.fillWidth: true; columns: body.width < 380 * root.fontScale ? 1 : 2
                    columnSpacing: 10; rowSpacing: 6
                    PathField { id: oldFolder; objectName: "storageOldFolder"; Accessible.name: qsTr("Old video folder") }
                    BrowseButton { field: oldFolder; Accessible.name: qsTr("Choose old folder") }
                }
                CopyLabel { text: qsTr("New folder"); font.bold: true; Layout.topMargin: 6 }
                GridLayout {
                    Layout.fillWidth: true; columns: body.width < 380 * root.fontScale ? 1 : 2
                    columnSpacing: 10; rowSpacing: 6
                    PathField { id: newFolder; objectName: "storageNewFolder"; Accessible.name: qsTr("New video folder") }
                    BrowseButton { field: newFolder; Accessible.name: qsTr("Choose new folder") }
                }
                CopyLabel {
                    Layout.topMargin: 6
                    text: qsTr("Changes apply to all subscriptions and download history under the old folder. Paused downloads keep their paths.")
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsDivider }
                CopyLabel { text: qsTr("Move files from the old folder or locate files you already moved. Review the changes before applying them.") }
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    CreatorButton {
                        id: moveButton
                        objectName: "storageMoveButton"
                        width: Math.min(implicitWidth, parent.width)
                        text: qsTr("Move files…"); enabled: root.canPreview
                        onClicked: root.previewLocation("move")
                    }
                    CreatorButton {
                        id: locateButton
                        objectName: "storageLocateButton"
                        width: Math.min(implicitWidth, parent.width)
                        text: qsTr("Locate moved files…"); enabled: root.canPreview
                        onClicked: root.previewLocation("locate")
                    }
                }
            }
            CopyLabel {
                objectName: "storageMigrationSection"
                visible: root.migrationOnly && root.supported && !root.reviewing && (root.busy || root.completed)
                text: root.migrationAction === "export"
                    ? qsTr("Keep the archive private. It includes a database backup and your history, without video files.")
                    : qsTr("The archive contains library records. Your local video files stay in place.")
            }
            ColumnLayout {
                objectName: "storageConfirmation"
                Layout.fillWidth: true
                visible: root.reviewing
                spacing: 16
                CopyLabel {
                    objectName: "storageReplaceWarning"
                    visible: root.replacing
                    font.bold: true
                    text: qsTr("Replace removes all %1 local records, including subscriptions, download history and saved progress. Only records in the archive will remain. Video files stay on disk.").arg(root.pendingDetails.existingRecords || 0)
                }
                Summary {
                    visible: root.importing
                    heading: qsTr("In the archive")
                    value: qsTr("Subscriptions (%1) · Creator videos (%2) · History records (%3)")
                        .arg(root.pendingDetails.subscriptions || 0).arg(root.pendingDetails.videos || 0).arg(root.pendingDetails.incomingHistory || 0)
                }
                Summary {
                    visible: root.importing && root.hasRecords
                    heading: qsTr("On this device")
                    value: qsTr("Subscriptions (%1) · Creator videos (%2) · History records (%3)")
                        .arg(root.pendingDetails.existing || 0).arg(root.pendingDetails.existingVideos || 0).arg(root.pendingDetails.history || 0)
                }
                Summary {
                    visible: !root.importing
                    heading: qsTr("Old folder")
                    value: root.masked ? qsTr("Hidden") : root.pendingDetails.old || ""
                }
                Summary {
                    visible: !root.importing
                    heading: qsTr("New folder")
                    value: root.masked ? qsTr("Hidden") : root.pendingDetails.new || ""
                }
                CopyLabel {
                    visible: !root.importing
                    text: qsTr("Completed videos (%1) · Subscription destinations (%2)")
                        .arg(root.pendingDetails.videos || 0).arg(root.pendingDetails.folders || 0)
                    font.bold: true
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsDivider }
                CopyLabel {
                    objectName: "storageReviewEffect"
                    visible: !root.replacing
                    color: Theme.ink
                    text: root.importing
                            ? (root.hasRecords ? qsTr("Merge adds records while keeping local preferences and partial downloads. New subscriptions start with automatic scans and downloads off.")
                                                : qsTr("New subscriptions start with automatic scans and downloads off."))
                            : root.moving ? qsTr("Copies videos and their saved artwork and metadata, verifies each copy, then removes the originals. Existing files are never overwritten.")
                                          : qsTr("Checks the new location and updates saved paths. No files will be moved or deleted.")
                }
                CopyLabel {
                    objectName: "storageDefaultWarning"
                    visible: !!root.pendingDetails.changesDefault
                    text: qsTr("This also changes your default download folder.")
                    font.bold: true
                }
                CopyLabel {
                    objectName: "storageMissingWarning"
                    visible: root.pendingDetails.missing > 0
                    text: qsTr("Missing files (%1) will be marked for retry. Use Download all videos later to fetch them again.").arg(root.pendingDetails.missing || 0)
                    font.bold: true
                }
                CopyLabel { text: qsTr("A safety backup of the database will be saved before any changes.") }
                CreatorButton {
                    objectName: "storageConfirmReplace"
                    visible: root.importing && root.hasRecords && !root.replacing
                    Layout.maximumWidth: body.width
                    flat: true
                    text: qsTr("Replace instead…")
                    onClicked: {
                        root.replacing = true
                        root.reviewFocus()
                    }
                }
            }
        }
    }
    footer: Item {
        Keys.onPressed: function(event) { root.handleKey(event, false) }
        Keys.onReleased: function(event) { root.handleKey(event, true) }
        implicitHeight: actions.implicitHeight + root.inset + 8
        Row {
            id: actions
            anchors.top: parent.top
            anchors.topMargin: 8
            anchors.right: parent.right
            anchors.rightMargin: root.inset
            readonly property real available: Math.max(0, parent.width - 2 * root.inset)
            spacing: 10
            CreatorButton {
                id: closeButton
                objectName: "storageCloseButton"
                visible: !root.reviewing
                text: qsTr("Close")
                enabled: !root.busy
                onClicked: root.close()
            }
            CreatorButton {
                id: confirmCancel
                objectName: "storageConfirmCancel"
                visible: root.reviewing
                text: root.replacing ? qsTr("Back") : qsTr("Cancel")
                width: Math.min(implicitWidth, actions.available * 0.42)
                anchors.verticalCenter: parent.verticalCenter
                onClicked: root.dismiss()
            }
            CreatorButton {
                objectName: root.importing ? (root.replacing ? "storageApplyReplace" : "storageConfirmMerge") : "storageConfirmRelocate"
                visible: root.reviewing
                enabled: !root.busy
                width: Math.max(0, Math.min(implicitWidth, actions.available - actions.spacing - confirmCancel.width))
                anchors.verticalCenter: parent.verticalCenter
                highlighted: true
                text: root.replacing ? qsTr("Replace library")
                    : root.importing ? (root.hasRecords ? qsTr("Merge") : qsTr("Import"))
                    : root.moving ? (root.pendingDetails.missing > 0 ? qsTr("Move available files") : qsTr("Move files"))
                                  : qsTr("Update paths")
                onClicked: root.applyReview()
            }
        }
    }
}
