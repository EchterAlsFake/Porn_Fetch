import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    readonly property real fontScale: typeof appSettings !== "undefined" && appSettings ? Math.max(1, appSettings.font_size / 12) : 1
    objectName: "creatorSubscriptionDialog"
    property var preview
    property bool revealed: false
    readonly property bool privateMode: typeof appSettings !== "undefined" && !!appSettings.anonymous_mode
    readonly property bool masked: privateMode && !revealed
    signal websitesRequested()
    property string editingId: ""
    property var returnFocusItem
    readonly property var qualityValues: preview.qualityValues
    readonly property int privateHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
    property bool submitting: false
    property string errorText: ""
    property Item errorField: null
    signal backgroundSaveFailed()
    onPrivateModeChanged: revealed = false
    function fail(field, message) {
        errorField = field
        errorText = message
        field.forceActiveFocus(Qt.TabFocusReason)
    }
    component FieldError: Label {
        required property Item field
        visible: root.errorField === field && !!root.errorText
        objectName: visible ? "creatorValidationError" : ""
        Layout.fillWidth: true
        textFormat: Text.PlainText
        text: visible ? root.errorText : ""
        wrapMode: Text.Wrap
        color: Theme.ink
        font.bold: true
        Accessible.role: Accessible.AlertMessage
        onTextChanged: function(value) { if (value) Accessible.announce(value, Accessible.Polite) }
    }
    readonly property string detectedProvider: {
        if (preview && !preview.isPreview) return preview.providerForUrl(urlField.text.trim())
        var match = urlField.text.trim().match(/^https?:\/\/(?:[a-z0-9-]+\.)*(pornhub\.com|bellesa\.co|redgifs\.com|tube8\.com|pornhat\.com|porndoe\.com|eporner\.com|xvideos\d*\.com|xnxx\d*\.com|xhamster\d*\.com|spankbang\.com|youporn\.com|porn\.com|youjizz\.com|thumbzilla\.com|redtube\.com|porntrex\.com|tnaflix\.com|empflix\.com)\/.+/i)
        return match ? match[1].replace(/\.(com|co)$/, "") : ""
    }
    signal saved()
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(540, parent ? parent.width - 24 : 540)
    height: Math.min(690, parent ? parent.height - 24 : 690)
    enter: Transition {}
    exit: Transition {}
    modal: true
    focus: true
    title: editingId ? qsTr("Subscription settings") : qsTr("Add a subscription")
    background: Rectangle { color: Theme.surface; radius: 12; border.width: 1; border.color: Theme.outline }
    Overlay.modal: Rectangle { color: "#99000000" }
    header: Label { text: root.title; color: Theme.ink; font.pixelSize: 22 * root.fontScale; font.bold: true; padding: 20; wrapMode: Text.WordWrap }
    closePolicy: Popup.CloseOnEscape
    function present(id, focusItem) {
        if (opened || preview.saving || preview.transferBusy || (id && !preview.source(id))) return
        revealed = false
        submitting = false
        editingId = id || ""; returnFocusItem = focusItem; errorText = ""
        var s = id ? preview.source(id) : null
        urlField.text = s ? s.url : ""; nameField.text = s ? s.name : ""
        startup.checked = s ? s.startup : true; automatic.checked = s ? s.automatic : false
        folder.text = s ? s.folder : preview.defaultFolder
        quality.currentIndex = Math.max(0, qualityValues.indexOf(s ? s.quality.replace(/p$/, "") : preview.defaultQuality))
        kind.currentIndex = s && preview.isPreview ? Math.max(0, kind.model.indexOf(s.kind)) : 0
        open()
    }
    function save() {
        if (!opened || submitting || preview.saving || preview.transferBusy) return
        if (!detectedProvider) return fail(urlField, qsTr("Enter a full profile or collection URL from a supported provider."))
        if (!nameField.text.trim()) return fail(nameField, qsTr("Give this subscription a name."))
        if (!folder.text.trim()) return fail(folder, qsTr("Enter a destination for these videos."))
        if (preview.isPreview && preview.sources.some(s => s.id !== editingId && s.url.replace(/\/$/, "") === urlField.text.trim().replace(/\/$/, "")))
            return fail(urlField, qsTr("That URL is already in your subscriptions."))
        errorText = ""
        submitting = !preview.isPreview
        preview.save(editingId, {url: urlField.text.trim(), name: nameField.text.trim(), provider: detectedProvider,
            kind: kind.currentText, startup: startup.checked, automatic: automatic.checked,
            quality: qualityValues[quality.currentIndex], folder: folder.text.trim()})
        if (preview.isPreview) { close(); saved() }
    }
    Connections {
        target: root.preview
        ignoreUnknownSignals: true
        function onSaveFinished(id, error) {
            if (!root.submitting) return
            root.submitting = false
            if (!root.opened) {
                if (error) root.backgroundSaveFailed()
                return
            }
            if (error) root.fail(root.editingId ? nameField : urlField, root.masked
                ? qsTr("Could not save. Reveal details to review the subscription.") : error)
            else { root.close(); root.saved() }
        }
    }
    onOpened: {
        formScroll.contentItem.contentY = 0
        if (masked && editingId) revealButton.forceActiveFocus(Qt.TabFocusReason)
        else urlField.forceActiveFocus(Qt.TabFocusReason)
    }
    onClosed: {
        revealed = false
        urlField.text = ""
        nameField.text = ""
        folder.text = ""
        errorText = ""
        errorField = null
        if (returnFocusItem && returnFocusItem.visible && returnFocusItem.enabled)
            returnFocusItem.forceActiveFocus(Qt.TabFocusReason)
        returnFocusItem = null
    }
    contentItem: FormScrollView {
        id: formScroll
        objectName: "creatorFormScroll"
        contentHeight: form.implicitHeight
        focusBottomMargin: {
            if (!root.errorText || !root.errorField?.activeFocus) return 12
            const label = root.errorField === urlField ? urlError : root.errorField === nameField ? nameError : folderError
            return 12 + form.spacing + label.implicitHeight
        }
        Keys.priority: Keys.AfterItem
        Keys.onPressed: function(event) {
            if (event.key !== Qt.Key_Down && event.key !== Qt.Key_Up) return
            var item = root.parent.Window.window.activeFocusItem
            if (!item) return
            var next = item.nextItemInFocusChain(event.key === Qt.Key_Down)
            var count = 0
            while (next && (!next.activeFocusOnTab || !next.visible || !next.enabled) && count++ < 100)
                next = next.nextItemInFocusChain(event.key === Qt.Key_Down)
            if (next) { next.forceActiveFocus(Qt.TabFocusReason); event.accepted = true }
        }
        ColumnLayout {
            id: form
            width: formScroll.availableWidth
            enabled: !root.submitting
            spacing: 10
            Label {
                visible: !root.editingId
                Layout.fillWidth: true; color: Theme.muted; wrapMode: Text.Wrap
                text: qsTr("Follow a creator, channel, playlist or collection.")
            }
            CreatorButton {
                id: revealButton
                Layout.maximumWidth: form.width
                objectName: "creatorRevealButton"
                visible: root.privateMode
                text: root.revealed ? qsTr("Hide details") : qsTr("Reveal details for editing")
                onClicked: root.revealed = !root.revealed
            }
            Label { text: qsTr("Source URL"); font.bold: true }
            AppTextField {
                id: urlField
                objectName: "creatorUrlInput"
                Layout.fillWidth: true
                echoMode: root.masked ? TextInput.Password : TextInput.Normal
                readOnly: !root.preview.isPreview && !!root.editingId
                placeholderText: text.length || activeFocus ? "" : "https://…"
                inputMethodHints: Qt.ImhUrlCharactersOnly | root.privateHints
                selectByMouse: true
                Accessible.name: qsTr("Source URL")
                KeyNavigation.priority: KeyNavigation.BeforeItem
                KeyNavigation.down: nameField
                onTextEdited: root.errorText = ""
                onAccepted: nameField.forceActiveFocus()
            }
            FieldError { id: urlError; field: urlField }
            AppButton {
                visible: !!root.errorText && root.errorField === urlField && !root.preview.mobileStorage
                text: qsTr("Supported websites")
                onClicked: { root.close(); root.websitesRequested() }
            }
            Label { visible: !root.masked; Layout.fillWidth: true; text: root.detectedProvider ? (root.preview.isPreview ? qsTr("Provider: %1 · sample resolution") : qsTr("Provider: %1")).arg(root.detectedProvider) : qsTr("Paste an individual source URL, rather than a video link."); color: Theme.muted; font.pixelSize: 12 * root.fontScale; wrapMode: Text.WordWrap }
            Label { text: qsTr("Display name"); font.bold: true }
            AppTextField {
                id: nameField
                objectName: "creatorNameInput"
                Layout.fillWidth: true
                echoMode: root.masked ? TextInput.Password : TextInput.Normal
                readOnly: root.masked && !!root.editingId
                inputMethodHints: root.privateHints
                placeholderText: text.length || activeFocus ? "" : qsTr("e.g. My favourite studio")
                selectByMouse: true
                Accessible.name: qsTr("Display name")
                KeyNavigation.priority: KeyNavigation.BeforeItem
                KeyNavigation.up: urlField
                KeyNavigation.down: kind.enabled ? kind : quality
                onTextEdited: root.errorText = ""
                onAccepted: quality.forceActiveFocus()
            }
            FieldError { id: nameError; field: nameField }
            GridLayout {
                Layout.fillWidth: true
                columns: form.width < 380 * root.fontScale ? 1 : 2
                ColumnLayout {
                    Layout.fillWidth: true
                    Label { text: qsTr("Source type"); font.bold: true }
                    AppComboBox {
                        id: kind
                        objectName: "creatorKind"
                        enabled: root.preview.isPreview
                        Layout.fillWidth: true
                        Accessible.name: qsTr("Source type")
                        KeyNavigation.priority: KeyNavigation.BeforeItem
                        KeyNavigation.up: nameField
                        KeyNavigation.down: quality
                        KeyNavigation.right: quality
                        model: root.preview.isPreview
                            ? [qsTr("Creator"), qsTr("Channel"), qsTr("Performer"), qsTr("Playlist"), qsTr("Collection")]
                            : [root.editingId ? root.preview.source(root.editingId)?.kind || qsTr("Automatic") : qsTr("Automatic")]
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Label { text: qsTr("Quality"); font.bold: true }
                    AppComboBox {
                        id: quality
                        objectName: "creatorQuality"
                        Layout.fillWidth: true
                        Accessible.name: qsTr("Quality")
                        KeyNavigation.priority: KeyNavigation.BeforeItem
                        KeyNavigation.up: kind.enabled ? kind : nameField
                        KeyNavigation.down: folder
                        KeyNavigation.left: kind.enabled ? kind : null
                        model: root.qualityValues.map(value => value === "best" ? qsTr("Best available")
                            : value === "half" ? qsTr("Middle quality") : value === "worst" ? qsTr("Lowest quality") : value + "p")
                    }
                }
            }
            Label { text: qsTr("Save videos to"); font.bold: true }
            AppTextField {
                id: folder
                objectName: "creatorFolderInput"
                Layout.fillWidth: true
                echoMode: root.masked ? TextInput.Password : TextInput.Normal
                readOnly: root.preview.mobileStorage || root.masked
                inputMethodHints: root.privateHints
                selectByMouse: true
                Accessible.name: qsTr("Download destination")
                KeyNavigation.priority: KeyNavigation.BeforeItem
                KeyNavigation.up: quality
                KeyNavigation.down: root.preview.mobileStorage ? useAppFolderButton : startup
                onTextChanged: if (root.errorField === folder) root.errorText = ""
            }
            FieldError { id: folderError; field: folder }
            CreatorButton {
                id: useAppFolderButton
                Layout.maximumWidth: form.width
                visible: root.preview.mobileStorage
                text: qsTr("Use current app download folder")
                Keys.onUpPressed: folder.forceActiveFocus()
                Keys.onDownPressed: startup.forceActiveFocus()
                onClicked: folder.text = root.preview.defaultFolder
            }
            Label { visible: root.preview.mobileStorage; Layout.fillWidth: true; text: qsTr("Choose a shared download folder in app Settings. This subscription keeps its destination when you resume it."); color: Theme.muted; wrapMode: Text.WordWrap; font.pixelSize: 12 * root.fontScale }
            CreatorCheckBox { id: startup; KeyNavigation.up: root.preview.mobileStorage ? useAppFolderButton : folder; KeyNavigation.down: automatic; text: qsTr("Scan when Porn Fetch starts"); Layout.fillWidth: true }
            CreatorCheckBox { id: automatic; enabled: root.preview.premium || checked; KeyNavigation.up: startup; KeyNavigation.down: saveButton; text: qsTr("Automatically download new videos (Premium)"); Layout.fillWidth: true }
            Label { Layout.fillWidth: true; text: root.preview.premium ? qsTr("The first scan builds your library. Choose Download all videos for existing items.") : qsTr("The first scan finds up to five videos. Use the preview download button to save eligible videos."); wrapMode: Text.WordWrap; color: Theme.muted; font.pixelSize: 12 * root.fontScale }
        }
    }
    footer: Item {
        implicitHeight: Math.max(cancelButton.implicitHeight, saveButton.implicitHeight) + 20
        RowLayout {
            anchors.fill: parent; anchors.margins: 10; spacing: 8
            Item { Layout.fillWidth: true }
            CreatorButton {
                id: cancelButton
                text: root.submitting ? qsTr("Close") : qsTr("Cancel")
                Layout.maximumWidth: parent.width * 0.4
                Keys.onDownPressed: if (!root.submitting) urlField.forceActiveFocus()
                Keys.onUpPressed: if (!root.submitting) (automatic.enabled ? automatic : startup).forceActiveFocus()
                Keys.onRightPressed: if (saveButton.enabled) saveButton.forceActiveFocus()
                Keys.onLeftPressed: if (saveButton.enabled) saveButton.forceActiveFocus()
                onClicked: root.close()
            }
            CreatorButton {
                id: saveButton
                objectName: "creatorSaveButton"
                Layout.maximumWidth: parent.width - cancelButton.width - 2 * parent.spacing
                Keys.onDownPressed: urlField.forceActiveFocus()
                Keys.onUpPressed: (automatic.enabled ? automatic : startup).forceActiveFocus()
                Keys.onLeftPressed: cancelButton.forceActiveFocus()
                Keys.onRightPressed: cancelButton.forceActiveFocus()
                enabled: !root.submitting && !root.preview.saving && !root.preview.transferBusy
                text: root.submitting ? qsTr("Saving…") : root.editingId ? qsTr("Save changes") : qsTr("Add and scan")
                highlighted: true
                onClicked: root.save()
            }
        }
    }
}
