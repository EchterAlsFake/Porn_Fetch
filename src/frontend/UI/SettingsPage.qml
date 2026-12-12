import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Templates as T
import QtQuick.Layouts
import QtQuick.Controls.Material

Pane {
    font.pointSize: androidLayoutMode ? Math.max(12, appSettings.font_size) : appSettings.font_size
    id: window
    property alias section: stackLayout.currentIndex
    readonly property bool materialStyle: appSettings.core_style === "Material"
    readonly property bool compact: width < 830 || appSettings.font_size > 15
    signal restartRequested()
    function openHistory() {
        section = 0
        Qt.callLater(function() {
            historySwitch.forceActiveFocus(Qt.ShortcutFocusReason)
            scrollviewVideo.reveal(historySwitch)
        })
    }
    function manageLicense() {
        section = 5
        licenseDialog.open()
    }
    readonly property bool androidLayoutMode: Qt.platform.os === "android"
                                              || (typeof androidLayout !== "undefined" && androidLayout)

    // Use the existing editor labels so changing a preference also updates action search.
    function preferenceActions(openPage) {
        const actions = []
        function collect(item, sectionIndex, scroll, label) {
            if (item instanceof HelpButton || item instanceof T.Label
                    || (item instanceof LightThemeBrightness && appSettings.dark_mode)) return
            if (item instanceof T.TextField || item instanceof T.ComboBox || item instanceof T.SpinBox || item instanceof T.Slider
                    || item instanceof T.AbstractButton) {
                // Search takes the user to an editor. Never expose a maintenance button as a preference.
                if (item instanceof T.AbstractButton && !item.checkable) return
                const name = label || item.Accessible.name || (item instanceof T.AbstractButton ? item.text : "")
                if (name) actions.push({
                    label: name, group: sectionNames[sectionIndex],
                    keywords: [item.Accessible.name,
                        item === historySwitch ? qsTr("track tracking history local PocketBase") : "",
                        item.objectName === "darkModeSwitch" ? qsTr("theme dark light colors") : ""].join(" "),
                    available: item.enabled,
                    run: () => {
                        openPage()
                        section = sectionIndex
                        Qt.callLater(() => {
                            if (!item.visible || !item.enabled) return
                            item.forceActiveFocus(Qt.ShortcutFocusReason)
                            const flick = scroll.contentItem
                            const y = item.mapToItem(flick.contentItem, 0, 0).y
                            Qt.callLater(() => scroll.reveal(item))
                            flick.contentY = Math.max(0, Math.min(y - 16, flick.contentHeight - flick.height))
                        })
                    }
                })
                return
            }
            if (item instanceof Preference) label = item.label
            for (const child of item.children) collect(child, sectionIndex, scroll, label)
        }
        for (let i = 0; i < stackLayout.count; ++i) {
            const scroll = stackLayout.itemAt(i)
            for (const group of scroll.groups) {
                if (group instanceof LibraryExportSettings && appSettings.library_export_supported && !window.androidLayoutMode) {
                    collect(group.contentItem, i, scroll, "")
                } else if (group instanceof SettingsGroup) {
                    for (const control of group.controls) {
                        if (control.children !== undefined) collect(control, i, scroll, "")
                    }
                }
            }
        }
        return actions
    }

    component DecimalSpinBox: AppSpinBox {
        property int decimals: 2
        property real realFrom: 0
        property real realTo: 100
        property real realStepSize: 0.1
        property real realValue: 0
        readonly property real factor: Math.pow(10, decimals)

        signal realValueModified(real newValue)

        editable: true
        from: Math.round(realFrom * factor)
        to: Math.round(realTo * factor)
        stepSize: Math.max(1, Math.round(realStepSize * factor))
        value: Math.round(realValue * factor)

        textFromValue: function(value, locale) {
            return Number(value / factor).toLocaleString(locale, "f", decimals)
        }

        valueFromText: function(text, locale) {
            return Math.round(Number.fromLocaleString(locale, text) * factor)
        }

        onValueModified: realValueModified(value / factor)
    }

    Dialogs.FolderDialog {
        id: outputFolderDialog
        objectName: "outputFolderDialog"

        title: qsTr("Choose video output folder")
        currentFolder: appSettings.path_to_file_url(appSettings.output_path)

        onAccepted: {
            var chosen = (selectedFolder && selectedFolder.toString() !== "") ? selectedFolder : currentFolder
            var selectedPath = appSettings.local_path_from_url(chosen)
            if (selectedPath !== "")
                appSettings.output_path = selectedPath
        }
    }

    Dialogs.FolderDialog {
        id: pocketbaseFolderDialog
        objectName: "pocketbaseFolderDialog"

        title: qsTr("Choose a PocketBase data folder")
        acceptLabel: qsTr("Use Folder")
        currentFolder: appSettings.parent_directory_url(appSettings.pocketbase_data_path)

        onAccepted: {
            var chosen = (selectedFolder && selectedFolder.toString() !== "") ? selectedFolder : currentFolder
            var selectedPath = appSettings.local_path_from_url(chosen)
            if (selectedPath !== "")
                appSettings.pocketbase_data_path = selectedPath
        }
    }

    Dialog {
        id: licenseDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(window.width - 24, 540)
        height: Math.min(window.height - 24, 660)
        title: qsTr("Manage license")
        focus: true
        modal: true
        standardButtons: Dialog.Close
        ContrastPopupBackground { popup: licenseDialog }
        contentItem: SmoothScrollView {
            clip: true
            LicenseWidget { width: parent.width; height: implicitHeight }
        }
    }

    ProxyWindow {
        id: proxyWindow
        objectName: "proxyWindow"

        onProxyTestRequested: function(proxyUrl, verifySsl) {
            backend.testProxy(proxyUrl, verifySsl)
        }
        onProxyAccepted: function(proxyUrl, verifySsl) {
            backend.applyProxy(proxyUrl, verifySsl)
        }
        onProxyDisabled: backend.applyProxy("", true)
    }

    Connections {
        target: backend

        function onProxyTestSucceeded(proxyUrl, stats) {
            proxyWindow.showTestSuccess(proxyUrl, stats)
        }

        function onProxyTestFailed(proxyUrl, message) {
            proxyWindow.showTestFailure(proxyUrl, message)
        }

        function onProxySslError(proxyUrl, message) {
            proxyWindow.showSslWarning(proxyUrl, message)
        }
    }
    readonly property var sectionNames: [qsTr("Downloads"), qsTr("Performance"), qsTr("System & data"),
                                         qsTr("Privacy & network"), qsTr("Appearance"), qsTr("License")]
    readonly property var sectionIcons: ["settings/video.svg", "settings/gauge.svg", "settings/settings.svg",
                                         "settings/shield.svg", "settings/palette.svg", "lock.png"]

    padding: 0
    background: Rectangle { radius: 12; color: Theme.settingsCanvas }

    component SectionLink: SettingsDestination {
        required property int sectionIndex
        text: window.sectionNames[sectionIndex]
        icon.source: "qrc:/images/graphics/" + window.sectionIcons[sectionIndex]
        highlighted: stackLayout.currentIndex === sectionIndex
        onClicked: stackLayout.currentIndex = sectionIndex
    }

    component SettingsScroll: SmoothScrollView {
        id: scroll
        default property alias groups: body.data
        function reveal(item) {
            if (!item || !visible) return
            const flick = contentItem
            let parent = item
            while (parent && parent !== body) parent = parent.parent
            if (!parent) return
            const y = item.mapToItem(flick.contentItem, 0, 0).y
            const target = Math.min(y - 12, Math.max(flick.contentY, y + item.height + 12 - flick.height))
            flick.contentY = Math.max(0, Math.min(target, flick.contentHeight - flick.height))
        }
        onHeightChanged: Qt.callLater(function() {
            if (scroll.visible && scroll.Window.window) scroll.reveal(scroll.Window.window.activeFocusItem)
        })
        property Connections focusTracker: Connections {
            target: scroll.Window.window
            function onActiveFocusItemChanged() {
                if (scroll.visible) scroll.reveal(scroll.Window.window.activeFocusItem)
            }
        }
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ColumnLayout {
            id: body
            width: scroll.availableWidth
            spacing: 20
        }
    }

    component Preference: ColumnLayout {
        id: row
        property string label: ""
        property string helpText: ""
        default property alias editor: field.data
        Layout.fillWidth: true
        spacing: 0
        Label {
            visible: row.label !== ""
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: row.label
            color: Theme.ink
            wrapMode: Text.Wrap
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 4
            RowLayout {
                id: field
                Layout.fillWidth: true
                Layout.minimumWidth: 0
            }
            SettingsHelp {
                visible: row.helpText !== ""
                helpText: row.helpText
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        anchors.margins: window.compact ? 14 : 24
        spacing: 24
        ColumnLayout {
            visible: !window.compact
            Layout.preferredWidth: Math.max(224, appSettings.font_size * 18)
            Layout.minimumWidth: Layout.preferredWidth
            Layout.maximumWidth: Layout.preferredWidth
            Layout.fillHeight: true
            spacing: 12
            Label {
                Layout.leftMargin: 12
                text: qsTr("Settings")
                font.pixelSize: Math.round(23 * appSettings.font_size / 12)
                font.weight: Font.DemiBold
                color: Theme.ink
                Accessible.role: Accessible.Heading
            }
            SmoothScrollView {
                id: sidebarScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ColumnLayout {
                    width: sidebarScroll.availableWidth
                    spacing: 2
                    SectionLink { sectionIndex: 0 }
                    SectionLink { sectionIndex: 4 }
                    SectionLink { sectionIndex: 3 }
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.margins: 10
                        implicitHeight: 1
                        color: Theme.settingsDivider
                    }
                    SectionLink { sectionIndex: 1 }
                    SectionLink { sectionIndex: 2 }
                    SectionLink { sectionIndex: 5 }
                }
            }
        }
        Rectangle {
            visible: !window.compact
            Layout.fillHeight: true
            implicitWidth: 1
            color: Theme.settingsDivider
        }
        ColumnLayout {
            Layout.fillHeight: true
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 16
            RowLayout {
                Layout.fillWidth: true
                visible: window.compact
                AppComboBox {
                objectName: "settingsSectionSelector"
                font.pointSize: Math.min(22, appSettings.font_size)
                Layout.minimumWidth: 80
                Layout.fillWidth: true
                Accessible.name: qsTr("Settings sections")
                model: window.sectionNames
                currentIndex: stackLayout.currentIndex
                onActivated: function(index) { stackLayout.currentIndex = index }
                }
                AppButton {
                    objectName: "resetTextSizeButton"
                    visible: appSettings.font_size !== 12
                    font.pointSize: Math.min(18, appSettings.font_size)
                    text: qsTr("Reset text size (%1)").arg(appSettings.font_size)
                    onClicked: appSettings.font_size = 12
                }
            }
            Label {
                visible: !window.compact
                Layout.fillWidth: true
                text: window.sectionNames[stackLayout.currentIndex]
                font.pixelSize: Math.round(28 * appSettings.font_size / 12)
                font.weight: Font.DemiBold
                color: Theme.ink
                wrapMode: Text.Wrap
                Accessible.role: Accessible.Heading
            }
            AppButton {
                objectName: "settingsRestartNotice"
                Layout.fillWidth: true
                visible: typeof noticeCenter !== "undefined" && noticeCenter.restartRequired
                text: qsTr("Restart to apply changes…")
                font.pointSize: Math.min(20, appSettings.font_size)
                onClicked: window.restartRequested()
            }
            StackLayout {
                id: stackLayout
                objectName: "settingsStack"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.fillHeight: true
                SettingsScroll {
                    id: scrollviewVideo
                    SettingsGroup {
                        heading: qsTr("Download defaults")
                        Preference {
                            label: qsTr("Default quality")
                            helpText: AppStrings.videoQualityHelp
                            AppComboBox {
                                id: defaultQualityCombo
                                objectName: "defaultQualityCombo"
                                Accessible.name: qsTr("Quality")
                                Accessible.description: AppStrings.videoQualityHelp
                                Layout.fillWidth: true
                                model: [qsTr("Best available"), qsTr("Middle quality"), qsTr("Lowest quality"), "2160p", "1440p", "1080p", "720p", "540p", "480p", "360p", "250p", "240p", "144p"]
                                currentIndex: appSettings.quality

                                function qualityRequiresLicense(index) {
                                    return index === 0 || index === 1
                                            || index === 3 || index === 4 || index === 5
                                }

                                onActivated: (index) => {
                                    if (qualityRequiresLicense(index)
                                            && !(bridge && bridge.isPremium)) {
                                        currentIndex = Qt.binding(function() {
                                            return appSettings.quality
                                        })
                                        return
                                    }
                                    backend.set_default_quality(index)
                                }

                                delegate: ItemDelegate {
                                    id: qualityDelegate
                                    width: defaultQualityCombo.width
                                    highlighted: defaultQualityCombo.highlightedIndex === index
                                    readonly property bool qualityLocked:
                                        defaultQualityCombo.qualityRequiresLicense(index)
                                        && !(bridge && bridge.isPremium)
                                    enabled: !qualityLocked

                                    contentItem: RowLayout {
                                        Label {
                                            Layout.fillWidth: true
                                            text: modelData
                                            color: window.materialStyle
                                                   ? (qualityDelegate.enabled
                                                      ? qualityDelegate.Material.foreground
                                                      : qualityDelegate.Material.hintTextColor)
                                                   : (qualityDelegate.enabled
                                                      ? qualityDelegate.palette.text
                                                      : qualityDelegate.palette.mid)
                                            verticalAlignment: Text.AlignVCenter
                                        }

                                        Image {
                                            source: "qrc:/images/graphics/lock.png"
                                            visible: qualityDelegate.qualityLocked
                                            Layout.preferredWidth: 16
                                            Layout.preferredHeight: 16
                                            fillMode: Image.PreserveAspectFit
                                            Layout.alignment: Qt.AlignVCenter
                                        }
                                    }
                                }
                            }
                        }
                        Preference {
                            label: qsTr("Save videos to")
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                AppTextField {
                                    id: outputPathInput
                                    objectName: "outputPathInput"
                                    Accessible.name: qsTr("Output Path")
                                    Accessible.description: qsTr("Directory where downloaded videos are saved")
                                    Layout.fillWidth: true
                                    readOnly: window.androidLayoutMode
                                    echoMode: appSettings.anonymous_mode ? TextInput.Password : TextInput.Normal
                                    text: appSettings.resolved_path(appSettings.output_path)
                                    onEditingFinished: {
                                        const value = text.trim()
                                        if (value && value !== appSettings.resolved_path(appSettings.output_path))
                                            appSettings.output_path = value
                                        text = Qt.binding(() => appSettings.resolved_path(appSettings.output_path))
                                    }
                                }
                                AppButton {
                                    Accessible.name: qsTr("Choose video output folder")
                                    Layout.fillWidth: false
                                    visible: !window.androidLayoutMode
                                    text: qsTr("Change…")
                                    onClicked: outputFolderDialog.open()
                                }
                                AppButton {
                                    text: qsTr("Open")
                                    visible: !window.androidLayoutMode
                                    onClicked: backend.open_output_folder()
                                }
                            }
                        }
                        Preference {
                            helpText: AppStrings.skipExistingFilesHelp
                            AppCheckBox {
                                objectName: "skipExistingFilesCheckBox"
                                Accessible.name: qsTr("Skip existing files")
                                Accessible.description: AppStrings.skipExistingFilesHelp
                                Layout.fillWidth: true
                                text: qsTr("Skip existing files")
                                checked: appSettings.skip_existing_files
                                onToggled: appSettings.skip_existing_files = checked
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Video preferences")
                        Preference {
                            label: qsTr("Model videos")
                            helpText: AppStrings.modelVideosHelp
                            AppComboBox {
                                objectName: "modelVideosCombo"
                                Accessible.name: qsTr("Model Videos")
                                Accessible.description: AppStrings.modelVideosHelp
                                Layout.fillWidth: true
                                model: [qsTr("Uploaded and featured videos"), qsTr("Uploaded videos"), qsTr("Featured videos")]
                                currentIndex: appSettings.model_videos
                                onActivated: appSettings.model_videos = currentIndex
                            }
                        }
                        Preference {
                            label: qsTr("Content language")
                            helpText: AppStrings.contentLanguageHelp
                            ContentLanguageComboBox {
                                Layout.fillWidth: true
                            }
                        }
                        Preference {
                            helpText: AppStrings.strictEnforcementHelp
                            AppCheckBox {
                                objectName: "strictEnforcementCheckBox"
                                Accessible.name: qsTr("Strict Enforcement for content language")
                                Accessible.description: AppStrings.strictEnforcementHelp
                                Layout.fillWidth: true
                                text: qsTr("Prefer titles in the selected language")
                                checked: appSettings.strict_enforcement
                                onToggled: appSettings.strict_enforcement = checked
                            }
                        }
                        Preference {
                            label: qsTr("Maximum results")
                            helpText: AppStrings.resultLimitHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "resultLimitSpinBox"
                                Accessible.name: qsTr("Max Result Limit")
                                Accessible.description: AppStrings.resultLimitHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 5000
                                value: appSettings.result_limit
                                onValueModified: appSettings.result_limit = value
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Metadata and history")
                        Preference {
                            helpText: AppStrings.writeMetadataHelp
                            AppCheckBox {
                                objectName: "writeMetadataCheckBox"
                                Accessible.name: qsTr("Write metadata")
                                Accessible.description: AppStrings.writeMetadataHelp
                                Layout.fillWidth: true
                                text: qsTr("Write metadata")
                                checked: appSettings.write_metadata
                                onToggled: appSettings.write_metadata = checked
                            }
                        }
                        Preference {
                            helpText: AppStrings.trackVideosHelp
                            AppCheckBox {
                                id: historySwitch
                                objectName: "trackVideosCheckBox"
                                Accessible.name: window.androidLayoutMode ? qsTr("Track Videos") : qsTr("Save download history on this device")
                                Accessible.description: AppStrings.trackVideosHelp
                                Layout.fillWidth: true
                                text: window.androidLayoutMode ? qsTr("Track Videos") : qsTr("Save download history on this device")
                                checked: appSettings.track_videos
                                onToggled: appSettings.track_videos = checked
                            }
                        }
                        Preference {
                            label: qsTr("History data folder")
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                AppTextField {
                                    id: databasePathInput
                                    objectName: "databasePathInput"
                                    Accessible.name: qsTr("PocketBase Data Folder")
                                    Accessible.description: qsTr("Directory where PocketBase data files are stored")
                                    Layout.fillWidth: true
                                    readOnly: window.androidLayoutMode
                                    echoMode: appSettings.anonymous_mode ? TextInput.Password : TextInput.Normal
                                    text: appSettings.resolved_path(appSettings.pocketbase_data_path)
                                    onEditingFinished: {
                                        const value = text.trim()
                                        if (value && value !== appSettings.resolved_path(appSettings.pocketbase_data_path))
                                            appSettings.pocketbase_data_path = value
                                        text = Qt.binding(() => appSettings.resolved_path(appSettings.pocketbase_data_path))
                                    }
                                }
                                AppButton {
                                    Accessible.name: qsTr("Choose PocketBase data folder")
                                    Layout.fillWidth: false
                                    visible: !window.androidLayoutMode
                                    text: qsTr("Change…")
                                    onClicked: pocketbaseFolderDialog.open()
                                }
                                AppButton {
                                    text: qsTr("Open")
                                    visible: !window.androidLayoutMode
                                    onClicked: Qt.openUrlExternally(appSettings.path_to_file_url(appSettings.pocketbase_data_path))
                                }
                            }
                        }
                    }
                    LibraryExportSettings {
                        Layout.alignment: Qt.AlignTop
                        visible: appSettings.library_export_supported && !window.androidLayoutMode
                        scrollView: scrollviewVideo
                    }
                }
                SettingsScroll {
                    SettingsGroup {
                        heading: qsTr("Download speed")
                        Preference {
                            label: qsTr("Parallel Downloads")
                            helpText: AppStrings.parallelDownloadsHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "parallelDownloadsSpinBox"
                                Accessible.name: qsTr("Parallel Downloads")
                                Accessible.description: AppStrings.parallelDownloadsHelp
                                Layout.fillWidth: true
                                editable: true
                                from: 1
                                to: bridge.isPremium ? 100 : 1
                                value: appSettings.parallel_downloads
                                onValueModified: backend.set_parallel_downloads(value)
                            }
                        }
                        Preference {
                            label: qsTr("Speed limit (MB/s) · 0 means unlimited")
                            helpText: AppStrings.speedLimitHelp
                            DecimalSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "speedLimitSpinBox"
                                Accessible.name: qsTr("Speed Limit")
                                Accessible.description: AppStrings.speedLimitHelp
                                Layout.fillWidth: true
                                realTo: 100
                                realStepSize: 0.25
                                realValue: appSettings.speed_limit
                                onRealValueModified: (newValue) => appSettings.speed_limit = newValue
                            }
                        }
                        Preference {
                            label: qsTr("Download workers")
                            helpText: AppStrings.downloadWorkersHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "downloadWorkersSpinBox"
                                Accessible.name: qsTr("Download workers")
                                Accessible.description: AppStrings.downloadWorkersHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.download_workers
                                onValueModified: appSettings.download_workers = value
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Requests")
                        Preference {
                            label: qsTr("Maximum retries")
                            helpText: AppStrings.retriesHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "retriesSpinBox"
                                Accessible.name: qsTr("Maximum retries")
                                Accessible.description: AppStrings.retriesHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.retries
                                onValueModified: appSettings.retries = value
                            }
                        }
                        Preference {
                            label: qsTr("Maximum timeout (seconds)")
                            helpText: AppStrings.timeoutHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "timeoutSpinBox"
                                Accessible.name: qsTr("Maximum timeout (seconds)")
                                Accessible.description: AppStrings.timeoutHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.timeout
                                onValueModified: appSettings.timeout = value
                            }
                        }
                        Preference {
                            label: qsTr("Delay between requests (seconds)")
                            helpText: AppStrings.networkDelayHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "networkDelaySpinBox"
                                Accessible.name: qsTr("Network delay")
                                Accessible.description: AppStrings.networkDelayHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.network_delay
                                onValueModified: appSettings.network_delay = value
                            }
                        }
                        Preference {
                            label: qsTr("Processing delay (seconds)")
                            helpText: AppStrings.processingDelay
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "processingDelaySpinBox"
                                Accessible.name: qsTr("Processing Delay")
                                Accessible.description: AppStrings.processingDelay
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.processing_delay
                                onValueModified: appSettings.processing_delay = value
                            }
                        }
                        Preference {
                            label: qsTr("Videos Concurrency")
                            helpText: AppStrings.videosConcurrencyHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "videosConcurrencySpinBox"
                                Accessible.name: qsTr("Videos Concurrency")
                                Accessible.description: AppStrings.videosConcurrencyHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.videos_concurrency
                                onValueModified: appSettings.videos_concurrency = value
                            }
                        }
                        Preference {
                            label: qsTr("Pages concurrency")
                            helpText: AppStrings.pagesConcurrencyHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "pagesConcurrencySpinBox"
                                Accessible.name: qsTr("Pages Concurrency")
                                Accessible.description: AppStrings.pagesConcurrencyHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 100
                                value: appSettings.pages_concurrency
                                onValueModified: appSettings.pages_concurrency = value
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Cache")
                        Preference {
                            label: qsTr("Response cache size (MB)")
                            helpText: AppStrings.responseCacheSizeHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "responseCacheSizeSpinBox"
                                Accessible.name: qsTr("Response cache size (MB)")
                                Accessible.description: AppStrings.responseCacheSizeHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 2000
                                value: appSettings.response_cache_size
                                onValueModified: appSettings.response_cache_size = value
                            }
                        }
                        Preference {
                            label: qsTr("Response cache lifetime (seconds)")
                            helpText: AppStrings.responseCacheTTLHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "responseCacheTTLSpinBox"
                                Accessible.name: qsTr("Response cache lifetime (seconds)")
                                Accessible.description: AppStrings.responseCacheTTLHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 20000
                                value: appSettings.response_cache_ttl
                                onValueModified: appSettings.response_cache_ttl = value
                            }
                        }
                        Preference {
                            label: qsTr("Segment-list cache size (MB)")
                            helpText: AppStrings.segmentCacheSizeHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "segmentCacheSizeSpinBox"
                                Accessible.name: qsTr("Segment-list cache size (MB)")
                                Accessible.description: AppStrings.segmentCacheSizeHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 2000
                                value: appSettings.segment_cache_size
                                onValueModified: appSettings.segment_cache_size = value
                            }
                        }
                        Preference {
                            label: qsTr("Segment-list cache lifetime (seconds)")
                            helpText: AppStrings.segmentCacheTTLHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "segmentCacheTTLSpinBox"
                                Accessible.name: qsTr("Segment-list cache lifetime (seconds)")
                                Accessible.description: AppStrings.segmentCacheTTLHelp
                                Layout.fillWidth: true
                                editable: true
                                to: 20000
                                value: appSettings.segment_cache_ttl
                                onValueModified: appSettings.segment_cache_ttl = value
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Retry timing")
                        Preference {
                            label: qsTr("Initial retry wait (seconds)")
                            helpText: AppStrings.retryInitialDelayHelp
                            DecimalSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "requestInitialRetryDelaySpinBox"
                                Accessible.name: qsTr("Initial retry wait (seconds)")
                                Accessible.description: AppStrings.retryInitialDelayHelp
                                Layout.fillWidth: true
                                realTo: 20000
                                realValue: appSettings.request_initial_retry_delay
                                onRealValueModified: (newValue) => appSettings.request_initial_retry_delay = newValue
                            }
                        }
                        Preference {
                            label: qsTr("Maximum retry wait (seconds)")
                            helpText: AppStrings.retryMaxDelayHelp
                            DecimalSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "requestRetryMaxDelaySpinBox"
                                Accessible.name: qsTr("Maximum retry wait (seconds)")
                                Accessible.description: AppStrings.retryMaxDelayHelp
                                Layout.fillWidth: true
                                realTo: 20000
                                realValue: appSettings.request_retry_max_delay
                                onRealValueModified: (newValue) => appSettings.request_retry_max_delay = newValue
                            }
                        }
                        Preference {
                            label: qsTr("Retry wait multiplier")
                            helpText: AppStrings.retryMultiplierHelp
                            DecimalSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "requestRetryMultiplierSpinBox"
                                Accessible.name: qsTr("Retry wait multiplier")
                                Accessible.description: AppStrings.retryMultiplierHelp
                                Layout.fillWidth: true
                                realTo: 20000
                                realValue: appSettings.request_retry_multiplier
                                onRealValueModified: (newValue) => appSettings.request_retry_multiplier = newValue
                            }
                        }
                        Preference {
                            label: qsTr("Random extra retry wait (seconds)")
                            helpText: AppStrings.retryJitterHelp
                            DecimalSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                objectName: "requestRetryJitterSpinBox"
                                Accessible.name: qsTr("Random extra retry wait (seconds)")
                                Accessible.description: AppStrings.retryJitterHelp
                                Layout.fillWidth: true
                                realTo: 20000
                                realValue: appSettings.request_retry_jitter
                                onRealValueModified: (newValue) => appSettings.request_retry_jitter = newValue
                            }
                        }
                    }
                }
                SettingsScroll {
                    SettingsGroup {
                        heading: qsTr("Updates")
                        Preference {
                            helpText: AppStrings.updateChecks
                            AppCheckBox {
                                objectName: "updateChecksCheckBox"
                                Accessible.name: qsTr("Check for updates at startup")
                                Accessible.description: AppStrings.updateChecks
                                text: qsTr("Check for updates at startup")
                                Layout.fillWidth: true
                                checked: appSettings.update_checks
                                onToggled: appSettings.update_checks = checked
                            }
                        }
                        AppCheckBox {
                            Layout.fillWidth: true
                            objectName: "updatePromptsCheckBox"
                            text: qsTr("Show a dialog for automatic update checks")
                            checked: appSettings.update_prompts
                            onToggled: appSettings.update_prompts = checked
                        }
                        UpdateChannelSelector {}
                        AppButton {
                            text: qsTr("Check for app updates")
                            Layout.fillWidth: true
                            onClicked: backend.check_for_updates()
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Notifications")
                        Preference {
                            helpText: AppStrings.systemNotificationsHelp
                            AppCheckBox {
                                Layout.fillWidth: true
                                text: qsTr("System notifications when the app is inactive")
                                objectName: "systemNotificationsCheckBox"
                                checked: appSettings.system_notifications
                                onToggled: appSettings.system_notifications = checked
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: text !== ""
                            text: typeof systemNotifier !== "undefined" ? systemNotifier.status : ""
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        Preference {
                            helpText: AppStrings.supressErrors
                            AppCheckBox {
                                objectName: "supressErrorsCheckBox"
                                Accessible.name: qsTr("Reduce repeated error announcements")
                                Accessible.description: AppStrings.supressErrors
                                text: qsTr("Reduce repeated error announcements")
                                Layout.fillWidth: true
                                checked: appSettings.supress_errors
                                onToggled: appSettings.supress_errors = checked
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Maintenance")
                        AppButton {
                            text: qsTr("Clear temporary files")
                            onClicked: backend.clear_temporary_files()
                        }
                        AppButton {
                            objectName: "resetSettingsButton"
                            Accessible.name: qsTr("Reset Porn Fetch to default settings")
                            Accessible.description: qsTr("Restores all application settings to their default values")
                            text: qsTr("Reset settings")
                            onClicked: backend.reset_pornfetch()
                        }
                        AppButton {
                            visible: backend.maintenance_available
                            objectName: "manageInstallationButton"
                            text: qsTr("Add or remove components")
                            onClicked: backend.open_maintenance("components")
                        }
                        AppButton {
                            visible: backend.maintenance_available
                            objectName: "uninstallButton"
                            text: qsTr("Uninstall Porn Fetch")
                            onClicked: backend.open_maintenance("uninstall")
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Diagnostics")
                        Preference {
                            helpText: AppStrings.debugModeHelp
                            AppCheckBox {
                                objectName: "debugModeCheckBox"
                                Accessible.name: qsTr("Enable Debug Mode")
                                Accessible.description: AppStrings.debugModeHelp
                                text: qsTr("Enable Debug Mode (Not recommended)")
                                Layout.fillWidth: true
                                checked: appSettings.debug_mode
                                onToggled: appSettings.debug_mode = checked
                            }
                        }
                        Preference {
                            label: qsTr("Log level")
                            helpText: AppStrings.logLevel
                            AppComboBox {
                                objectName: "logLevelComboBox"
                                Accessible.name: qsTr("Log Level")
                                Accessible.description: AppStrings.logLevel
                                Layout.fillWidth: true
                                model: ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
                                currentIndex: appSettings.log_level
                                onActivated: appSettings.log_level = currentIndex
                            }
                        }
                    }
                }
                SettingsScroll {
                    SettingsGroup {
                        heading: qsTr("Privacy")
                        Preference {
                            helpText: AppStrings.anonymousModeHelp
                            AppCheckBox {
                                objectName: "anonymousModeCheckBox"
                                Accessible.name: qsTr("Hide sensitive details on screen")
                                Accessible.description: AppStrings.anonymousModeHelp
                                text: qsTr("Hide sensitive details on screen")
                                Layout.fillWidth: true
                                checked: appSettings.anonymous_mode
                                onToggled: appSettings.anonymous_mode = checked
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            color: Theme.muted
                            text: qsTr("Hides titles, names, folders and inactive link fields. Links are visible while editing. Network traffic and saved files are unchanged.")
                        }
                        Preference {
                            label: qsTr("Error reporting")
                            helpText: backend.errorReportDisclosure
                            AppComboBox {
                                objectName: "reportingModeCombo"
                                Accessible.name: qsTr("Error reporting")
                                Accessible.description: backend.errorReportDisclosure
                                Layout.fillWidth: true
                                model: [qsTr("Off"), qsTr("Basic"), qsTr("Full")]
                                currentIndex: !appSettings.enable_logging ? 0 : appSettings.error_reporting_full_traceback ? 2 : 1
                                onActivated: index => appSettings.set_error_reporting_options(index > 0, index === 2)
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: qsTr("Basic excludes video URLs and file paths. Full includes tracebacks and can reveal URLs, paths and your identity. Both send timing samples for 1% of successful lookups.")
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Connection protection")
                        Preference {
                            helpText: AppStrings.encryptedCHHelp
                            AppCheckBox {
                                objectName: "encryptedCHCheckBox"
                                Accessible.name: qsTr("Encrypted Client Hello")
                                Accessible.description: AppStrings.encryptedCHHelp
                                text: qsTr("Encrypted Client Hello")
                                Layout.fillWidth: true
                                checked: appSettings.encrypted_ch
                                onToggled: appSettings.encrypted_ch = checked
                            }
                        }
                        Preference {
                            helpText: AppStrings.dnsOverHTTPSHelp
                            AppCheckBox {
                                objectName: "dnsOverHTTPSCheckBox"
                                Accessible.name: qsTr("DNS over HTTPS")
                                Accessible.description: AppStrings.dnsOverHTTPSHelp
                                text: qsTr("DNS over HTTPS")
                                Layout.fillWidth: true
                                checked: appSettings.dns_over_https
                                onToggled: appSettings.dns_over_https = checked
                            }
                        }
                        Preference {
                            label: qsTr("Primary DNS server")
                            helpText: AppStrings.dnsPrimaryHelp
                            AppTextField {
                                id: "dnsPrimaryInput"
                                objectName: "dnsPrimaryInput"
                                Accessible.name: qsTr("Primary DNS over HTTPS Server")
                                Accessible.description: AppStrings.dnsPrimaryHelp
                                placeholderText: qsTr("Enter Primary DNS (Must support DNS over HTTPS)")
                                Layout.fillWidth: true
                                text: appSettings.dns_server
                                validator: RegularExpressionValidator {
                                    regularExpression: /^(https?:\/\/\S+|(\d{1,3}\.){3}\d{1,3}(:\d+)?|[a-zA-Z0-9.\-_]+|\[[0-9a-fA-F:]+\](:\d+)?)$/
                                }
                                color: acceptableInput ? (window.materialStyle ? Material.foreground : palette.text) : "#ef4444"
                                onEditingFinished: {
                                    if (acceptableInput)
                                        appSettings.dns_server = text
                                    else
                                        text = appSettings.dns_server
                                }
                            }
                        }
                        Preference {
                            label: qsTr("Fallback DNS server")
                            helpText: AppStrings.fallbackDNSHelp
                            AppTextField {
                                id: "dnsFallbackInput"
                                objectName: "dnsFallbackInput"
                                Accessible.name: qsTr("Fallback DNS over HTTPS Server")
                                Accessible.description: AppStrings.fallbackDNSHelp
                                placeholderText: qsTr("Enter Fallback DNS (Must support DNS over HTTPS)")
                                Layout.fillWidth: true
                                text: appSettings.fallback_dns
                                validator: RegularExpressionValidator {
                                    regularExpression: /^(https?:\/\/\S+|(\d{1,3}\.){3}\d{1,3}(:\d+)?|[a-zA-Z0-9.\-_]+|\[[0-9a-fA-F:]+\](:\d+)?)$/
                                }
                                color: acceptableInput ? (window.materialStyle ? Material.foreground : palette.text) : "#ef4444"
                                onEditingFinished: {
                                    if (acceptableInput)
                                        appSettings.fallback_dns = text
                                    else
                                        text = appSettings.fallback_dns
                                }
                            }
                        }
                        Preference {
                            helpText: AppStrings.sniObfuscationHelp
                            AppCheckBox {
                                objectName: "sniObfuscationCheckBox"
                                Accessible.name: qsTr("SNI Obfuscation")
                                Accessible.description: AppStrings.sniObfuscationHelp
                                text: qsTr("SNI Obfuscation (restart required)")
                                Layout.fillWidth: true
                                checked: appSettings.sni_obfuscation
                                onToggled: appSettings.sni_obfuscation = checked
                            }
                        }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: 1
                            columnSpacing: 15
                            rowSpacing: 15

                            ButtonGroup {
                                id: sniModeGroup
                            }

                            RadioButton {
                                objectName: "sniLiteRadio"
                                Accessible.name: qsTr("Lite SNI Obfuscation")
                                text: qsTr("Lite SNI Obfuscation")
                                Layout.fillWidth: false
                                enabled: appSettings.sni_obfuscation
                                ButtonGroup.group: sniModeGroup
                                checked: appSettings.sni_obfuscation_lite
                                onClicked: appSettings.set_sni_obfuscation_mode("lite")
                            }
                            RadioButton {
                                objectName: "sniStrictRadio"
                                Accessible.name: qsTr("Strict SNI Obfuscation")
                                text: qsTr("Strict SNI Obfuscation (Requires Admin / root rights)")
                                Layout.fillWidth: false
                                visible: !window.androidLayoutMode
                                enabled: appSettings.sni_obfuscation
                                ButtonGroup.group: sniModeGroup
                                checked: appSettings.sni_obfuscation_strict
                                onClicked: appSettings.set_sni_obfuscation_mode("strict")
                            }
                            AppComboBox {
                                id: strictProfileCombo
                                objectName: "strictProfileCombo"
                                Accessible.name: qsTr("Strict SNI Obfuscation Profile")
                                Layout.fillWidth: true
                                visible: !window.androidLayoutMode && appSettings.sni_obfuscation && appSettings.sni_obfuscation_strict
                                enabled: appSettings.sni_obfuscation && appSettings.sni_obfuscation_strict
                                model: ["Strict Fragmentation", "Strict Reverse", "Strict Desync"]
                                currentIndex: Math.max(0, model.indexOf(appSettings.sni_obfuscation_strict_profile))
                                onActivated: {
                                    appSettings.sni_obfuscation_strict_profile = currentText
                                }
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Routing")
                        TorRouting {
                            Layout.fillWidth: true
                        }
                        Preference {
                            helpText: AppStrings.proxySetupHelp
                            AppButton {
                                Accessible.name: qsTr("Proxy Configuration")
                                Accessible.description: AppStrings.proxySetupHelp
                                Layout.fillWidth: true
                                text: appSettings.proxy.length > 0
                                      ? qsTr("Configure or test proxy…")
                                      : qsTr("Set up proxy…")
                                onClicked: proxyWindow.openWithProxy(appSettings.proxy)
                            }
                        }
                        Preference {
                            helpText: AppStrings.trustEnvironmentHelp
                            AppCheckBox {
                                objectName: "trustEnvironmentCheckBox"
                                Accessible.name: qsTr("Trust Environment")
                                Accessible.description: AppStrings.trustEnvironmentHelp
                                text: qsTr("Trust Environment (Advanced)")
                                Layout.fillWidth: true
                                checked: appSettings.trust_environment
                                onToggled: appSettings.trust_environment  = checked
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Advanced connection settings")
                        Preference {
                            label: qsTr("HTTP version")
                            helpText: AppStrings.httpVersionHelp
                            AppTextField {
                                id: "httpVersion"
                                objectName: "httpVersionInput"
                                Accessible.name: qsTr("HTTP Version")
                                Accessible.description: AppStrings.httpVersionHelp
                                placeholderText: qsTr("HTTP Version may be: v1; v2; v3")
                                Layout.fillWidth: true
                                text: appSettings.http_version
                                validator: RegularExpressionValidator {
                                    regularExpression: /^(v[1-3])?$/i
                                }
                                color: acceptableInput ? (window.materialStyle ? Material.foreground : palette.text) : "#ef4444"
                                onEditingFinished: {
                                    if (acceptableInput)
                                        appSettings.http_version = text
                                    else
                                        text = appSettings.http_version
                                }
                            }
                        }
                        Preference {
                            label: qsTr("Browser impersonation target")
                            helpText: AppStrings.impersonationHelp
                            AppTextField {
                                id: "impersonation"
                                objectName: "impersonationInput"
                                Accessible.name: qsTr("Browser Impersonation Target")
                                Accessible.description: AppStrings.impersonationHelp
                                placeholderText: qsTr("e.g., 'chrome', 'safari', 'edge'")
                                Layout.fillWidth: true
                                text: appSettings.impersonation
                                validator: RegularExpressionValidator {
                                    regularExpression: /^[a-zA-Z0-9_\-]*$/
                                }
                                color: acceptableInput ? (window.materialStyle ? Material.foreground : palette.text) : "#ef4444"
                                onEditingFinished: {
                                    if (acceptableInput)
                                        appSettings.impersonation = text
                                    else
                                        text = appSettings.impersonation
                                }
                            }
                        }
                        Preference {
                            label: qsTr("Custom JA3 string")
                            helpText: AppStrings.customJA3Help
                            AppTextField {
                                id: "customJA3"
                                objectName: "customJA3Input"
                                Accessible.name: qsTr("Custom JA3 String")
                                Accessible.description: AppStrings.customJA3Help
                                placeholderText: ""
                                Layout.fillWidth: true
                                text: appSettings.custom_ja3
                                validator: RegularExpressionValidator {
                                    regularExpression: /^[0-9,\-]*$/
                                }
                                color: acceptableInput ? (window.materialStyle ? Material.foreground : palette.text) : "#ef4444"
                                onEditingFinished: {
                                    if (acceptableInput)
                                        appSettings.custom_ja3 = text
                                    else
                                        text = appSettings.custom_ja3
                                }
                            }
                        }
                        Preference {
                            label: qsTr("Network interface or IP")
                            helpText: AppStrings.interfaceHelp
                            AppTextField {
                                id: "interface"
                                objectName: "interfaceInput"
                                Accessible.name: qsTr("Network Interface or IP")
                                Accessible.description: AppStrings.interfaceHelp
                                placeholderText: qsTr("e.g., eth0, wlan0, tun0, 10.6.3.20")
                                Layout.fillWidth: true
                                text: appSettings.interface
                                validator: RegularExpressionValidator {
                                    regularExpression: /^[^\s]*$/
                                }
                                color: acceptableInput ? (window.materialStyle ? Material.foreground : palette.text) : "#ef4444"
                                onEditingFinished: {
                                    if (acceptableInput)
                                        appSettings.interface = text
                                    else
                                        text = appSettings.interface
                                }
                            }
                        }
                    }
                }
                SettingsScroll {
                    SettingsGroup {
                        heading: qsTr("Theme")
                        Preference {
                            label: qsTr("Dark mode")
                            helpText: AppStrings.darkModeHelp
                            Switch {
                                objectName: "darkModeSwitch"
                                Accessible.name: qsTr("Dark Mode")
                                Accessible.description: AppStrings.darkModeHelp
                                Layout.alignment: Qt.AlignLeft
                                checked: appSettings.dark_mode
                                onToggled: appSettings.dark_mode = checked
                            }
                        }
                        LightThemeBrightness {
                            Layout.fillWidth: true
                        }
                        Preference {
                            label: qsTr("Accent color")
                            helpText: AppStrings.accentColorHelp
                            AppComboBox {
                                objectName: "accentColorComboBox"
                                Accessible.name: qsTr("Application Accent Color")
                                Accessible.description: AppStrings.accentColorHelp
                                Layout.fillWidth: true
                                textRole: "text"
                                valueRole: "value"
                                model: ListModel {
                                    ListElement { text: qsTr("Indigo"); value: "#6366f1" }
                                    ListElement { text: qsTr("Red"); value: "#f44336" }
                                    ListElement { text: qsTr("Green"); value: "#4caf50" }
                                    ListElement { text: qsTr("Orange"); value: "#ff9800" }
                                    ListElement { text: qsTr("Purple"); value: "#9c27b0" }
                                }
                                currentIndex: Math.max(0, indexOfValue(appSettings.accent_color))
                                onActivated: appSettings.accent_color = currentValue
                            }
                        }
                        Preference {
                            label: qsTr("Activity glow")
                            helpText: qsTr("Show a glowing border while the app is busy.")
                            Switch {
                                objectName: "activityGlowSwitch"
                                Accessible.name: qsTr("Activity glow")
                                Accessible.description: qsTr("Show a glowing border while the app is busy.")
                                Layout.alignment: Qt.AlignLeft
                                checked: appSettings.activity_glow_enabled
                                onToggled: appSettings.activity_glow_enabled = checked
                            }
                        }
                        Preference {
                            label: qsTr("Application style (restart required)")
                            helpText: AppStrings.appStyleHelp
                            AppComboBox {
                                objectName: "coreStyleComboBox"
                                Accessible.name: qsTr("Application Style")
                                Accessible.description: AppStrings.appStyleHelp
                                Layout.fillWidth: true
                                model: ["Material", "Fusion", "Universal", "Windows"]
                                currentIndex: Math.max(0, find(appSettings.core_style))
                                onActivated: appSettings.core_style = currentText
                            }
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Accessibility")
                        Preference {
                            label: qsTr("Text size")
                            helpText: AppStrings.fontSizeHelp
                            AppSpinBox {
                                Layout.maximumWidth: Math.max(220, implicitWidth)
                                id: fontSizeEditor
                                objectName: "fontSizeSpinBox"
                                font.pointSize: Math.min(30, appSettings.font_size)
                                onValueChanged: if (activeFocus) Qt.callLater(() => stackLayout.itemAt(4).reveal(fontSizeEditor))
                                Accessible.name: qsTr("Font Size")
                                Accessible.description: AppStrings.fontSizeHelp
                                Layout.fillWidth: true
                                from: 5
                                to: 72
                                value: appSettings.font_size
                                onValueModified: appSettings.font_size = value
                            }
                        }
                        AppButton {
                            visible: !window.compact && appSettings.font_size !== 12
                            text: qsTr("Reset text size")
                            onClicked: appSettings.font_size = 12
                        }
                        AppCheckBox {
                            objectName: "highContrastCheckBox"
                            text: qsTr("High contrast")
                            checked: appSettings.high_contrast
                            onToggled: appSettings.high_contrast = checked
                        }
                        AppCheckBox {
                            objectName: "reduceMotionCheckBox"
                            text: qsTr("Reduce motion")
                            checked: appSettings.reduced_motion
                            onToggled: appSettings.reduced_motion = checked
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Language")
                        Preference {
                            helpText: AppStrings.guiLanguageHelp
                            GuiLanguageSelector {
                                Layout.fillWidth: true
                            }
                        }
                    }
                }
                SettingsScroll {
                    SettingsGroup {
                        heading: bridge && bridge.isPremium ? qsTr("Premium active") : qsTr("Free plan")
                        inset: 4
                        rowSpacing: 0
                        SettingsDestination {
                            text: qsTr("Manage license")
                            detail: qsTr("Import license or paste a key. Refresh or manage this device.")
                            icon.source: "qrc:/images/graphics/lock.png"
                            divider: true
                            showArrow: true
                            onClicked: licenseDialog.open()
                        }
                        SettingsDestination {
                            text: qsTr("Get lifetime Premium")
                            detail: "pornfetch.to"
                            icon.source: "qrc:/images/graphics/payments/check.svg"
                            showArrow: true
                            onClicked: Qt.openUrlExternally("https://pornfetch.to/")
                        }
                    }
                }
            }
        }
    }
}
