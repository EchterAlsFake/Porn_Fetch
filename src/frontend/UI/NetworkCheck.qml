import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    readonly property bool busy: backend.privacyCheckBusy === true
    readonly property string result: backend.privacyCheckResult || ""
    spacing: 8

    AppCheckBox {
        objectName: "requireProtectedConnection"
        Layout.fillWidth: true
        Layout.minimumHeight: 48
        text: qsTr("Require a protected connection")
        checked: appSettings.require_protected_connection
        onToggled: appSettings.require_protected_connection = checked
        Accessible.description: routeHelp.text
    }
    Label {
        id: routeHelp
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: qsTr("Pause downloads if the route fails. Use Tor for all traffic, an app proxy or a bound network interface. Local lookups require encrypted DNS. Environment proxies alone cannot protect this route.")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.bold: true
        visible: appSettings.require_protected_connection && appSettings.service_transport !== "tor_all"
                 && ((!appSettings.proxy && !appSettings.interface) ||
                     (!appSettings.dns_over_https && !appSettings.require_ech && appSettings.pq_mode !== "strict" && !appSettings.proxy))
        text: qsTr("Connection paused. Choose a route above or bind an interface with encrypted DNS.")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.bold: true
        visible: !appSettings.proxy_ssl_verification && !!appSettings.proxy
                 && appSettings.service_transport !== "tor_all" && !appSettings.require_ech && appSettings.pq_mode !== "strict"
        text: qsTr("Warning! Certificate checks are off for public media on this proxy.")
    }
    AppButton {
        Layout.fillWidth: true
        Layout.minimumHeight: 48
        visible: !appSettings.proxy_ssl_verification && !!appSettings.proxy
        text: qsTr("Restore certificate checks")
        onClicked: backend.applyProxy(appSettings.proxy, true)
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: qsTr("Changing routes signs you out and clears website cookies. Saved logins stay locked on this device.")
    }
    AppButton {
        Layout.fillWidth: true
        Layout.minimumHeight: 48
        objectName: "newPrivateSession"
        text: qsTr("Start a signed-out session")
        onClicked: backend.startPrivateSession()
    }

    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: appSettings.service_transport === "tor_all"
              ? qsTr("Check whether the Tor Project sees a Tor exit on a media request.")
              : appSettings.service_transport === "tor"
              ? qsTr("Check ECH and key exchange with Cloudflare and test the onion service through Tor.")
              : qsTr("Check routing, ECH and key exchange with Cloudflare. Results apply only to this connection.")
    }
    AppButton {
        objectName: "checkConnection"
        Layout.fillWidth: true
        text: root.busy ? qsTr("Cancel check") : qsTr("Check connection")
        onClicked: root.busy ? backend.cancelPrivacyCheck() : backend.checkPrivacy()
    }
    Label {
        objectName: "connectionResult"
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        visible: root.busy || !!root.result
        text: root.busy ? qsTr("Checking connection…") : root.result
        onTextChanged: function(value) { if (visible && value) Accessible.announce(value, Accessible.Polite) }
    }
}
