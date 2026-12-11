// qml/Main.qml

import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: window
    LayoutMirroring.enabled: Qt.application.layoutDirection === Qt.RightToLeft
    LayoutMirroring.childrenInherit: true
    palette.window: Theme.background
    palette.windowText: Theme.ink
    palette.text: Theme.ink
    palette.base: Theme.background
    palette.button: Theme.surface
    palette.buttonText: Theme.ink
    palette.placeholderText: Theme.muted
    palette.highlight: Theme.accent
    palette.highlightedText: Theme.selectionInk
    palette.mid: Theme.outline
    palette.disabled.text: Theme.disabledInk
    palette.disabled.buttonText: Theme.disabledInk
    font.pointSize: appSettings.font_size
    Material.theme: appSettings.dark_mode ? Material.Dark : Material.Light
    Material.accent: Theme.accent
    Material.foreground: Theme.ink
    Material.background: Theme.background

    background: Rectangle { color: Theme.background }

    width: 1350
    height: 720
    minimumWidth: 900
    minimumHeight: 600

    visible: true
    title: qsTr("Video Downloader")
    property alias safeToClose: shutdownController.safeToClose
    property bool startupContinued: false
    property bool showingWebsites: false
    readonly property bool onboardingActive: setupWizard.active

    ServiceTorFailureDialog { presentationBlocked: window.onboardingActive }

    ActivityEdge {
        objectName: "activityEdge"
        parent: Overlay.overlay
        anchors.fill: parent
        z: 100
        enabled: appSettings.activity_glow_enabled && !appSettings.reduced_motion
        active: backend.activityActive
        accentColor: appSettings.accent_color || "#6366f1"
        animationAllowed: window.visibility !== Window.Minimized && window.visibility !== Window.Hidden
    }

    NavigationHistory {
        id: history
        enabled: !window.onboardingActive
        location: ({
            page: window.showingWebsites ? 7 : navigation.currentIndex,
            section: !window.showingWebsites && navigation.currentIndex === 4 ? settingsPage.section : -1,
            provider: !window.showingWebsites && navigation.currentIndex === 1 && accountsPage.narrow && accountsPage.showDetail ? accountsPage.selectedKey : "",
            creator: !window.showingWebsites && navigation.currentIndex === 2 ? creatorsPage.selectedId : ""
        })
        onRestore: function(destination) {
            if (destination.page !== 7) navigation.currentIndex = destination.page
            window.showingWebsites = destination.page === 7
            if (destination.page === 1 && accountsPage.narrow) accountsPage.restoreProvider(destination.provider)
            if (destination.page === 4) settingsPage.section = destination.section
            if (destination.page === 2) creatorsPage.restoreSource(destination.creator)
        }
    }

    function openDesktopPage(index) {
        if (index === 7) {
            window.showingWebsites = true
            websitesPage.focusInitial()
        } else {
            window.showingWebsites = false
            navigation.currentIndex = index
            navigation.itemAt(index).forceActiveFocus(Qt.ShortcutFocusReason)
            if (index === 2) creatorsPage.focusInitial()
        }
    }

    DesktopActions {
        id: actions
        shell: window
        tabs: navigation
        downloads: downloadsPage
        accounts: accountsPage
        creators: creatorsPage
        settings: settingsPage
        pageHistory: history
    }

    function continueStartup() {
        if (startupContinued)
            return
        if (appSettings.smoke_test || !appSettings.setup_completed) return
        startupContinued = true
        backend.start_configured_services()
        if (appSettings.update_checks)
            backend.check_for_updates_background()
    }

    Component.onCompleted: Qt.callLater(function() {
        if (!setupWizard.begin()) window.continueStartup()
    })

    FirstRunSetup {
        id: setupWizard
        settings: appSettings
        licenseText: applicationLicenseText
        reportDisclosure: backend.errorReportDisclosure
        onFinished: window.continueStartup()
        onQuitRequested: backend.initiate_shutdown()
    }

    ApplicationShutdown {
        id: shutdownController
        targetWindow: window
        backendController: backend
    }

    Connections {
        target: typeof systemNotifier !== "undefined" ? systemNotifier : null
        function onActivated() { navigation.currentIndex = 0; window.show(); window.raise(); window.requestActivate() }
    }

    Connections {
        target: backend

        function onUpdateAvailable(details) {
            updateDialog.version = (details.version || "") + " " + (details.channel || "")
            updateDialog.downloadSize = details.download_size || 0
            updateDialog.installAllowed = details.install_allowed === true
            updateDialog.entitlementMessage = details.entitlement_message || ""
            updateDialog.releaseUrl = details.release_url || ""
            updateDialog.importantInfo = details.important_info || ""
            // Clear old notes before switching between HTML and Markdown.
            updateDialog.changelog = ""
            updateDialog.changelogFormat = details.changelog_format || "html"
            updateDialog.changelog = details.changelog || ""
            updateDialog.updateInProgress = false
            updateDialog.statusMessage = ""
            updateDialog.downloadedBytes = 0
            updateDialog.totalBytes = 0
            if (!details.automatic || appSettings.update_prompts)
                updateDialog.open()
        }

        function onUpdateProgress(current, total) {
            // Set the range before the value so ProgressBar does not clamp it.
            updateDialog.totalBytes = total
            updateDialog.downloadedBytes = current
        }

        function onUpdateStatus(status) {
            updateDialog.statusMessage = status
        }

        function onUpdateFinished() {
            updateDialog.updateInProgress = false
        }

    }

    Dialog {
        id: updateDialog
        ContrastPopupBackground { popup: updateDialog }
        objectName: "updateDialog"

        property bool installAllowed: false
        property string entitlementMessage: ""
        property string version: ""
        property real downloadSize: 0
        property string releaseUrl: ""
        property string importantInfo: ""
        property string changelog: ""
        property string changelogFormat: "html"
        property string statusMessage: ""
        property real downloadedBytes: 0
        property real totalBytes: 0
        property bool updateInProgress: false

        function formatBytes(bytes) {
            if (!bytes || bytes <= 0)
                return "0 B"
            var units = ["B", "KiB", "MiB", "GiB"]
            var unit = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
            return (bytes / Math.pow(1024, unit)).toFixed(unit === 0 ? 0 : 1) + " " + units[unit]
        }

        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(window.width - 48, 820)
        height: Math.min(window.height - 48, 640)
        modal: true
        focus: true
        padding: 20
        closePolicy: Popup.NoAutoClose

        background: Rectangle {
            radius: 12
            color: Theme.surface
            border.color: Theme.outline
            border.width: 1
        }

        contentItem: ColumnLayout {
            spacing: 14

            Label {
                Layout.fillWidth: true
                text: qsTr("Update available")
                color: Theme.accent
                font.pixelSize: 26 * appSettings.font_size / 12
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
            }

            Label {
                Layout.fillWidth: true
                text: qsTr("Installed: %1").arg(backend.installed_release)
                wrapMode: Text.Wrap
            }
            Label {
                Layout.fillWidth: true
                text: updateDialog.entitlementMessage
                wrapMode: Text.WordWrap
                color: Theme.ink
            }
            Label {
                objectName: "updateDownloadSizeText"
                Layout.fillWidth: true
                text: updateDialog.downloadSize > 0
                    ? qsTr("Download size: %1").arg(updateDialog.formatBytes(updateDialog.downloadSize))
                    : qsTr("Download size: unavailable")
                wrapMode: Text.WordWrap
                color: Theme.ink
            }
            SmoothScrollView {
                id: updateScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                // Keep wrapping stable when the scrollbar appears.
                rightPadding: ScrollBar.vertical.width + 6
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                ColumnLayout {
                    width: Math.max(1, updateScroll.availableWidth)
                    spacing: 14

                    RowLayout {
                        Layout.fillWidth: true

                        Label {
                            text: qsTr("Version:")
                            color: Theme.accent
                            font.bold: true
                        }

                        Label {
                            Layout.fillWidth: true
                            text: updateDialog.version
                            color: Theme.ink
                        }
                    }

                    Label {
                        visible: updateDialog.importantInfo !== ""
                        text: qsTr("Important Info:")
                        color: Theme.accent
                        font.bold: true
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: updateDialog.importantInfo !== ""
                        text: updateDialog.importantInfo
                        color: Theme.ink
                        textFormat: Text.RichText
                        wrapMode: Text.Wrap
                        onLinkActivated: (link) => Qt.openUrlExternally(link)
                    }

                    Label {
                        text: qsTr("Changelog:")
                        color: Theme.accent
                        font.bold: true
                    }

                    TextArea {
                        id: changelogText
                        objectName: "updateChangelogText"
                        Layout.fillWidth: true
                        text: updateDialog.changelog
                        color: Theme.ink
                        textFormat: updateDialog.changelogFormat === "markdown" ? TextEdit.MarkdownText : TextEdit.RichText
                        // Use native glyph rendering for long formatted notes.
                        renderType: TextEdit.NativeRendering
                        readOnly: true
                        selectByMouse: true
                        wrapMode: TextEdit.Wrap
                        background: null
                        onLinkActivated: (link) => Qt.openUrlExternally(link)
                    }
                }
            }

            ProgressBar {
                Layout.fillWidth: true
                visible: updateDialog.updateInProgress || updateDialog.downloadedBytes > 0
                from: 0
                to: updateDialog.totalBytes > 0 ? updateDialog.totalBytes : 1
                value: updateDialog.downloadedBytes
                indeterminate: updateDialog.updateInProgress && updateDialog.totalBytes <= 0
            }

            Label {
                Layout.fillWidth: true
                visible: text !== ""
                text: updateDialog.statusMessage
                color: Theme.ink
                wrapMode: Text.Wrap
            }

            Label {
                Layout.fillWidth: true
                visible: updateDialog.totalBytes > 0
                text: updateDialog.formatBytes(updateDialog.downloadedBytes)
                      + " / " + updateDialog.formatBytes(updateDialog.totalBytes)
                color: Theme.ink
                horizontalAlignment: Text.AlignRight
            }

            CheckBox {
                objectName: "hideUpdatePromptsCheckBox"
                Layout.fillWidth: true
                text: qsTr("Don't show update dialogs again")
                checked: !appSettings.update_prompts
                enabled: !updateDialog.updateInProgress
                onToggled: appSettings.update_prompts = !checked
            }

            RowLayout {
                Layout.fillWidth: true

                Item { Layout.fillWidth: true }

                AppButton {
                    text: qsTr("Later")
                    enabled: !updateDialog.updateInProgress
                    onClicked: updateDialog.close()
                }

                AppButton {
                    objectName: "installUpdateButton"
                    text: updateDialog.updateInProgress ? qsTr("Preparing update…")
                          : updateDialog.installAllowed ? qsTr("Update now") : qsTr("Open downloads")
                    enabled: !updateDialog.updateInProgress
                    highlighted: true
                    onClicked: {
                        if (!updateDialog.installAllowed) {
                            Qt.openUrlExternally(updateDialog.releaseUrl)
                            return
                        }
                        updateDialog.updateInProgress = true
                        updateDialog.statusMessage = qsTr("Starting update…")
                        backend.auto_update()
                    }
                }
            }
        }
    }

    ColumnLayout {
        visible: !window.onboardingActive
        enabled: visible
        anchors.fill: parent
        anchors.margins: 8
        spacing: 6

        RowLayout {
            Layout.fillWidth: true
            TabBar {
                id: navigation
                objectName: "mainNavigation"
                onCurrentIndexChanged: window.showingWebsites = false

                Layout.fillWidth: true

                TabButton {
                    Accessible.name: qsTr("Downloads")
                    onClicked: window.showingWebsites = false
                    icon.source: "qrc:/images/graphics/download.svg"
                    icon.width: 24
                    icon.height: 24
                    icon.color: "transparent"
                    display: AbstractButton.IconOnly
                }

                TabButton {
                    Accessible.name: qsTr("Account")
                    onClicked: window.showingWebsites = false
                    icon.source: "qrc:/images/graphics/account.svg"
                    icon.width: 24
                    icon.height: 24
                    icon.color: "transparent"
                    display: AbstractButton.IconOnly
                }

                TabButton {
                    objectName: "creatorsTab"
                    text: qsTr("Creators")
                    display: window.width < 1150 ? AbstractButton.IconOnly : AbstractButton.TextBesideIcon
                    icon.source: "qrc:/images/graphics/creators.svg"
                    icon.width: 24
                    icon.height: 24
                    icon.color: Theme.ink
                    ToolTip.visible: hovered
                    ToolTip.text: Accessible.name
                    Accessible.name: qsTr("Creator library")
                    Keys.onReturnPressed: clicked()
                    Keys.onEnterPressed: clicked()
                    Keys.onSelectPressed: clicked()
                    onClicked: {
                        navigation.currentIndex = 2
                        window.showingWebsites = false
                        Qt.callLater(function() { creatorsPage.focusInitial() })
                    }
                }

                TabButton {
                    Accessible.name: qsTr("Statistics")
                    onClicked: window.showingWebsites = false
                    icon.source: "qrc:/images/graphics/database.svg"
                    icon.width: 24
                    icon.height: 24
                    icon.color: "transparent"
                    display: AbstractButton.IconOnly
                }

                TabButton {
                    objectName: "settingsTab"
                    Accessible.name: qsTr("Settings")
                    onClicked: window.showingWebsites = false
                    icon.source: "qrc:/images/graphics/settings.svg"
                    icon.width: 24
                    icon.height: 24
                    icon.color: "transparent"
                    display: AbstractButton.IconOnly
                }

                TabButton {
                    Accessible.name: qsTr("Information")
                    onClicked: window.showingWebsites = false
                    icon.source: "qrc:/images/graphics/information.svg"
                    icon.width: 24
                    icon.height: 24
                    icon.color: "transparent"
                    display: AbstractButton.IconOnly
                }

                TabButton {
                    objectName: "downloadManagerTab"
                    onClicked: window.showingWebsites = false
                    text: qsTr("Manager")
                    icon.source: "qrc:/images/graphics/download.svg"
                    icon.color: Theme.ink
                    display: window.width < 1150 ? AbstractButton.IconOnly : AbstractButton.TextBesideIcon
                    Accessible.name: qsTr("Download manager")
                    ToolTip.visible: hovered
                    ToolTip.text: Accessible.name
                }
            }
            ToolButton {
                objectName: "findActionButton"
                icon.source: "qrc:/images/graphics/search.svg"
                icon.color: Theme.ink
                display: AbstractButton.IconOnly
                Accessible.name: actions.findLabel
                ToolTip.visible: hovered
                ToolTip.text: actions.findLabel + "  " + actions.findKeys
                onClicked: actions.present(false)
            }
            NotificationPanel {
                blocked: window.onboardingActive
            }
            AppButton {
                id: websitesButton
                text: qsTr("Supported websites")
                highlighted: window.showingWebsites
                onClicked: {
                    window.showingWebsites = true
                    Qt.callLater(function() { websitesPage.focusInitial() })
                }
            }
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true

            // Preserve page identities while placing Creators beside Account.
            currentIndex: window.showingWebsites ? 7 : [0, 1, 6, 2, 3, 4, 5][navigation.currentIndex]

            DownloadsPage {
                id: downloadsPage
                urlShortcut: actions.urlKeys
                downloadShortcut: actions.downloadKeys
                onShortcutsRequested: actions.present(true)
            }

            AccountPage {
                id: accountsPage
                backendController: backend
            }

            StatisticsPage {
            }

            SettingsPage { id: settingsPage }

            Item {
                InfoPage {
                    anchors.fill: parent
                    visible: !appSettings.anonymous_mode
                }

                Label {
                    anchors.centerIn: parent
                    text: qsTr("Widget is hidden due to your privacy settings...")
                    font.pixelSize: appSettings.font_size
                    visible: appSettings.anonymous_mode
                }

            }
            DownloadManagerPage {}
            CreatorsPage { id: creatorsPage }
            SupportedWebsitesPage {
                id: websitesPage
                onBackRequested: {
                    history.step(-1)
                    websitesButton.forceActiveFocus(Qt.BacktabFocusReason)
                }
            }
        }
    }
}
