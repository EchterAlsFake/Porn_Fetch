import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: strip
    objectName: "statusStrip"
    property bool queueVisible: false
    readonly property var info: typeof liveStatus !== "undefined" && liveStatus ? liveStatus.snapshot : ({})
    readonly property bool narrow: Window.width < 1020 || appSettings.font_size >= 18
    readonly property bool torEnabled: appSettings.service_transport !== "direct"
    readonly property bool torOnlyServices: appSettings.service_transport === "tor"
    readonly property bool loginBusy: ["authenticating", "checking", "unlocking"].includes(info.phase)
    readonly property string freeDetails: qsTr("Free preview · Up to 5 videos per channel or playlist, up to 720p.")
    readonly property real textSize: Math.max(10, Math.min(13, appSettings.font_size - 1))
    spacing: narrow ? 12 : 20

    component Indicator: RowLayout {
        id: indicator
        required property string symbol
        required property string caption
        property string detail: caption
        property bool warning: false
        spacing: 5
        Layout.fillWidth: false
        Layout.maximumWidth: Math.min(implicitWidth, Window.width * 0.31)
        Layout.minimumWidth: 32
        Image {
            source: "qrc:/navigation/" + indicator.symbol + ".svg"
            sourceSize: Qt.size(17, 17)
            Accessible.ignored: true
        }
        Label {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            font.pointSize: strip.textSize
            color: indicator.warning && !Theme.highContrast ? (Theme.dark ? "#FFBD74" : "#913B00") : Theme.muted
            text: indicator.caption
            textFormat: Text.PlainText
            elide: Text.ElideRight
            Accessible.description: indicator.detail
        }
        HoverHandler { id: hover }
        ToolTip.visible: hover.hovered && !!detail
        ToolTip.text: detail
        ToolTip.delay: 450
    }

    Indicator {
        objectName: "networkIndicator"
        symbol: "network"
        readonly property string media: ({
            "sni": qsTr("SNI"), "proxy": qsTr("Proxy"), "combined": qsTr("SNI + proxy"),
            "unavailable": qsTr("Route unavailable")
        })[strip.info.media] || qsTr("Default route")
        readonly property string tor: !strip.torEnabled ? "" : ({
            "ready": qsTr("Tor connected"), "connecting": qsTr("Tor connecting…"),
            "error": qsTr("Tor unavailable"), "stopped": qsTr("Tor stopped")
        })[torStatus.state] || qsTr("Tor idle")
        warning: strip.info.media === "unavailable" || (strip.torEnabled && torStatus.state === "error")
        caption: !strip.torEnabled ? media : !strip.torOnlyServices ? tor
                 : qsTr("%1 · services").arg(tor) + (strip.info.media === "default" ? "" : " / " + media)
        detail: strip.torEnabled && !strip.torOnlyServices ? qsTr("%1 · All app traffic").arg(tor)
              : (strip.torOnlyServices ? qsTr("%1 · App services only").arg(tor) + "\n" : "")
                + qsTr("Media route · %1").arg(media)
    }
    Indicator {
        objectName: "licenseIndicator"
        symbol: "premium"
        warning: !bridge.busy && !bridge.isPremium && !["unlicensed", "deactivated"].includes(bridge.state)
        caption: bridge.busy ? qsTr("Checking Premium…")
                 : warning ? qsTr("Premium inactive")
                 : bridge.isPremium ? (bridge.state === "valid" ? qsTr("Premium verified") : qsTr("Premium offline"))
                 : strip.queueVisible && !strip.narrow ? qsTr("Free · 720p · 5 per list") : qsTr("Free")
        detail: bridge.busy ? caption : !warning && !bridge.isPremium ? strip.freeDetails : bridge.reason
    }
    Indicator {
        objectName: "loginIndicator"
        visible: !appSettings.anonymous_mode && (strip.loginBusy || warning || strip.info.connected > 0)
        symbol: "account"
        warning: strip.info.phase === "failed"
        readonly property string action: strip.info.phase === "checking" ? qsTr("Checking session…")
                                        : strip.info.phase === "unlocking" ? qsTr("Unlocking…") : qsTr("Signing in…")
        caption: strip.loginBusy ? (strip.info.started ? qsTr("%1 %2/%3 requests").arg(action)
                       .arg(strip.info.finished).arg(strip.info.started) : action)
                 : warning ? qsTr("Sign-in failed") : strip.info.connected > 1
                   ? qsTr("%1 accounts connected").arg(strip.info.connected) : qsTr("Signed in")
        detail: strip.loginBusy ? qsTr("Completed requests out of those started so far.")
              : warning ? qsTr("Open Account for details.") : caption
    }
    Indicator {
        objectName: "speedIndicator"
        visible: strip.info.speed > 0
        symbol: "transfers"
        caption: strip.info.speed >= 1048576 ? qsTr("%1 MiB/s").arg((strip.info.speed / 1048576).toFixed(1))
                 : qsTr("%1 KiB/s").arg(Math.ceil((strip.info.speed || 0) / 1024))
        detail: qsTr("Incoming data for all current Porn Fetch downloads, sampled once a second.")
    }
    Label {
        objectName: "savePathIndicator"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredWidth: 0
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideMiddle
        font.pointSize: strip.textSize
        color: Theme.muted
        textFormat: Text.PlainText
        text: strip.queueVisible && !!appSettings.output_path && !appSettings.anonymous_mode
              ? qsTr("Save to %1").arg(appSettings.resolved_path(appSettings.output_path)) : ""
        HoverHandler { id: pathHover }
        ToolTip.visible: pathHover.hovered && truncated
        ToolTip.delay: 450
        ToolTip.text: text
    }
}
