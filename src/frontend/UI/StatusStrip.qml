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
    readonly property string freeDetails: qsTr("Free preview · Up to %1 videos per channel or playlist, up to %2p.")
        .arg(appSettings.free_collection_preview).arg(appSettings.free_maximum_quality)
    readonly property real textSize: Math.max(10, Math.min(13, appSettings.font_size - 1))
    spacing: narrow ? 12 : 20

    // Keep details local to the indicator so hiding it also removes the tooltip.
    component DetailTip: ToolTip {
        id: tip
        delay: 450
        font.pointSize: strip.textSize
        width: Math.min(implicitWidth, 480, Math.max(1, strip.width - 24))
        x: parent ? (parent.width - width) / 2 : 0
        background: Rectangle {
            radius: 6
            color: Theme.surface
            border.color: Theme.outline
            border.width: Theme.highContrast ? 2 : 1
        }
        contentItem: Text {
            text: tip.text
            textFormat: Text.PlainText
            color: Theme.ink
            font: tip.font
            wrapMode: Text.Wrap
        }
    }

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
        activeFocusOnTab: true
        Accessible.role: Accessible.StaticText
        Accessible.name: caption
        Accessible.description: detail === caption ? "" : detail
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
            font.underline: indicator.activeFocus
            Accessible.ignored: true
        }
        HoverHandler { id: hover }
        DetailTip {
            objectName: indicator.objectName + "Tip"
            visible: (hover.hovered || indicator.activeFocus) && !!text
            text: indicator.visible ? indicator.detail : ""
        }
    }

    Indicator {
        objectName: "networkIndicator"
        symbol: "network"
        // A ready Tor service alone says nothing about the applied media route.
        readonly property bool blocked: appSettings.service_transport === "tor_all"
            ? strip.info.media !== "tor" : !["default", "proxy", "ech_required"].includes(strip.info.media)
        readonly property string media: blocked ? qsTr("Route unavailable")
            : strip.info.media === "proxy" ? qsTr("Proxy")
            : strip.info.media === "ech_required" ? qsTr("ECH required") : qsTr("Default route")
        readonly property string tor: !strip.torEnabled ? "" : ({
            "ready": qsTr("Tor connected"), "connecting": qsTr("Tor connecting…"),
            "error": qsTr("Tor unavailable"), "stopped": qsTr("Tor stopped")
        })[torStatus.state] || qsTr("Tor idle")
        warning: blocked || (strip.torEnabled && torStatus.state === "error")
        caption: blocked || !strip.torEnabled ? media : !strip.torOnlyServices ? tor
                 : qsTr("%1 · services").arg(tor) + (strip.info.media === "default" ? "" : " / " + media)
        detail: strip.torEnabled && !strip.torOnlyServices ? qsTr("%1 · All app traffic").arg(blocked ? media : tor)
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
                 : strip.queueVisible && !strip.narrow ? qsTr("Free · %1p · %2 per list")
                    .arg(appSettings.free_maximum_quality).arg(appSettings.free_collection_preview) : qsTr("Free")
        detail: bridge.busy ? caption : !warning && !bridge.isPremium ? strip.freeDetails : bridge.reason
    }
    Indicator {
        objectName: "loginIndicator"
        visible: !appSettings.anonymous_mode && (strip.loginBusy || warning || strip.info.connected > 0)
        symbol: "account"
        warning: strip.info.phase === "failed"
        readonly property string action: strip.info.phase === "checking" ? qsTr("Checking session…")
                                        : strip.info.phase === "unlocking" ? qsTr("Unlocking…") : qsTr("Signing in…")
        readonly property string progress: strip.info.started ? qsTr("%1 %2/%3 requests").arg(action)
                                              .arg(strip.info.finished).arg(strip.info.started) : action
        readonly property bool compact: strip.narrow && strip.info.started > 0
        caption: appSettings.anonymous_mode ? ""
                 : strip.loginBusy ? (compact ? action + " " + strip.info.finished + "/" + strip.info.started : progress)
                 : warning ? qsTr("Sign-in failed") : strip.info.connected > 1
                   ? qsTr("%1 accounts connected").arg(strip.info.connected) : qsTr("Signed in")
        detail: appSettings.anonymous_mode ? ""
              : strip.loginBusy ? (compact ? progress + "\n" : "") + qsTr("Completed requests out of those started so far.")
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
        id: savePath
        objectName: "savePathIndicator"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredWidth: 0
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideMiddle
        font.pointSize: strip.textSize
        activeFocusOnTab: true
        enabled: !!text
        font.underline: activeFocus
        color: Theme.muted
        textFormat: Text.PlainText
        text: strip.queueVisible && !!appSettings.output_path && !appSettings.anonymous_mode
              ? qsTr("Save to %1").arg(appSettings.resolved_path(appSettings.output_path)) : ""
        HoverHandler { id: pathHover }
        DetailTip {
            objectName: "savePathTip"
            visible: (pathHover.hovered || savePath.activeFocus) && savePath.truncated && !!text
            text: savePath.text
        }
    }
}
