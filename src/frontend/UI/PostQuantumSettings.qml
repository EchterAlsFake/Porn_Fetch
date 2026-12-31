import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    spacing: 8

    readonly property var modes: ["auto", "prefer", "strict"]
    readonly property bool strict: appSettings.pq_mode === "strict"
    readonly property bool tor: appSettings.service_transport === "tor_all"

    Label {
        id: title
        Layout.fillWidth: true
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
        text: qsTr("Post-quantum key exchange")
    }
    AppComboBox {
        objectName: "pqModeCombo"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.minimumHeight: 48
        Accessible.name: title.text
        Accessible.description: explanation.text
        model: [qsTr("Automatic"), qsTr("Prefer"), qsTr("Strict")]
        readonly property int savedIndex: root.modes.indexOf(appSettings.pq_mode)
        currentIndex: savedIndex
        onActivated: index => {
            appSettings.pq_mode = root.modes[index]
            if (currentIndex !== savedIndex) currentIndex = Qt.binding(() => savedIndex)
        }
    }
    Label {
        id: explanation
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: Theme.muted
        text: root.strict
              ? qsTr("Require verified TLS 1.3 with hybrid key exchange. Block incompatible sites, videos and DNS lookups.")
              : appSettings.pq_mode === "prefer"
              ? qsTr("Prefer hybrid key exchange to protect recorded traffic from future decryption. Allow other sites to connect.")
              : qsTr("Let the TLS library and browser profile choose the key exchange.")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.bold: true
        visible: root.strict && !root.tor && (!!appSettings.proxy || appSettings.trust_environment)
        text: qsTr("Strict blocks custom and environment proxies. It never switches to a direct connection if a proxy is blocked.")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        visible: root.strict && appSettings.service_transport !== "direct"
        text: qsTr("Strict blocks onion updates and licensing. HTTPS media can still use Tor. This setting does not change Tor’s own encryption.")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.bold: true
        visible: root.strict && !root.tor && !appSettings.can_require_pq_dns
        text: qsTr("This build cannot enforce hybrid DNS. Use Tor for media or choose Prefer.")
    }
}
