import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: vault
    required property var panel
    readonly property var methods: panel.bridge.vaultMethods || []
    readonly property string saved: panel.connection.savedMethod || ""
    readonly property bool locked: panel.phase === "locked"
    property bool enrolling: false
    readonly property string method: saved || methods[selector.currentIndex] || ""
    readonly property bool usesPin: method === "tpm" || method === "pin"
    readonly property bool needsInput: method === "passphrase" || usesPin
                                      || (method === "fido" && Qt.platform.os !== "windows")
    readonly property bool confirmInput: enrolling && (method === "passphrase" || usesPin)
    readonly property bool valid: method === "passphrase" ? pass.text.trim().length >= 15 && !/^\d+$/.test(pass.text.trim())
                                  : usesPin ? /^[0-9]{8,16}$/.test(pass.text) : true
    readonly property bool editing: locked || (enrolling && panel.connected && panel.managing)
    Layout.fillWidth: true
    Layout.maximumWidth: 420 * panel.page.scale
    spacing: 6
    visible: !panel.setup && !panel.confirming && !panel.working && (saved !== "" || (panel.connected && panel.managing))
    property alias lockButton: lockButton
    function focusUnlock() {
        if (pass.visible) pass.forceActiveFocus()
        else if (apply.enabled) apply.forceActiveFocus()
    }
    function clear() { pass.clear(); confirm.clear() }
    function reset() { enrolling = false; clear(); selector.currentIndex = 0 }
    onSavedChanged: reset()
    onMethodChanged: if (pass) clear()
    function label(value) {
        switch (value) {
        case "passphrase": return qsTr("Passphrase")
        case "pin": return qsTr("PIN and system credential store")
        case "tpm": return qsTr("PIN and TPM")
        case "fido": return qsTr("FIDO2 security key")
        case "biometric": return Qt.platform.os === "ios" ? qsTr("Face ID or Touch ID") : qsTr("Device unlock")
        default: return qsTr("Unlock method unavailable")
        }
    }
    AppButton {
        flat: true; visible: panel.connected && !saved && !enrolling && !panel.confirming
        text: qsTr("Remember session on this device")
        enabled: !panel.loading
        onClicked: {
            const preferred = ["biometric", "tpm", "pin"].find(value => vault.methods.includes(value))
            selector.currentIndex = preferred ? vault.methods.indexOf(preferred) : 0
            vault.enrolling = true
            selector.forceActiveFocus()
        }
    }
    AppButton {
        id: lockButton
        visible: saved !== "" && !vault.locked && !panel.confirming
        text: qsTr("Lock account")
        onClicked: panel.bridge.lock_account_session(panel.key)
    }
    Label {
        visible: vault.editing
        Layout.fillWidth: true; wrapMode: Text.Wrap
        text: vault.locked ? qsTr("Unlock with %1").arg(vault.label(vault.method)) : qsTr("Protect this session with")
        color: Theme.ink; font.weight: Font.DemiBold
    }
    AppComboBox {
        id: selector; visible: vault.enrolling && !vault.saved && vault.editing
        Layout.fillWidth: true; model: vault.methods.map(value => vault.label(value))
        Accessible.name: qsTr("Protect this session with")
    }
    Label {
        visible: vault.editing; Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.muted
        text: !vault.methods.includes(vault.method) ? qsTr("This unlock method is unavailable. You can remove the saved session and sign in again.")
              : vault.method === "passphrase" ? qsTr("Use a passphrase of at least 15 characters.")
              : vault.usesPin ? qsTr("Use an 8–16 digit PIN for this device.")
              : vault.method === "fido" ? qsTr("Connect one FIDO2 key with hmac-secret support. Touch it when prompted.")
              : qsTr("Approve the request on your device.")
    }
    AppTextField {
        id: pass; objectName: "vaultSecret"
        visible: vault.editing && vault.needsInput && vault.methods.includes(vault.method)
        Layout.fillWidth: true; echoMode: TextInput.Password; maximumLength: 256
        placeholderText: vault.method === "passphrase" ? qsTr("Passphrase")
                         : vault.method === "fido" ? qsTr("Security key PIN (if required)") : qsTr("PIN")
        Accessible.name: placeholderText
        inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
        onAccepted: { if (confirm.visible) confirm.forceActiveFocus(); else if (apply.enabled) apply.clicked() }
    }
    AppTextField {
        id: confirm; objectName: "vaultConfirm"; visible: vault.editing && vault.confirmInput
        Layout.fillWidth: true; echoMode: TextInput.Password; maximumLength: 256
        placeholderText: qsTr("Repeat to confirm"); Accessible.name: placeholderText
        inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
        onAccepted: if (apply.enabled) apply.clicked()
    }
    Flow {
        visible: vault.editing; Layout.fillWidth: true; spacing: 6
        AppButton {
            id: apply; highlighted: true; objectName: "accountVaultSubmit"
            text: vault.locked ? qsTr("Unlock account") : qsTr("Save session")
            enabled: vault.methods.includes(vault.method) && vault.valid
                     && (!vault.confirmInput || pass.text === confirm.text) && !panel.loading
            onClicked: {
                if (vault.locked) panel.bridge.unlock_account_session(panel.key, pass.text)
                else panel.bridge.save_account_session(panel.key, vault.method, pass.text)
                vault.clear()
            }
        }
        AppButton { visible: vault.enrolling; flat: true; text: qsTr("Cancel"); onClicked: vault.reset() }
    }
}
