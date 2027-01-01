[app]
title = Porn Fetch
project_dir = .
input_file = main.py
exec_directory = .
project_file = pyproject.toml
icon = src/frontend/graphics/logo.png

[python]
python_path =
packages =
# The wrapper/CI installs upstream Buildozer with Cython 3 support; preserve it.
android_packages = buildozer,cython==3.3.0

[qt]
qml_files = src/frontend/UI/RemoteNavigation.qml,src/frontend/UI/NavigationHistory.qml,src/frontend/UI/VideoSelection.qml,src/frontend/UI/SelectionDate.qml,src/frontend/UI/FirstRunSetup.qml,src/frontend/UI/NetworkMigration.qml,src/frontend/UI/NetworkCheck.qml,src/frontend/UI/PostQuantumSettings.qml,src/frontend/UI/DnsProviders.qml,src/frontend/UI/LicenseOfferContent.qml,src/frontend/UI/UkraineMessageContent.qml,src/frontend/UI/NotificationPanel.qml,src/frontend/UI/LicenseOfferDialog.qml,src/frontend/UI/UkraineMessageDialog.qml,src/frontend/UI/ApplicationStartup.qml,src/frontend/UI/ApplicationShutdown.qml,src/frontend/UI/UpdateNotes.qml,src/frontend/UI/AndroidMain.qml,src/frontend/UI/AndroidDownloadsPage.qml,src/frontend/UI/AndroidAccountPage.qml,src/frontend/UI/AccountPage.qml,src/frontend/UI/AccountDetail.qml,src/frontend/UI/CreatorAccountImport.qml,src/frontend/UI/AccountVault.qml,src/frontend/UI/AndroidSettingsPage.qml,src/frontend/UI/SettingsGroup.qml,src/frontend/UI/SettingsDestination.qml,src/frontend/UI/SettingsHelp.qml,src/frontend/UI/AndroidMorePage.qml,src/frontend/UI/InfoPage.qml,src/frontend/UI/SupportedWebsitesPage.qml,src/frontend/UI/FormScrollView.qml,src/frontend/UI/LicenseWidget.qml,src/frontend/UI/ProxyWindow.qml,src/frontend/UI/LocalFileDialog.qml,src/frontend/UI/PickerWarning.qml,src/frontend/UI/HelpButton.qml,src/frontend/UI/AccountLoginHelp.qml,src/frontend/UI/ScrollableMessageDialog.qml,src/frontend/UI/TorRouting.qml,src/frontend/UI/QualityComboBox.qml,src/frontend/UI/SmoothScrollView.qml,src/frontend/UI/SmoothWheelHandler.qml,src/frontend/UI/AppStrings.qml,src/frontend/UI/Theme.qml,src/frontend/UI/AppButton.qml,src/frontend/UI/AppTextField.qml,src/frontend/UI/AppComboBox.qml,src/frontend/UI/GuiLanguageSelector.qml,src/frontend/UI/AppSpinBox.qml,src/frontend/UI/ContrastOutline.qml,src/frontend/UI/ContentLanguageComboBox.qml,src/frontend/UI/ContrastPopupBackground.qml
excluded_qml_plugins =
# SVG images and icons need QtSvg even though Python never imports it directly.
modules = Core,Gui,Qml,Quick,QuickControls2,QuickLayouts,Network,Widgets,Svg
plugins =

[android]
wheel_pyside =
wheel_shiboken =
# Android's Qt loader discovers these in APK/lib. Without the network backend
# QNetworkInformation silently uses a dummy backend during Wi-Fi / mobile changes.
plugins = platforms_qtforandroid,imageformats_qsvg,iconengines_qsvgicon,networkinformation_qandroidnetworkinformation

[nuitka]
extra_args =

[buildozer]
mode = release
recipe_dir =
jars_dir =
ndk_path =
sdk_path =
local_libs =
arch = aarch64
