[app]
android.add_jars = /home/asuna/PycharmProjects/Porn_Fetch/deployment/jar/PySide6/jar/Qt6Android.jar,/home/asuna/PycharmProjects/Porn_Fetch/deployment/jar/PySide6/jar/Qt6AndroidBindings.jar,/home/asuna/PycharmProjects/Porn_Fetch/deployment/jar/PySide6/jar/Qt6AndroidMultimedia.jar,/home/asuna/PycharmProjects/Porn_Fetch/deployment/jar/PySide6/jar/Qt6AndroidNetwork.jar,/home/asuna/PycharmProjects/Porn_Fetch/deployment/jar/PySide6/jar/Qt6AndroidNetworkInformationBackend.jar,/home/asuna/PycharmProjects/Porn_Fetch/deployment/jar/PySide6/jar/Qt6AndroidQuick.jar
android.skip_update = True
icon.adaptive_background.filename = /home/asuna/PycharmProjects/Porn_Fetch/src/frontend/graphics/icon_background.png
icon.adaptive_foreground.filename = /home/asuna/PycharmProjects/Porn_Fetch/src/frontend/graphics/icon_foreground.png
p4a.hook = /home/asuna/PycharmProjects/Porn_Fetch/scripts/android_storage_hook.py
title = Porn Fetch
package.name = app
package.domain = to.pornfetch
source.dir = /home/asuna/PycharmProjects/Porn_Fetch
source.include_exts = py,png,jpg,qml,js,json,txt,rcc
source.exclude_patterns = *
source.include_patterns = main.py,license,licenses/*,src/backend/*,src/cli/*,src/database/*,src/frontend/,src/frontend/*.py,src/frontend/resources.rcc,src/frontend/ui/*,src/frontend/graphics/*,src/licensing/*,src/shared/*,docs/url-routing-audit/,docs/url-routing-audit/profile-fixtures.json
version = 3.9.0
requirements = python3==3.15.2,hostpython3==3.15.2,shiboken6,PySide6,certifi,cffi==2.1.1,charset-normalizer,chompjs,openssl==3.5.9,cryptography==50.0.2,curl_cffi==0.17.0,eaf_base_api==5.0.0,filelock,idna,m3u8,markdown-it-py,python-dateutil,selectolax,unofficial-api-for-beeg==1.8.0,unofficial-api-for-bellesa>=1.1.0,unofficial-api-for-eporner==3.1.0,unofficial-api-for-porn>=0.2.1,unofficial-api-for-porndoe>=2.0.0,unofficial-api-for-pornhat>=0.2.0,unofficial-api-for-pornhub>=6.0.3,unofficial-api-for-porntrex==2.1.0,unofficial-api-for-redgifs==1.2.0,unofficial-api-for-redtube==2.1.0,unofficial-api-for-spankbang>=3.0.0,unofficial-api-for-thumbzilla>=2.0.0,unofficial-api-for-tube8==2.1.0,unofficial-api-for-xfreehd>=2.0.1,unofficial-api-for-xhamster>=3.0.0,unofficial-api-for-xnxx==3.1.0,unofficial-api-for-xvideos>=3.0.0,unofficial-api-for-youporn==2.1.0,unofficial-api-for-youjizz==0.3.0,cachetools>=7.0.0,tenacity>=9.2.1,json5,six,platformdirs,tuf,securesystemslib,urllib3,unofficial-api-for-empflix==2.1.0,unofficial-api-for-tnaflix==2.1.0,PyJWT
orientation = portrait, landscape
android.manifest.orientation = unspecified
fullscreen = 0
android.archs = arm64-v8a
android.allow_backup = True
presplash.filename = /home/asuna/PycharmProjects/Porn_Fetch/src/frontend/graphics/logo_square.png
android.ndk_path = /home/asuna/.pyside6_android_deploy/android-ndk/android-ndk-r28c
android.ndk = 28c
android.release_artifact = apk
android.sdk_path = /home/asuna/.pyside6_android_deploy/android-sdk
android.api = 36
android.minapi = 28
android.ndk_api = 28
android.no-byte-compile-python = True
p4a.bootstrap = qt
p4a.local_recipes = /home/asuna/PycharmProjects/Porn_Fetch/deployment/recipes
p4a.branch = develop
p4a.commit = HEAD
android.permissions = android.permission.INTERNET, android.permission.ACCESS_NETWORK_STATE, android.permission.WRITE_EXTERNAL_STORAGE
p4a.extra_args = --qt-libs=Core,Network,Gui,OpenGL,Widgets,Qml,Quick,QuickControls2,Test --load-local-libs=plugins_platforms_qtforandroid --init-classes=
icon.filename = /home/asuna/PycharmProjects/Porn_Fetch/src/frontend/graphics/logo_square.png
source.exclude_dirs = src/tests,src/frontend/screenshots,src/frontend/translations/ts,scripts,packaging,demos,p4a-recipes,build,native
android.ant_path = /usr/share/ant

[buildozer]
log_level = 2
warn_on_root = 1
bin_dir = /home/asuna/PycharmProjects/Porn_Fetch

