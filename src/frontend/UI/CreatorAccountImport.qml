import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var provider
    required property var library
    property bool onAccountPage: false
    readonly property var state: library?.subscriptionImport || ({})
    readonly property bool current: state.provider === provider.key
    readonly property bool loading: current && state.phase === "loading"
    readonly property string summary: {
        const counts = []
        if (state.added) counts.push(qsTr("Added %1").arg(state.added))
        if (state.existing) counts.push(qsTr("Already followed %1").arg(state.existing))
        if (state.failed) counts.push(qsTr("Failed %1").arg(state.failed))
        return counts.join(" · ")
    }

    CreatorButton {
        Layout.maximumWidth: root.width
        objectName: "creatorImportFrom-" + root.provider.key
        text: root.loading ? qsTr("Importing…") : root.onAccountPage
            ? qsTr("Import subscriptions into Creators") : qsTr("Import from %1").arg(root.provider.name)
        Accessible.description: root.provider.key === "tnaflix"
            ? qsTr("Follow subscribed creators and categories using your default download folder.")
            : qsTr("Follow all creators from this account using your default download folder.")
        enabled: !!root.library && root.library.available && !root.library.saving && !root.library.transferBusy && !root.loading
        onClicked: root.library.importSubscriptions(root.provider.key)
    }
    Label {
        Layout.fillWidth: true
        visible: text.length > 0
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Theme.muted
        text: {
            if (!root.library) return ""
            if (!root.library.available && root.onAccountPage) return qsTr("Open Creators to check library availability.")
            if (!root.current && root.library.available && root.provider.key === "tube8")
                return qsTr("Imports all followed performers and channels. Existing subscriptions stay unchanged.")
            if (!root.current && root.library.available && root.provider.key === "tnaflix")
                return root.library.premium
                    ? qsTr("Imports include creators and categories. Large categories can take a long time to scan.")
                    : qsTr("Preview up to five videos per creator or category.")
            if (!root.current) return ""
            switch (root.state.phase) {
            case "expired": return qsTr("Sign in again on the Accounts page, then retry.")
            case "error": return qsTr("Could not finish reading subscriptions. Check your connection and account, then retry.") + " " + root.summary
            case "stopped": return qsTr("Import stopped.") + " " + root.summary
            case "folder": return qsTr("Choose a download folder in Settings, then retry.")
            case "done":
                if (!root.state.added && !root.state.existing && !root.state.failed) return qsTr("This account has no subscriptions.")
                return root.summary
            case "loading": return root.summary
            default: return ""
            }
        }
        onTextChanged: function(value) {
            if (visible && root.current && !root.loading && value) Accessible.announce(value, Accessible.Polite)
        }
    }
}
