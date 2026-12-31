import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Popup {
    id: root
    objectName: "networkMigration"
    required property var settings
    readonly property bool pending: settings.network_choice_pending === true && !settings.smoke_test
    readonly property bool allTor: settings.service_transport === "tor_all"
    readonly property bool savedProxy: !!settings.proxy
    readonly property string choice: choices.checkedButton ? choices.checkedButton.route : ""
    signal saved()
    signal quitRequested()

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(570, parent.width - 24)
    height: Math.min(body.implicitHeight + actions.implicitHeight + 20 + 2 * padding,
                     parent.height - parent.SafeArea.margins.top - parent.SafeArea.margins.bottom - 32)
    padding: width < 440 ? 16 : 24
    font.pointSize: Math.min(settings.font_size, Math.max(16, Math.floor(width / 30)))
    modal: true
    focus: true
    closePolicy: Popup.NoAutoClose
    z: 1000
    Material.theme: settings.dark_mode ? Material.Dark : Material.Light
    Material.foreground: Theme.ink
    Material.accent: Theme.accent
    background: Rectangle {
        color: Theme.surface
        radius: 16
        border.color: Theme.outline
        border.width: Theme.highContrast ? 2 : 1
    }
    onOpened: keep.forceActiveFocus(Qt.TabFocusReason)
    onChoiceChanged: {
        failure.text = ""
        if (choice !== "https") proxy.clear()
        else Qt.callLater(reveal, proxy)
    }

    function reveal(item) {
        if (!visible || !item || !item.visible) return
        const view = scroll.contentItem
        const y = item.mapToItem(body, 0, 0).y
        if (y < view.contentY)
            view.contentY = y
        else if (y + item.height > view.contentY + view.height)
            view.contentY = Math.max(0, y + item.height - view.height)
    }

    // The global remote navigator is suspended until onboarding has finished.
    // Keep focus movement separate from selecting or saving a route.
    function navigate(event, item) {
        if (event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) return
        const key = event.key
        if (item !== proxy && (key === Qt.Key_Enter || key === Qt.Key_Return || key === Qt.Key_Select)) {
            event.accepted = true
            if (!event.isAutoRepeat) item.click()
            return
        }
        const next = key === Qt.Key_Down || key === Qt.Key_F11 || (item !== proxy && key === Qt.Key_Right)
        const previous = key === Qt.Key_Up || key === Qt.Key_F12 || (item !== proxy && key === Qt.Key_Left)
        if (!next && !previous) return
        const controls = [keep, tor, ech, https, proxy, exitButton, proceed].filter(c => c.visible && c.enabled)
        const index = controls.indexOf(item)
        if (index < 0) return
        controls[(index + (next ? 1 : -1) + controls.length) % controls.length].forceActiveFocus(Qt.TabFocusReason)
        event.accepted = true
    }

    ButtonGroup { id: choices }

    component Option: RadioButton {
        id: option
        required property string route
        Keys.onPressed: event => root.navigate(event, option)
        Layout.fillWidth: true
        Layout.minimumHeight: 44
        ButtonGroup.group: choices
        activeFocusOnTab: true
        Accessible.name: text
        onActiveFocusChanged: if (activeFocus) root.reveal(this)
        contentItem: Label {
            leftPadding: parent.indicator.width + parent.spacing
            verticalAlignment: Text.AlignVCenter
            color: Theme.ink
            text: parent.text
            wrapMode: Text.Wrap
        }
        Rectangle {
            anchors.fill: parent
            visible: parent.visualFocus
            color: "transparent"
            radius: 6
            border.width: 2
            border.color: Theme.accent
        }
    }

    contentItem: ColumnLayout {
        spacing: 14
        ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            clip: true
            ColumnLayout {
                id: body
                width: scroll.availableWidth - 8
                spacing: 4
                Label {
                    Layout.fillWidth: true
                    font.pointSize: root.font.pointSize + 5
                    font.bold: true
                    wrapMode: Text.Wrap
                    text: qsTr("Choose your connection")
                    color: Theme.ink
                }
                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: 6
                    Layout.bottomMargin: 6
                    color: Theme.muted
                    wrapMode: Text.Wrap
                    text: qsTr("We removed SNI obfuscation because it could still expose website names. Network requests are paused until you choose a connection.")
                }
                Option {
                    id: keep
                    route: "keep"
                    objectName: "keepConnection"
                    text: root.allTor ? qsTr("Keep Tor for all app traffic")
                        : root.savedProxy ? qsTr("Keep my saved proxy")
                        : root.settings.require_ech ? qsTr("Keep required ECH")
                        : qsTr("Use my usual connection")
                }
                Option {
                    id: tor
                    route: "tor_all"
                    objectName: "chooseTor"
                    visible: !root.allTor
                    text: qsTr("Use Tor for all app traffic")
                }
                Option {
                    id: ech
                    route: "ech"
                    objectName: "chooseEch"
                    visible: !root.savedProxy && (!root.settings.require_ech || root.allTor)
                    text: qsTr("Require ECH for media")
                }
                Option {
                    id: https
                    route: "https"
                    objectName: "chooseHttps"
                    text: qsTr("Set up an HTTPS proxy")
                }
                TextField {
                    id: proxy
                    Keys.onPressed: event => root.navigate(event, proxy)
                    objectName: "migrationProxy"
                    Layout.fillWidth: true
                    visible: root.choice === "https"
                    placeholderText: "https://proxy.example:443"
                    Accessible.name: qsTr("HTTPS proxy address")
                    echoMode: TextInput.PasswordEchoOnEdit
                    inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
                    onTextEdited: failure.text = ""
                    onActiveFocusChanged: if (activeFocus) root.reveal(this)
                }
                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: 6
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    text: {
                        if (root.choice === "tor_all" || (root.choice === "keep" && root.allTor))
                            return qsTr("Requests stop if Tor is unavailable. Your network can detect Tor, and exit relays can see destinations. Large downloads slow Tor for others. Browser links use your browser’s settings.")
                        if (root.choice === "https")
                            return qsTr("The HTTPS proxy handles external requests outside Tor. Its operator can see destinations.")
                        if (root.choice === "keep" && root.savedProxy)
                            return qsTr("Your saved proxy handles external requests outside Tor. Plain HTTP and SOCKS can expose destinations to your network.")
                        if (root.choice === "ech" || (root.choice === "keep" && root.settings.require_ech))
                            return qsTr("Media requests use encrypted DNS and stop if a website or video server cannot encrypt its name.")
                        return qsTr("Your usual connection may reveal website names to your network. You can change these options later in Privacy & network.")
                    }
                }
                Label {
                    Layout.fillWidth: true
                    visible: (root.choice === "https" || root.choice === "ech") && root.allTor
                    color: Theme.muted
                    wrapMode: Text.Wrap
                    text: qsTr("Updates and licensing will continue to use Tor.")
                }
            }
        }
        ColumnLayout {
            id: actions
            Layout.fillWidth: true
            Label {
                id: failure
                objectName: "migrationError"
                visible: text.length > 0
                Layout.fillWidth: true
                color: Theme.ink
                wrapMode: Text.Wrap
                Accessible.role: Accessible.AlertMessage
            }
            GridLayout {
                id: buttons
                Layout.fillWidth: true
                columns: exitButton.implicitWidth + proceed.implicitWidth + 2 * columnSpacing > root.availableWidth ? 1 : 3
                AppButton {
                    id: exitButton
                    Keys.onPressed: event => root.navigate(event, exitButton)
                    Layout.fillWidth: buttons.columns === 1
                    text: qsTr("Exit")
                    objectName: "migrationExit"
                    Layout.minimumHeight: 44
                    onClicked: root.quitRequested()
                }
                Item { visible: buttons.columns > 1; Layout.fillWidth: true }
                AppButton {
                    id: proceed
                    Keys.onPressed: event => root.navigate(event, proceed)
                    objectName: "migrationContinue"
                    Layout.fillWidth: buttons.columns === 1
                    background: Rectangle {
                        radius: height / 2
                        color: !proceed.enabled ? Qt.alpha(Theme.ink, 0.12)
                             : proceed.down ? Qt.darker(Theme.accent, 1.3) : Theme.accent
                        border.color: Theme.ink
                        border.width: proceed.visualFocus ? 2 : 0
                    }
                    text: qsTr("Continue")
                    highlighted: true
                    Layout.minimumHeight: 44
                    enabled: root.pending && !!root.choice && (root.choice !== "https" || !!proxy.text.trim())
                    onClicked: {
                        failure.text = root.settings.choose_network_route(root.choice, proxy.text)
                        if (root.settings.network_choice_pending) {
                            Qt.callLater(root.reveal, proxy.visible ? proxy : choices.checkedButton)
                            return
                        }
                        proxy.clear()
                        root.close()
                        root.saved()
                    }
                }
            }
        }
    }
}
