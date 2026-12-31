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

    // Leave room for window decorations even on a scaled, single-screen desktop.
    readonly property int usableWidth: screen && screen.width > 0
        ? Math.max(1, Math.min(screen.width, screen.desktopAvailableWidth || screen.width) - 24) : 1350
    readonly property int usableHeight: screen && screen.height > 0
        ? Math.max(1, Math.min(screen.height, screen.desktopAvailableHeight || screen.height) - 48) : 720
    minimumWidth: Math.min(900, usableWidth)
    minimumHeight: Math.min(600, usableHeight)
    width: Math.min(1350, usableWidth)
    height: Math.min(720, usableHeight)

    visible: true
    title: qsTr("Video Downloader")
    property alias safeToClose: shutdownController.safeToClose
    readonly property bool onboardingActive: startup.onboardingActive
    property bool showingWebsites: false

    ServiceTorFailureDialog { id: torFailure; presentationBlocked: startup.blocked }
    GuestLicenseCheck {
        automatic: true
        managingLicense: settingsPage.licenseDialogVisible
        presentationBlocked: !window.active || startup.blocked || torFailure.visible || updateDialog.visible
    }

    ActivityEdge {
        objectName: "activityEdge"
        parent: Overlay.overlay
        anchors.fill: parent
        z: 100
        active: backend.activityActive
        accentColor: Theme.accent
        animationAllowed: window.visibility !== Window.Minimized && window.visibility !== Window.Hidden
    }

    NavigationHistory {
        id: history
        enabled: !startup.blocked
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
            navigation.currentIndex = index
            window.showingWebsites = false
            navigation.itemAt(index).forceActiveFocus(Qt.ShortcutFocusReason)
            if (index === 2) creatorsPage.focusInitial()
        }
    }

    DesktopActions {
        id: actions
        enabled: !startup.blocked
        shell: window
        tabs: navigation
        downloads: downloadsPage
        accounts: accountsPage
        creators: creatorsPage
        settings: settingsPage
        pageHistory: history
    }

    ApplicationStartup {
        id: startup
        migrationDialog: migration
        setupDialog: setupWizard
        shutdown: shutdownController
        onImportRequested: Qt.callLater(function() {
            if (shutdownController.closing) return
            window.openDesktopPage(4)
            settingsPage.manageLicense()
        })
    }

    Component.onCompleted: Qt.callLater(function() {
        startup.begin()
    })

    NetworkMigration {
        id: migration
        settings: appSettings
    }

    FirstRunSetup {
        id: setupWizard
        settings: appSettings
        licenseText: applicationLicenseText
        reportDisclosure: backend.errorReportDisclosure
    }

    ApplicationShutdown {
        id: shutdownController
        targetWindow: window
        backendController: backend
    }

    Connections {
        target: typeof systemNotifier !== "undefined" ? systemNotifier : null
        function onActivated() {
            if (shutdownController.closing) return
            if (!window.onboardingActive) window.openDesktopPage(0)
            window.show()
            window.raise()
            window.requestActivate()
        }
    }

    Connections {
        target: backend

        function onUpdateAvailable(details) {
            if (updateDialog.updateInProgress || shutdownController.closing)
                return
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
            if (startup.shouldShowUpdate(details.automatic))
                updateDialog.open()
        }

        function onUpdateProgress(current, total) {
            // Set the range before the value so ProgressBar does not clamp it.
            updateDialog.totalBytes = total
            updateDialog.downloadedBytes = current
        }

        function onUpdateHandoffStarted() {
            updateDialog.handoffStarted = true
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
        property bool handoffStarted: false
        property bool cancelling: false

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
        closePolicy: updateInProgress ? Popup.NoAutoClose : Popup.CloseOnEscape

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
                font.pixelSize: Math.min(36, 26 * appSettings.font_size / 12)
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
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
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Installed: %1").arg(backend.installed_release)
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        text: updateDialog.entitlementMessage
                        visible: text !== ""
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
                objectName: "updateStatusText"
                Layout.fillWidth: true
                visible: text !== ""
                text: updateDialog.updateInProgress && updateDialog.cancelling
                      ? qsTr("Cancelling…") : updateDialog.statusMessage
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

            AppCheckBox {
                objectName: "hideUpdatePromptsCheckBox"
                Layout.fillWidth: true
                text: qsTr("Hide update dialogs (keep checking for updates)")
                checked: !appSettings.update_prompts
                enabled: !updateDialog.updateInProgress
                onToggled: appSettings.update_prompts = !checked
            }

            RowLayout {
                Layout.fillWidth: true

                Item { Layout.fillWidth: true }

                AppButton {
                    text: qsTr("Later")
                    visible: !updateDialog.updateInProgress
                    onClicked: updateDialog.close()
                }

                AppButton {
                    objectName: "cancelUpdateButton"
                    visible: updateDialog.updateInProgress && !updateDialog.handoffStarted
                    enabled: visible && !updateDialog.cancelling
                    text: qsTr("Cancel download")
                    onClicked: {
                        updateDialog.cancelling = true
                        backend.cancel_update()
                    }
                }

                AppButton {
                    objectName: "installUpdateButton"
                    visible: !updateDialog.updateInProgress || updateDialog.handoffStarted
                    text: updateDialog.updateInProgress ? qsTr("Preparing update…")
                          : updateDialog.installAllowed ? qsTr("Update now") : qsTr("Open release page ↗")
                    enabled: !updateDialog.updateInProgress
                    highlighted: true
                    onClicked: {
                        if (!updateDialog.installAllowed) {
                            Qt.openUrlExternally(updateDialog.releaseUrl)
                            return
                        }
                        updateDialog.handoffStarted = false
                        updateDialog.cancelling = false
                        updateDialog.downloadedBytes = 0
                        updateDialog.totalBytes = 0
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
        enabled: visible && !shutdownController.closing
        anchors.fill: parent
        anchors.margins: 8
        spacing: 6

        RowLayout {
            Layout.fillWidth: true
            TabBar {
                id: navigation
                objectName: "mainNavigation"
                font.pointSize: Math.min(22, appSettings.font_size)
                onCurrentIndexChanged: window.showingWebsites = false

                Layout.fillWidth: true
                Layout.minimumWidth: 0

                // Re-evaluate the fit when the font or translated tab labels change.
                readonly property real widestLabel: {
                    let widest = 0
                    for (let i = 0; i < count; ++i) {
                        const tab = itemAt(i)
                        if (tab) widest = Math.max(widest, tab.caption.advanceWidth)
                    }
                    return widest
                }
                readonly property bool captions: width / count >= widestLabel + 52
                component Destination: TabButton {
                    id: destination
                    Material.accent: Theme.accentText(Theme.background)
                    readonly property TextMetrics caption: TextMetrics {
                        text: destination.text
                        font: destination.font
                    }
                    Accessible.name: text
                    icon.width: 26
                    icon.height: 26
                    leftPadding: 6
                    rightPadding: 6
                    spacing: 6
                    icon.color: "transparent"
                    display: navigation.captions ? AbstractButton.TextBesideIcon
                           : navigation.width / navigation.count >= navigation.widestLabel + 16
                             ? AbstractButton.TextUnderIcon : AbstractButton.IconOnly
                    ToolTip.visible: display === AbstractButton.IconOnly && (hovered || visualFocus)
                    ToolTip.delay: 500
                    ToolTip.timeout: 1500
                    ToolTip.text: text
                    onClicked: window.showingWebsites = false
                }
                Destination { text: qsTr("Queue"); icon.source: "qrc:/navigation/queue.svg" }
                Destination { text: qsTr("Account"); icon.source: "qrc:/navigation/account.svg" }
                Destination {
                    objectName: "creatorsTab"
                    text: qsTr("Creators")
                    icon.source: "qrc:/navigation/creators.svg"
                    Keys.onReturnPressed: clicked()
                    Keys.onEnterPressed: clicked()
                    Keys.onSelectPressed: clicked()
                    onClicked: {
                        navigation.currentIndex = 2
                        Qt.callLater(function() { creatorsPage.focusInitial() })
                    }
                }
                Destination { text: qsTr("Insights"); icon.source: "qrc:/navigation/insights.svg" }
                Destination { objectName: "settingsTab"; text: qsTr("Settings"); icon.source: "qrc:/navigation/settings.svg" }
                Destination { text: qsTr("About"); icon.source: "qrc:/navigation/about.svg" }
                Destination {
                    objectName: "downloadManagerTab"
                    text: qsTr("Transfers")
                    icon.source: "qrc:/navigation/transfers.svg"
                }
            }
            ToolButton {
                objectName: "findActionButton"
                icon.source: "qrc:/navigation/search.svg"
                icon.color: "transparent"
                display: AbstractButton.IconOnly
                Accessible.name: actions.findLabel
                ToolTip.visible: hovered || visualFocus
                ToolTip.text: actions.findLabel + "  " + actions.findKeys
                onClicked: actions.present(false)
            }
            NotificationPanel {
                id: activity
                canRestart: true
                blocked: startup.blocked || torFailure.visible || updateDialog.visible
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
                onWebsitesRequested: window.openDesktopPage(7)
                onShortcutsRequested: actions.present(true)
            }

            AccountPage {
                id: accountsPage
                backendController: backend
            }

            StatisticsPage {
                onHistoryRequested: { window.openDesktopPage(4); settingsPage.openHistory() }
                onRestartRequested: activity.offerRestart()
                onTransfersRequested: window.openDesktopPage(6)
            }

            SettingsPage { id: settingsPage; onRestartRequested: activity.offerRestart() }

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
            DownloadManagerPage {
                cleanupOnStop: downloadsPage.cleanupOnStop
                onQueueRequested: { window.openDesktopPage(0); downloadsPage.focusInput("video") }
            }
            CreatorsPage { id: creatorsPage; onWebsitesRequested: window.openDesktopPage(7) }
            SupportedWebsitesPage {
                id: websitesPage
                onBackRequested: {
                    history.step(-1)
                    navigation.currentItem.forceActiveFocus(Qt.BacktabFocusReason)
                }
            }
        }

        StatusStrip {
            Layout.fillWidth: true
            Layout.leftMargin: 6
            Layout.rightMargin: 6
            queueVisible: navigation.currentIndex === 0 && !window.showingWebsites
        }
    }
}
