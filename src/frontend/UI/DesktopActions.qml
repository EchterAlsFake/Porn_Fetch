import QtQuick
import QtQuick.Controls

Item {
    id: root
    required property var shell
    required property var tabs
    required property var downloads
    required property var accounts
    required property var creators
    required property var settings
    required property var pageHistory
    readonly property int page: shell.showingWebsites ? 7 : tabs.currentIndex
    readonly property string findLabel: find.label
    readonly property string findKeys: find.nativeText
    readonly property string urlKeys: url.nativeText
    readonly property string downloadKeys: startDownloads.nativeText
    readonly property string downloadGroup: qsTr("Queue")
    readonly property string accountGroup: qsTr("Account")
    readonly property string creatorGroup: qsTr("Creators")
    readonly property string navigationGroup: qsTr("Navigation")

    component Command: Shortcut {
        required property string label
        property string group: root.navigationGroup
        property bool available: true
        property bool keyScope: true
        signal run()
        context: Qt.WindowShortcut
        autoRepeat: false
        enabled: available && keyScope && !root.shell.onboardingActive && !picker.visible
        onActivated: run()
    }

    component ButtonCommand: Command {
        required property var button
        label: button.text
        available: button.enabled && button.visible
        onRun: if (available) button.clicked()
    }

    property list<Command> commands: [
        Command { id: find; label: qsTr("Find an action…"); sequence: "Ctrl+K"; onRun: root.present(false) },
        Command {
            id: url; group: root.downloadGroup; label: qsTr("Focus video URL"); sequence: "Ctrl+L"
            onRun: root.focusInput("video")
        },
        Command { group: root.downloadGroup; label: qsTr("Focus model or channel URL"); onRun: root.focusInput("model") },
        Command { group: root.downloadGroup; label: qsTr("Focus playlist URL"); onRun: root.focusInput("playlist") },
        Command { group: root.downloadGroup; label: qsTr("Edit custom title"); onRun: root.focusInput("title") },
        Command {
            group: root.downloadGroup; label: qsTr("Load filters")
            onRun: { shell.openDesktopPage(0); downloads.focusSelection() }
        },
        Command {
            group: root.downloadGroup; label: qsTr("Focus download queue")
            onRun: { shell.openDesktopPage(0); downloads.focusQueue() }
        },
        Command {
            group: root.downloadGroup; label: qsTr("Next download region"); sequence: "F6"
            available: root.page === 0; onRun: downloads.cycleRegion(1)
        },
        Command {
            group: root.downloadGroup; label: qsTr("Previous download region"); sequence: "Shift+F6"
            available: root.page === 0; onRun: downloads.cycleRegion(-1)
        },
        ButtonCommand {
            id: startDownloads; button: downloads.downloadButton; group: root.downloadGroup
            available: root.page === 0 && button.enabled
            sequences: ["Ctrl+Return", "Ctrl+Enter"]
        },
        ButtonCommand {
            button: downloads.selectAllButton; group: root.downloadGroup; sequences: [StandardKey.SelectAll]
            available: root.page === 0 && button.enabled
            keyScope: downloads.queueFocused
        },
        ButtonCommand {
            button: downloads.clearSelectionButton; group: root.downloadGroup; sequence: "Ctrl+Shift+A"
            available: root.page === 0 && button.enabled
            keyScope: downloads.queueFocused
        },
        ButtonCommand { button: downloads.cancelButton; group: root.downloadGroup },
        Command {
            group: root.downloadGroup; label: qsTr("Error details")
            available: root.page === 0 && downloads.rowHasError; onRun: downloads.showCurrentError()
        },
        Command { group: root.downloadGroup; label: qsTr("Open output folder"); onRun: backend.open_output_folder() },
        ButtonCommand {
            button: settings.cleanupButton
            group: qsTr("Settings")
            available: button.enabled
            readonly property string keywords: "cleanup cache"
        },
        ButtonCommand {
            button: settings.logFolderButton
            group: qsTr("Settings")
            available: button.enabled
            readonly property string keywords: qsTr("logs files diagnostics")
        },
        Command {
            label: qsTr("Back"); sequences: [StandardKey.Back]; available: pageHistory.canGoBack
            onRun: pageHistory.step(-1)
        },
        Command {
            label: qsTr("Forward"); sequences: [StandardKey.Forward]; available: pageHistory.canGoForward
            onRun: pageHistory.step(1)
        },
        Command {
            group: root.accountGroup; label: qsTr("Search providers"); sequences: [StandardKey.Find]
            keyScope: root.page === 1
            onRun: { shell.openDesktopPage(1); accounts.focusSearch() }
        },
        Command {
            group: root.accountGroup; label: qsTr("Open selected provider")
            available: root.page === 1 && accounts.selectedKey !== ""; onRun: accounts.openSelected()
        },
        ButtonCommand { group: root.accountGroup; button: accounts.accountPanel.lockButton },
        Command {
            group: root.accountGroup; label: qsTr("Unlock account")
            available: root.page === 1 && accounts.accountPanel.phase === "locked"
            onRun: accounts.openSelected()
        },
        ButtonCommand { group: root.creatorGroup; button: creators.addActionButton; sequence: "Ctrl+N" },
        ButtonCommand { group: root.creatorGroup; button: creators.scanActionButton; sequence: "Ctrl+R" },
        ButtonCommand { group: root.creatorGroup; button: creators.recentActionButton },
        ButtonCommand { group: root.creatorGroup; button: creators.retryActionButton },
        ButtonCommand { group: root.creatorGroup; button: creators.settingsActionButton },
        Command { label: qsTr("Keyboard shortcuts"); sequence: "F1"; onRun: root.present(true) }
    ]

    function focusInput(field) {
        shell.openDesktopPage(0)
        downloads.focusInput(field)
    }

    function present(help) {
        if (shell.onboardingActive || picker.visible) return
        const entries = Array.from(commands).filter(command => help ? command.nativeText : command !== find)
        if (help) {
            for (const [label, keys] of [
                [qsTr("Fetch URL in the focused field"), "Enter"],
                [qsTr("Move between controls"), "Tab / Shift+Tab"],
                [qsTr("Move between queue rows"), "↑ / ↓"],
                [qsTr("Toggle the focused video"), qsTr("Space")]
            ]) entries.push({label, group: downloadGroup, nativeText: keys})
        } else {
            for (let i = 0; i < tabs.count; ++i) {
                entries.push({label: tabs.itemAt(i).Accessible.name,
                              keywords: [qsTr("Downloads"), qsTr("Accounts"), qsTr("Creator library"), qsTr("Statistics"),
                                         "", qsTr("Information"), qsTr("Download manager")][i], group: navigationGroup,
                              available: true, run: () => shell.openDesktopPage(i)})
            }
            entries.push({label: qsTr("Supported websites"), group: navigationGroup,
                          available: true, run: () => shell.openDesktopPage(7)})
            for (let i = 0; i < settings.sectionNames.length; ++i) {
                entries.push({label: settings.sectionNames[i], group: qsTr("Settings"),
                              available: true, run: () => { shell.openDesktopPage(4); settings.section = i }})
            }
            entries.push(...settings.preferenceActions(() => shell.openDesktopPage(4)))
        }
        picker.present(entries, help)
    }

    ActionPicker { id: picker }
}
