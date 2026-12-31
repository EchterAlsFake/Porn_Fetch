
[app]

# title of your application
title = Porn Fetch

# project directory. the general assumption is that project_dir is the parent directory
# of input_file
# Infer from input_file so copied specs still resolve the application root.
project_dir =

# source file path
input_file = main.py

# directory where exec is stored
exec_directory = .

# path to .pyproject project file
project_file =

# application icon
icon = src/frontend/graphics/logo_transparent.png

[python]

# python path
python_path =

# python packages to install
# ordered-set = increase compile time performance of nuitka packaging
# zstandard = provides final executable size optimization
packages = Nuitka,zstandard,ordered-set

# buildozer = for deploying Android application
android_packages = buildozer,cython

[qt]

# comma separated path to qml files required
# normally all the qml files required by the project are added automatically
qml_files =

# Automatic QML exclusions also remove libQt6Test, which Python diagnostics use.
excluded_qml_plugins = QtQuick3D,QtCharts,QtWebEngine,QtSensors

# qt modules used. comma separated
modules = Network,QuickControls2,Quick,OpenGL,Core,Qml,Gui,Widgets

# qt plugins used by the application
plugins = qml,xcbglintegrations,iconengines,platformthemes,platforms,imageformats,platforminputcontexts

[android]

# path to pyside wheel
wheel_pyside =
 
# path to shiboken wheel
wheel_shiboken =

# plugins to be copied to libs folder of the packaged application. comma separated
plugins =

[nuitka]

# usage description for permissions requested by the app as found in the info.plist file
# of the app bundle
# eg = extra_args = --show-modules --follow-stdlib
macos.permissions =
mode = standalone

# (str) specify any extra nuitka arguments
# Qt QML directories contain static archives; Nuitka can treat them as DLLs.
# Exclude them before Linux RPATH patching: patchelf only accepts ELF binaries.
extra_args = --lto=yes --python-flag=no_docstrings --python-flag=no_asserts --noinclude-dlls=*.a --noinclude-dlls=*/plugins/imageformats/libqpdf.* --noinclude-qt-plugins=styles --noinclude-qt-plugins=printsupport --noinclude-qt-plugins=mediaservice --assume-yes-for-downloads --include-data-files=src/frontend/UI/*.qml=src/frontend/UI/ --include-data-files=src/frontend/UI/*.qmlc=src/frontend/UI/ --include-data-files=src/frontend/resources.rcc=src/frontend/resources.rcc --include-data-files=docs/url-routing-audit/profile-fixtures.json=src/backend/profile_fixtures.json --noinclude-data-files=.private/** --noinclude-data-files=.venv/** --noinclude-data-files=.buildozer/** --noinclude-data-files=deployment/** --noinclude-data-files=*.app/** --noinclude-data-files=scripts/** --noinclude-data-files=packaging/** --noinclude-data-files=docs/** --noinclude-data-files=.github/** --noinclude-data-files=src/tests/** --noinclude-data-files=demos/** --noinclude-data-files=src/frontend/screenshots/** --noinclude-data-files=src/frontend/translations/ts/** --noinclude-data-files=p4a-recipes/** --remove-output --show-memory --company-name=None --product-name=PornFetch --file-version=3.9 --product-version=3.9 --copyright=JohannesHabel --enable-plugin=data-files --include-package-data=certifi --include-package-data=fido2:public_suffix_list.dat

[buildozer]

# build mode
# possible options = [release, debug]
# release creates an aab, while debug creates an apk
mode = debug

# contrains path to pyside6 and shiboken6 recipe dir
recipe_dir =

# path to extra qt android jars to be loaded by the application
jars_dir =

# if empty uses default ndk path downloaded by buildozer
ndk_path =

# if empty uses default sdk path downloaded by buildozer
sdk_path =

# other libraries to be loaded. comma separated.
# loaded at app startup
local_libs =

# architecture of deployed platform
# possible values = ["aarch64", "armv7a", "i686", "x86_64"]
arch =
