import QtQuick
import QtQuick.Controls
import QtQuick.Templates as T
import QtQuick.Layouts

Pane {
    // Keep the compact breakpoint independent of the content width it changes.
    implicitWidth: 900
    font.pointSize: androidLayoutMode ? Math.max(12, appSettings.font_size) : appSettings.font_size
    id: window
    readonly property bool mediaTor: appSettings.service_transport === "tor_all"
    readonly property bool remoteDns: mediaTor || appSettings.proxy_resolves_dns
    property alias section: stackLayout.currentIndex
    property alias cleanupButton: cleanupButton
    property alias logFolderButton: openLogFolder
    readonly property bool licenseDialogVisible: licenseDialog.visible
    readonly property bool materialStyle: Theme.materialStyle
    readonly property bool compact: width < 830 || appSettings.font_size > 15
    // Keep folder actions and text-size recovery within reach at large type sizes.
    readonly property real actionPointSize: Math.min(22, window.font.pointSize)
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

    component PrivacyCheckBox: AppCheckBox {
        required property bool savedValue
        signal submitted(bool value)
        Layout.fillWidth: true
        opacity: enabled ? 1 : 0.62
        checked: savedValue
        onToggled: {
            submitted(checked)
            if (checked !== savedValue) checked = Qt.binding(() => savedValue)
        }
    }

    component NetworkField: AppTextField {
        required property string savedValue
        signal submitted(string value)
        Layout.fillWidth: true
        text: savedValue
        color: acceptableInput ? Theme.ink : Theme.dark ? "#ff9696" : "#b91c1c"
        onEditingFinished: {
            if (acceptableInput) submitted(text)
            text = Qt.binding(() => savedValue)
        }
        // Qt skips editingFinished for intermediate input, e.g. a lone "v".
        onActiveFocusChanged: if (!activeFocus && !acceptableInput) text = Qt.binding(() => savedValue)
    }

    component FolderEditor: GridLayout {
        id: folder
        required property string fieldName
        required property string fieldLabel
        required property string description
        required property string path
        required property string chooseLabel
        required property string openName
        signal submitted(string value)
        signal choose()
        signal openFolder()

        Layout.fillWidth: true
        Layout.minimumWidth: 0
        columns: width < actions.implicitWidth + 200 ? 1 : 2
        columnSpacing: 10
        rowSpacing: 4
        AppTextField {
            objectName: folder.fieldName
            Accessible.name: folder.fieldLabel
            Accessible.description: folder.description
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            readOnly: window.androidLayoutMode
            echoMode: appSettings.anonymous_mode ? TextInput.Password : TextInput.Normal
            text: folder.path
            onEditingFinished: {
                const value = text.trim()
                if (value && value !== folder.path) folder.submitted(value)
                text = Qt.binding(() => folder.path)
            }
        }
        RowLayout {
            id: actions
            visible: !window.androidLayoutMode
            spacing: 10
            AppButton {
                Accessible.name: folder.chooseLabel
                font.pointSize: window.actionPointSize
                text: qsTr("Change…")
                onClicked: folder.choose()
            }
            AppButton {
                objectName: folder.openName
                font.pointSize: window.actionPointSize
                text: qsTr("Open")
                Accessible.name: text + " (" + folder.fieldLabel + ")"
                onClicked: folder.openFolder()
            }
        }
    }

    LocalFolderDialog {
        id: outputFolderDialog
        objectName: "outputFolderDialog"

        title: qsTr("Choose video output folder")
        currentFolder: appSettings.path_to_file_url(appSettings.output_path)

        onFolderChosen: function(folder) {
            var selectedPath = appSettings.local_path_from_url(folder)
            if (selectedPath !== "")
                appSettings.output_path = selectedPath
        }
    }

    LocalFolderDialog {
        id: pocketbaseFolderDialog
        objectName: "pocketbaseFolderDialog"

        title: qsTr("Choose a PocketBase data folder")
        acceptLabel: qsTr("Use Folder")
        currentFolder: appSettings.parent_directory_url(appSettings.pocketbase_data_path)

        onFolderChosen: function(folder) {
            var selectedPath = appSettings.local_path_from_url(folder)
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
        background: Rectangle {
            radius: 20
            color: Theme.surface
            border.color: Theme.settingsDivider
        }
        ContrastPopupBackground { popup: licenseDialog }
        contentItem: SmoothScrollView {
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            LicenseWidget { width: parent.width; height: implicitHeight }
        }
    }

    SettingsProxyDialog { id: proxyWindow }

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

    component SettingsScroll: FormScrollView {
        id: scroll
        default property alias groups: body.data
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
        // Use the label or the editor's accessible name, never the entered value.
        property string helpTopic: label || (field.children.length ? field.children[0].Accessible.name : "")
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
                objectName: "preferenceHelp"
                visible: row.helpText !== ""
                helpText: row.helpText
                Accessible.name: qsTranslate("LibraryExportSettings", "Help: %1").arg(row.helpTopic)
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
            FormScrollView {
                id: sidebarScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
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
            spacing: window.compact ? 6 : 16
            GridLayout {
                id: compactHeader
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                visible: window.compact
                columns: resetSize.visible && width < resetSize.implicitWidth + 220 ? 1 : 2
                AppComboBox {
                    objectName: "settingsSectionSelector"
                    font.pointSize: window.actionPointSize
                    Layout.minimumWidth: 0
                    Layout.fillWidth: true
                    Accessible.name: qsTr("Settings sections")
                    model: window.sectionNames
                    currentIndex: stackLayout.currentIndex
                    onActivated: index => stackLayout.currentIndex = index
                }
                AppButton {
                    id: resetSize
                    Layout.fillWidth: compactHeader.columns === 1
                    objectName: "resetTextSizeButton"
                    visible: appSettings.font_size !== 12
                    font.pointSize: Math.min(18, appSettings.font_size)
                    text: qsTr("Reset text size (%1)").arg(appSettings.font_size)
                    onClicked: appSettings.font_size = 12
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Label {
                    visible: !window.compact
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: window.sectionNames[stackLayout.currentIndex]
                    font.pixelSize: Math.round(28 * appSettings.font_size / 12)
                    font.weight: Font.DemiBold
                    color: Theme.ink
                    wrapMode: Text.Wrap
                    Accessible.role: Accessible.Heading
                }
                AppButton {
                    id: cleanupButton
                    objectName: "cleanupButton"
                    font.pointSize: window.actionPointSize
                    Layout.fillWidth: window.compact
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: 48
                    highlighted: true
                    enabled: !backend.cleanupBusy
                    text: backend.cleanupBusy ? qsTr("Cleanup in progress…") : qsTr("Free up space")
                    Accessible.description: qsTr("Clear temporary files")
                    onClicked: backend.clear_temporary_files()
                }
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
                            DefaultQualityComboBox {}
                        }
                        Preference {
                            label: qsTr("Save videos to")
                            FolderEditor {
                                fieldName: "outputPathInput"
                                fieldLabel: qsTr("Output Path")
                                description: qsTr("Directory where downloaded videos are saved")
                                path: appSettings.resolved_path(appSettings.output_path)
                                chooseLabel: qsTr("Choose video output folder")
                                openName: "openOutputFolderButton"
                                onSubmitted: value => appSettings.output_path = value
                                onChoose: outputFolderDialog.open()
                                onOpenFolder: backend.open_output_folder()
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
                            FolderEditor {
                                fieldName: "databasePathInput"
                                fieldLabel: qsTr("PocketBase Data Folder")
                                description: qsTr("Directory where PocketBase data files are stored")
                                path: appSettings.resolved_path(appSettings.pocketbase_data_path)
                                chooseLabel: qsTr("Choose PocketBase data folder")
                                openName: "openPocketBaseFolderButton"
                                onSubmitted: value => appSettings.pocketbase_data_path = value
                                onChoose: pocketbaseFolderDialog.open()
                                onOpenFolder: Qt.openUrlExternally(appSettings.path_to_file_url(appSettings.pocketbase_data_path))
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
                                to: bridge.isPremium ? appSettings.performance_limits.concurrency : 1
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
                                realTo: appSettings.performance_limits.speed_limit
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
                                from: 1
                                to: appSettings.performance_limits.concurrency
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
                                to: appSettings.performance_limits.retries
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
                                from: 1
                                to: appSettings.performance_limits.timeout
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
                                to: appSettings.performance_limits.network_delay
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
                                to: appSettings.performance_limits.processing_delay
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
                                from: 1
                                to: appSettings.performance_limits.concurrency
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
                                from: 1
                                to: appSettings.performance_limits.concurrency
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
                                Accessible.name: text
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
                        AppButton {
                            id: openLogFolder
                            objectName: "openLogFolderButton"
                            text: qsTr("Open log folder")
                            Accessible.name: text
                            Accessible.description: logFolderHint.text
                            onClicked: backend.open_log_folder()
                        }
                        Label {
                            id: logFolderHint
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            color: Theme.muted
                            text: qsTr("Check PornFetch.log and any debug logs for private details before sharing.")
                        }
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
                                readonly property int savedIndex: !appSettings.enable_logging ? 0 : appSettings.error_reporting_full_traceback ? 2 : 1
                                currentIndex: savedIndex
                                onActivated: index => {
                                    if (!appSettings.set_error_reporting_options(index > 0, index === 2))
                                        currentIndex = Qt.binding(() => savedIndex)
                                }
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: qsTr("Full adds filtered tracebacks. Both levels exclude video URLs and exception messages and send timing samples for 1% of successful lookups.")
                        }
                    }
                    SettingsGroup {
                        heading: qsTr("Connection protection")
                        PostQuantumSettings { Layout.fillWidth: true }
                        Preference {
                            helpText: AppStrings.encryptedCHHelp
                            PrivacyCheckBox {
                                objectName: "encryptedCHCheckBox"
                                Accessible.name: qsTr("Encrypted Client Hello")
                                Accessible.description: AppStrings.encryptedCHHelp
                                text: qsTr("Try Encrypted Client Hello (ECH)")
                                enabled: !window.remoteDns && !appSettings.require_ech
                                savedValue: !window.remoteDns && (appSettings.require_ech || appSettings.encrypted_ch)
                                onSubmitted: value => appSettings.encrypted_ch = value
                            }
                        }
                        Preference {
                            helpText: AppStrings.requireEchHelp
                            PrivacyCheckBox {
                                objectName: "requireEchCheckBox"
                                Accessible.name: text
                                Accessible.description: AppStrings.requireEchHelp
                                text: qsTr("Require ECH for media")
                                enabled: !window.mediaTor
                                savedValue: appSettings.require_ech && !window.mediaTor
                                onSubmitted: value => appSettings.require_ech = value
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: AppStrings.echStatus(appSettings)
                        }
                        Preference {
                            helpText: AppStrings.dnsOverHTTPSHelp
                            PrivacyCheckBox {
                                objectName: "dnsOverHTTPSCheckBox"
                                Accessible.name: qsTr("DNS over HTTPS")
                                Accessible.description: AppStrings.dnsOverHTTPSHelp
                                text: qsTr("DNS over HTTPS")
                                enabled: !window.mediaTor && !appSettings.require_ech && appSettings.pq_mode !== "strict"
                                savedValue: !window.mediaTor && (appSettings.require_ech || appSettings.pq_mode === "strict" || appSettings.dns_over_https)
                                onSubmitted: value => appSettings.dns_over_https = value
                            }
                        }
                        DnsProviders { Layout.fillWidth: true; remoteDns: window.remoteDns }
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
                        NetworkCheck { Layout.fillWidth: true }
                    }
                    SettingsGroup {
                        heading: qsTr("Advanced connection settings")
                        Preference {
                            label: qsTr("HTTP version")
                            helpText: AppStrings.httpVersionHelp
                            NetworkField {
                                objectName: "httpVersionInput"
                                Accessible.name: qsTr("HTTP Version")
                                Accessible.description: AppStrings.httpVersionHelp
                                placeholderText: qsTr("HTTP Version may be: v1; v2; v3")
                                savedValue: appSettings.http_version
                                validator: RegularExpressionValidator {
                                    regularExpression: /^(v[1-3])?$/i
                                }
                                onSubmitted: value => appSettings.http_version = value
                            }
                        }
                        Preference {
                            label: qsTr("Browser impersonation target")
                            helpText: AppStrings.impersonationHelp
                            NetworkField {
                                objectName: "impersonationInput"
                                Accessible.name: qsTr("Browser Impersonation Target")
                                Accessible.description: AppStrings.impersonationHelp
                                placeholderText: qsTr("e.g., 'chrome', 'safari', 'edge'")
                                savedValue: appSettings.impersonation
                                validator: RegularExpressionValidator {
                                    regularExpression: /^[a-zA-Z0-9_\-]*$/
                                }
                                onSubmitted: value => appSettings.impersonation = value
                            }
                        }
                        Preference {
                            label: qsTr("Custom JA3 string")
                            helpText: AppStrings.customJA3Help
                            NetworkField {
                                objectName: "customJA3Input"
                                Accessible.name: qsTr("Custom JA3 String")
                                Accessible.description: AppStrings.customJA3Help
                                placeholderText: ""
                                savedValue: appSettings.custom_ja3
                                validator: RegularExpressionValidator {
                                    regularExpression: /^[0-9,\-]*$/
                                }
                                onSubmitted: value => appSettings.custom_ja3 = value
                            }
                        }
                        Preference {
                            label: qsTr("Network interface or IP")
                            helpText: AppStrings.interfaceHelp
                            NetworkField {
                                objectName: "interfaceInput"
                                Accessible.name: qsTr("Network Interface or IP")
                                Accessible.description: AppStrings.interfaceHelp
                                placeholderText: qsTr("e.g., eth0, wlan0, tun0, 10.6.3.20")
                                savedValue: appSettings.interface
                                validator: RegularExpressionValidator {
                                    regularExpression: /^[^\s]*$/
                                }
                                onSubmitted: value => appSettings.interface = value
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
                            helpTopic: qsTranslate("GuiLanguageSelector", "Interface language")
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
