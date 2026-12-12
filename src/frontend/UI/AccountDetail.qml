import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl
import QtQuick.Layouts

SmoothScrollView {
    id: view
    required property var page
    readonly property var bridge: page.backendController
    readonly property var provider: page.accountProvider
    readonly property string key: provider.key || ""
    readonly property var connection: page.states[key] || ({})
    readonly property string phase: connection.phase || "disconnected"
    readonly property bool connected: phase === "connected"
    readonly property bool working: ["authenticating", "checking", "saving", "unlocking"].includes(phase)
    readonly property bool cookieHeader: provider.login === "cookie_header"
    readonly property bool tokens: provider.login === "tokens"
    readonly property bool allowBrowser: Boolean(provider.browserImport) && !page.compact
    readonly property bool browser: allowBrowser && (method.currentIndex === 1 || !provider.login)
    readonly property bool invalidEmail: !browser && Boolean(provider.emailRequired)
                                         && first.text.length > 0 && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(first.text.trim())
    readonly property var jobs: (bridge.accountSources || {})[key] || ({})
    readonly property bool loading: Object.values(jobs).some(job => job.phase === "loading")
    readonly property var collectionIcons: ({
        following: "feed", saved: "playlist",
        history: "history", recommended: "sparkles", feed: "feed",
        favorites: (view.key === "empflix" || view.key === "tnaflix") ? "sparkles" : "heart",
        liked_gifs: "heart", liked_images: "heart", liked: "heart", watch_later: "clock", playlist: "playlist", playlists: "playlist", collections: "playlist", subscriptions: "feed",
        favorite_albums: "heart", subscription_albums: "feed"
    })
    property bool setup: false
    property bool managing: false
    property bool confirming: false
    property string previousPhase: ""
    readonly property string issue: {
        switch (connection.error || (connection.savedMethod && phase === "expired" ? "expired" : "")) {
        case "vault_save": return qsTr("The session could not be saved. Check your unlock method and try again.")
        case "vault_unlock": return qsTr("Unlock failed or was cancelled. Your saved session is still locked.")
        case "vault_remove": return qsTr("The saved session could not be removed.")
        case "expired": return phase === "locked" ? qsTr("This session has expired. Sign in again to continue.")
                             : connection.savedMethod && !connection.temporary ? qsTr("Remove the expired session and sign in again.") : qsTr("This session has expired. Please sign in again.")
        case "cookies": return qsTr("No usable browser session was found. Sign in on the website first.")
        case "rejected": return qsTr("Sign-in failed. Check your details and try again.")
        case "unconfirmed": return qsTr("The provider could not confirm these session details.")
        case "unknown": return qsTr("The connection could not be checked. Try again.")
        default: return ""
        }
    }
    property alias lockButton: vault.lockButton
    function clearFields() { first.clear(); secret.clear() }
    function resetPanel() {
        clearFields()
        setup = false; managing = false; confirming = false
        if (vault) vault.reset()
        method.currentIndex = 0
        if (contentItem) contentItem.contentY = 0
    }
    function focusFirst() {
        if (phase === "locked" && vault.visible) vault.focusUnlock()
        else if (primary.visible) primary.forceActiveFocus()
        else if (manage.visible) manage.forceActiveFocus()
        else cancelOperation.forceActiveFocus()
    }
    function presentUnlock() {
        resetPanel()
        vault.focusUnlock()
        if (vault.method === "biometric" && vault.methods.includes("biometric"))
            bridge.unlock_account_session(key, "")
    }
    function openSetup() {
        vault.reset()
        managing = false
        setup = true; confirming = false
        method.currentIndex = cookieHeader && allowBrowser ? 1 : 0
        Qt.callLater(() => { if (method.visible) method.forceActiveFocus(); else if (cookieHeader) secret.forceActiveFocus(); else first.forceActiveFocus() })
    }
    onKeyChanged: if (first) resetPanel()
    onConnectionChanged: {
        // Read one state snapshot. Derived QML bindings can update in either order.
        const current = connection.phase
        if (["authenticating", "unlocking", "saving"].includes(previousPhase) && current === "connected" && !connection.error)
            resetPanel()
        previousPhase = current || ""
    }
    clip: true
    contentHeight: form.implicitHeight
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
    component Copy: Label {
        Layout.fillWidth: true; Layout.minimumWidth: 0
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Theme.muted
    }
    component PrimaryAction: AppButton {
        id: action
        highlighted: true
        palette.highlightedText: Theme.selectionInk
        background: Rectangle {
            radius: 8
            color: !action.enabled ? Theme.surface : action.down ? Qt.darker(Theme.accent, 1.15) : Theme.accent
            border.width: action.visualFocus || Theme.highContrast ? 2 : 0
            border.color: action.enabled ? Theme.ink : Theme.disabledInk
        }
    }
    component Section: Copy {
        color: Theme.ink; font.weight: Font.DemiBold
        Layout.topMargin: 8
    }
    ColumnLayout {
        id: form
        width: Math.min(view.availableWidth, 640 * page.scale)
        spacing: 9
        Copy {
            text: view.provider.name || ""
            color: Theme.ink; font.bold: true; font.pixelSize: Math.round(24 * page.scale)
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 7
            IconImage {
                visible: source.toString() !== ""
                source: page.statusIcon(view.phase)
                color: page.statusColor(view.phase)
                Layout.preferredWidth: Math.round(18 * page.scale)
                Layout.preferredHeight: Layout.preferredWidth
                Accessible.ignored: true
            }
            Copy {
                objectName: "accountConnectionStatus"
                text: view.connected && view.connection.identity
                      ? qsTr("Connected as %1").arg(view.connection.identity) : page.status(view.key)
                Accessible.role: Accessible.StaticText
                onTextChanged: function(value) { if (visible && view.activeFocus && value) Accessible.announce(value, Accessible.Polite) }
            }
        }
        Copy {
            visible: !view.connection.savedMethod && !view.connected && !view.setup && !view.working
            text: view.phase === "expired" || view.connection.needsLogin ? qsTr("Please sign in again.")
                  : view.phase === "unknown" ? qsTr("The connection could not be checked.")
                  : view.phase === "pending" ? qsTr("Check the session to use your lists.")
                  : qsTr("Connect this account to add these lists to the queue.")
        }
        Copy {
            visible: view.key === "eporner" && !view.working
            text: qsTr("Downloads at 1080p and higher require an EPorner sign-in and Porn Fetch Premium.")
        }
        Copy {
            visible: !view.connection.savedMethod && !view.connected && !view.working && !view.setup
            text: (view.provider.collections || []).map(c => qsTranslate("AccountPage", c.label)).join("  ·  ")
            color: Theme.ink
        }
        PrimaryAction {
            id: primary
            visible: !view.connection.savedMethod && !view.connected && !view.setup && !view.working
            text: view.phase === "expired" || view.connection.needsLogin ? qsTr("Sign in again")
                  : view.phase === "unknown" ? qsTr("Try again")
                  : view.phase === "pending" ? qsTr("Check connection") : qsTr("Connect account")
            onClicked: {
                if (view.connection.configured && !view.connection.needsLogin && ["unknown", "pending"].includes(view.phase))
                    view.bridge.verify_account(view.key)
                else view.openSetup()
            }
        }
        AccountVault { id: vault; panel: view }
        AppButton {
            id: manage
            visible: Boolean(view.connection.configured) && !view.setup && !vault.enrolling && !view.working
            enabled: !view.loading
            flat: true; text: qsTr("Manage connection")
            Accessible.expanded: view.managing
            onClicked: { view.managing = !view.managing; view.confirming = false; vault.reset() }
        }
        ColumnLayout {
            visible: view.managing && !view.setup && !vault.enrolling
            Layout.fillWidth: true
            AppButton {
                visible: !view.connection.savedMethod && !view.working && !view.confirming
                text: qsTr("Sign in again"); onClicked: view.openSetup()
            }
            AppButton {
                visible: !view.working && !view.confirming && view.connected
                text: qsTr("Check connection"); onClicked: view.bridge.verify_account(view.key)
            }
            AppButton {
                visible: !view.confirming
                text: qsTr("Disconnect locally"); onClicked: view.confirming = true
            }
            Copy {
                visible: view.confirming
                text: view.connection.temporary ? qsTr("End this temporary session and delete the saved sign-in from this device?")
                      : qsTr("Remove this account session from Porn Fetch? Your browser stays signed in.")
            }
            RowLayout {
                visible: view.confirming
                AppButton { text: qsTr("Cancel"); onClicked: view.confirming = false }
                AppButton {
                    text: qsTr("Disconnect")
                    onClicked: { view.bridge.disconnect_account(view.key); view.resetPanel() }
                }
            }
        }
        ColumnLayout {
            visible: view.setup && !view.working
            Layout.fillWidth: true; Layout.maximumWidth: 420 * page.scale
            spacing: 4
            Copy {
                visible: Boolean(view.connection.savedMethod)
                text: qsTr("Sign in for this session only. Your saved sign-in will stay locked.")
            }
            Section { text: qsTr("Sign-in method"); visible: method.visible }
            AppComboBox {
                id: method
                objectName: "accountMethod"
                visible: view.allowBrowser && Boolean(view.provider.login)
                Layout.fillWidth: true
                model: [view.cookieHeader ? qsTr("With session cookies") : view.tokens ? qsTr("With session tokens") : qsTr("With credentials"), qsTr("Reuse browser sign-in")]
                Accessible.name: qsTr("Sign-in method")
                onActivated: view.clearFields()
            }
            Copy {
                visible: view.browser
                text: qsTr("Porn Fetch reads the existing sign-in for %1 from supported desktop browsers.").arg(view.provider.name || "")
            }
            Section {
                id: firstLabel; visible: !view.browser && !view.cookieHeader
                text: view.tokens ? "session_token" : qsTr("Email address")
            }
            AppTextField {
                id: first; objectName: "accountIdentity"; visible: !view.browser && !view.cookieHeader
                Layout.fillWidth: true
                Accessible.name: firstLabel.text
                Accessible.description: view.invalidEmail ? emailWarning.text : ""
                echoMode: view.tokens ? TextInput.Password : TextInput.Normal
                inputMethodHints: view.tokens ? Qt.ImhSensitiveData : Qt.ImhEmailCharactersOnly
                selectByMouse: true
                onAccepted: secret.forceActiveFocus()
            }
            Copy {
                id: emailWarning; objectName: "xhamsterEmailWarning"; visible: view.invalidEmail
                text: qsTr("Enter a valid email address.")
            }
            Section {
                id: secretLabel
                visible: !view.browser
                text: view.key === "beeg" ? qsTr("Cookie from auth.beeg.com")
                      : view.cookieHeader ? qsTr("Cookie header") : view.tokens ? "session_token_auth" : qsTr("Password")
            }
            AppTextField {
                id: secret; objectName: "accountSecret"; visible: !view.browser
                placeholderText: view.key === "beeg" ? "refreshToken=…" : ""
                Layout.fillWidth: true; echoMode: TextInput.Password
                Accessible.name: secretLabel.text; Accessible.description: view.issue
                inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                selectByMouse: true
                onAccepted: if (submit.enabled) submit.clicked()
            }
            AccountLoginHelp {
                browserMethod: view.browser
                provider: view.provider.name || ""
                usesCookieHeader: view.cookieHeader; usesSessionTokens: view.tokens; usesAccountCredentials: view.provider.login === "password"
                browserImportAvailable: view.allowBrowser
            }
            Flow {
                Layout.fillWidth: true; spacing: 6
                PrimaryAction {
                    id: submit; objectName: "accountSubmit"
                    text: view.browser ? qsTr("Reuse sign-in") : qsTr("Sign in")
                    enabled: !view.working && !view.loading && !view.invalidEmail
                             && (view.browser || ((view.cookieHeader || first.text.trim().length > 0) && secret.text.length > 0))
                    onClicked: {
                        const identity = view.browser || view.cookieHeader ? "" : first.text
                        const password = view.browser ? "" : secret.text
                        if (view.connection.savedMethod)
                            view.bridge.login_temporary_account(view.key, identity, password, view.browser)
                        else
                            view.bridge.login_account(view.key, identity, password, view.browser)
                        secret.clear()
                        if (view.tokens) first.clear()
                    }
                }
                AppButton {
                    flat: true; text: qsTr("Cancel")
                    onClicked: { view.resetPanel(); view.focusFirst() }
                }
            }
        }
        Copy {
            readonly property bool explainedAbove: !view.setup && !view.connection.savedMethod
                && (view.phase === "unknown" || (view.phase === "expired" && view.connection.error === "expired"))
            visible: Boolean(view.issue) && !view.working && !explainedAbove
                && !(view.setup && view.connection.error === "vault_unlock")
            text: view.issue
            onTextChanged: function(value) { if (visible && value) Accessible.announce(value, Accessible.Polite) }
        }
        AppButton {
            id: cancelOperation
            visible: view.working
            text: qsTr("Cancel"); onClicked: view.bridge.cancel_account_operation(view.key)
        }
        CreatorAccountImport {
            provider: view.provider
            library: typeof creatorBridge !== "undefined" ? creatorBridge : null
            visible: library !== null && library.availability !== "unsupported" && view.connected && !view.setup && Boolean(view.provider.creatorImport)
            onAccountPage: true
            Layout.fillWidth: true
        }
        Section {
            visible: view.connected && !view.setup
            text: view.key === "redgifs" ? qsTr("GIFs and images from your account")
                : view.key === "porntrex" ? qsTr("Videos and albums from your account")
                : qsTr("Videos from your account")
        }
        Copy {
            visible: view.connected && !view.setup
            text: view.key === "porntrex" ? qsTr("Loaded items appear in the queue. Albums contain original images only.")
                : qsTr("Loaded items appear in the queue.")
        }
        Copy {
            visible: view.connected && !view.setup && view.key === "xnxx"
            text: view.connection.browserHistory
                ? qsTr("Likes come from %1. History combines recent views in %1 with your XNXX account.").arg(view.connection.browserHistory)
                : qsTr("XNXX stores likes and recent views in your browser. Paste video links or IDs separated by spaces. Leave history blank to load server entries only.")
        }
        Copy {
            visible: view.connected && view.bridge.busy && !view.loading
            text: qsTr("Another list is loading. You can load this list afterwards.")
        }
        Repeater {
            model: view.connected && !view.setup ? (view.provider.collections || []) : []
            ColumnLayout {
                id: sourceRow
                required property var modelData
                readonly property var job: view.jobs[modelData.key] || ({})
                readonly property bool picker: Boolean(modelData.chooseList)
                readonly property bool localHistory: view.key === "youjizz" && modelData.key === "history"
                readonly property bool xnxx: view.key === "xnxx"
                readonly property bool pasteVideos: xnxx && (!view.connection.browserHistory || job.phase === "browser_list_unavailable")
                readonly property bool privateList: localHistory || xnxx
                readonly property bool needsInput: Boolean(modelData.urlHint)
                    || (localHistory && !view.connection.browserHistory)
                    || (xnxx && !view.connection.browserHistory && modelData.key === "liked")
                readonly property bool missingList: privateList && needsInput && !playlist.text.trim()
                property var choices: []
                function updateChoices() {
                    const incoming = job.choices || []
                    if (incoming.length !== choices.length || incoming.some((name, i) => name !== choices[i]))
                        choices = incoming
                }
                onJobChanged: updateChoices()
                Component.onCompleted: updateChoices()
                Layout.fillWidth: true
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsDivider }
                RowLayout {
                    Layout.fillWidth: true
                    IconImage {
                        readonly property string glyph: view.collectionIcons[sourceRow.modelData.key] || ""
                        source: glyph ? "qrc:/images/graphics/accounts/" + glyph + ".svg" : ""
                        visible: glyph !== ""
                        Layout.preferredWidth: Math.round(18 * page.scale)
                        Layout.preferredHeight: Layout.preferredWidth
                        color: Theme.muted
                        Accessible.ignored: true
                    }
                    Copy { id: sourceName; text: qsTranslate("AccountPage", sourceRow.modelData.label); color: Theme.ink }
                    AppButton {
                        id: load
                        objectName: "accountLoad-" + sourceRow.modelData.key
                        flat: true
                        text: {
                            if (sourceRow.missingList)
                                return sourceRow.xnxx ? qsTr("Enter links") : qsTr("Enter history")
                            if (sourceRow.picker)
                                return sourceRow.choices.length ? qsTr("Refresh list") : qsTr("Browse")
                            switch (sourceRow.modelData.key) {
                            case "liked_images": return qsTr("Load images")
                            case "liked_gifs": return qsTr("Load GIFs")
                            default: return qsTr("Load videos")
                            }
                        }
                        Accessible.name: sourceName.text + " · " + text
                        Accessible.description: resultText.text
                        enabled: !view.bridge.busy && (!sourceRow.modelData.urlHint || playlist.text.trim().length > 0)
                        onClicked: {
                            view.bridge.fetch_account_videos(view.key, sourceRow.modelData.key, playlist.text.trim())
                            if (sourceRow.missingList) playlist.forceActiveFocus()
                            else if (sourceRow.privateList) playlist.clear()
                        }
                    }
                }
                AppComboBox {
                    id: choice
                    objectName: "accountChoice-" + sourceRow.modelData.key
                    Layout.fillWidth: true; visible: sourceRow.picker && count > 0
                    model: sourceRow.choices
                    Accessible.name: sourceName.text
                }
                Copy {
                    visible: choice.visible && sourceRow.modelData.key.endsWith("_albums")
                    text: qsTr("Images over 720 pixels on the shorter side require Premium.")
                }
                AppButton {
                    objectName: "accountLoadChoice-" + sourceRow.modelData.key
                    visible: choice.visible
                    enabled: !view.bridge.busy && choice.currentIndex >= 0
                    text: sourceRow.modelData.key.endsWith("_albums") ? qsTr("Load images")
                        : view.key === "redgifs" ? qsTr("Load media") : qsTr("Load videos")
                    Accessible.name: text + " · " + choice.currentText
                    onClicked: view.bridge.fetch_account_videos(view.key, sourceRow.modelData.key, String(choice.currentIndex))
                }
                Copy {
                    visible: sourceRow.localHistory
                    text: view.connection.browserHistory
                        ? qsTr("Uses the most recently updated YouJizz history in %1.").arg(view.connection.browserHistory)
                        : qsTr("On your computer, open Developer Tools in the YouJizz tab. Copy yjHistory from Session Storage.")
                }
                Section { id: urlLabel; visible: Boolean(sourceRow.modelData.urlHint); text: qsTr("Playlist URL") }
                AppTextField {
                    id: playlist
                    objectName: sourceRow.xnxx ? "accountVideoIds-" + sourceRow.modelData.key
                        : sourceRow.localHistory ? "accountHistoryIds" : "accountPlaylist"
                    visible: sourceRow.pasteVideos || sourceRow.localHistory || Boolean(sourceRow.modelData.urlHint)
                    Layout.fillWidth: true
                    Accessible.name: sourceRow.xnxx ? sourceName.text + " · " + placeholderText
                        : sourceRow.localHistory ? qsTr("YouJizz history from Session Storage") : urlLabel.text
                    placeholderText: sourceRow.xnxx ? (sourceRow.needsInput ? qsTr("Video links or IDs") : qsTr("Video links or IDs (optional)"))
                        : !sourceRow.localHistory ? sourceRow.modelData.urlHint || ""
                        : sourceRow.needsInput ? qsTr("Paste yjHistory")
                        : qsTr("Optional yjHistory from another tab")
                    inputMethodHints: sourceRow.privateList ? Qt.ImhSensitiveData | Qt.ImhNoPredictiveText : Qt.ImhUrlCharactersOnly
                    echoMode: sourceRow.privateList ? TextInput.Password : TextInput.Normal
                    selectByMouse: true; onAccepted: if (load.enabled) load.clicked()
                }
                Copy {
                    id: resultText
                    visible: text.length > 0
                    onTextChanged: function(value) {
                        if (visible && view.activeFocus && sourceRow.job.phase !== "loading" && value)
                            Accessible.announce(value, Accessible.Polite)
                    }
                    text: {
                        switch (sourceRow.job.phase) {
                        case "empty": return qsTr("This list is empty.")
                        case "loading": return view.bridge.preparationStatus
                        case "cancelled": return qsTr("Stopped. Items added: %1").arg(sourceRow.job.count)
                        case "complete": return sourceRow.job.count ? qsTr("Items added: %1").arg(sourceRow.job.count) : qsTr("No items added.")
                        case "partial": return qsTr("Some entries could not be loaded. Items added: %1").arg(sourceRow.job.count)
                        case "input_required":
                            if (!sourceRow.missingList) return ""
                            return sourceRow.xnxx ? qsTr("Paste at least one XNXX video link or ID.")
                                                  : qsTr("Paste the yjHistory list from Session Storage.")
                        case "browser_list_unavailable": return qsTr("Could not read this list. Paste XNXX video links or IDs separated by spaces.")
                        case "history_unavailable": return qsTr("Could not read this tab’s history. Paste the full yjHistory list from Session Storage.")
                        case "invalid": return qsTr("Enter a valid account playlist URL.")
                        case "denied": return qsTr("The provider denied access to this list.")
                        case "limited": return qsTr("The provider is limiting requests. Try again later.")
                        case "failed": return qsTr("This list could not be loaded. Try again.")
                        default: return ""
                        }
                    }
                }
                AppButton {
                    visible: sourceRow.job.phase === "loading"
                    text: qsTr("Cancel loading"); onClicked: view.bridge.cancel_fetching()
                }
            }
        }
    }
}
