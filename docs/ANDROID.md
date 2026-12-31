# Android

Porn Fetch has an Android GUI. After the first-launch notices, setup asks you to
choose a video folder with Android's system picker. Open or create a folder and
allow Porn Fetch to use it. On Android 10+, you can instead select **Use shared
Downloads/Porn Fetch**, which saves through Android's MediaStore without a picker
or broad storage permission. This also works on TV and Automotive images whose
file picker only displays a "not supported" message. Shared files remain after
uninstalling Porn Fetch. Cancelling the picker returns to setup so you can try
again or use that alternative. An existing destination skips this step; the
choice is retained across launches.
Completed videos are copied there automatically. Change the folder in
**Settings → Downloads → Save completed videos to**.
The MediaStore fallback needs a new APK containing `PornFetchStorage.java`; a
Python-only update to an older APK cannot add the native helper. Android 9 still
requires a working document-tree picker.
Android has no persistent download history or statistics. Notifications do not
keep downloads running after Android stops the app.

## Free up space

Finish or stop active downloads, then open **Settings → Free up space**.
Review the estimate before confirming. The queue stays intact, but removing
saved parts can make paused downloads start over.

Porn Fetch also checks private copies against the current export folder.
It only removes a copy if it can read the exported file and verify that the
contents match. If you changed folders or revoked access, some copies may
remain. The estimate includes copies awaiting verification. The final message
shows how much data was removed.

## Layout

The interface supports portrait and landscape. Android chooses the orientation
using the device's normal behavior and the user's rotation settings. Layouts
adapt to the available window width, with no separate orientation rules for
phones, tablets, TV or Automotive devices. The build wrapper preserves this
policy when regenerating deployment settings; existing APKs need a rebuild.

The app checks for updates at startup after setup. Under Settings → System & data,
you can disable startup checks or update dialogs and check manually. Installing
an offered update downloads and verifies the APK before Android asks you to
confirm installation.

To preview the layout on desktop:

```sh
uv run --no-sync main.py --android
```

This checks the layout only. Android storage, signing and notifications need a
real device. See [GUI translations](TRANSLATING.md) for language previews.

## Android TV and Google TV

The APK includes a TV launcher entry and banner and does not require a touchscreen.
On TV, the interface uses larger default text and a screen-edge margin. The shared
remote navigator supplies directional focus and a visible outline across Downloads,
Account, Settings, Info, Creators, the website catalog and their dialogs.

- Use the D-pad to move between controls and center/Enter to activate them. In
  the sidebar, Up/Down selects a navigation control; center opens its page and
  Right returns focus to the page. Tab and Shift+Tab remain available.
- Focus follows controls as content scrolls. Download lists support navigation
  through rows created while scrolling, including their individual actions.
- On devices without touch, center starts editing a text field using Android's
  input method. Back finishes editing; arrows then move between controls again.
  Long document readers scroll with Up/Down and let Left/Right leave the reader.
- Sliders and number controls use center to enter adjustment, arrows to change
  the value, and Back to return to navigation.
- Center opens a combo box. Its popup uses native arrow selection. Back closes
  a popup before navigating the page, restoring the opener after the transition.
- Web links on TV show their address in the app so they can be opened on a phone
  or computer. They do not require a browser installed on the TV. The Android
  license section also accepts pasted license-file contents without a file picker.
- **Use shared Downloads/Porn Fetch** is available in setup, Settings and the
  Add videos panel on Android 10+ so a missing folder picker does not block storage.

Offline checks cover the shared navigation behavior and Android startup. Native
TV launcher appearance, the Android keyboard, system Back returning home, update
installation and complete downloads still require a rebuilt APK on a TV device.
Android Automotive OS also uses the shared interface, with car layout,
vehicle-restriction monitoring and delivered rotary-input support. See
[Automotive](AUTOMOTIVE.md) for research, platform distinctions and the separate
OEM-managed rotary integration limits.

For a device check, complete setup and then add a URL, select a quality, start,
stop and resume a download using only a remote. Visit every sidebar page, open
and close help/error/update dialogs, scroll a long queue, and verify the focused
control stays visible. Return home using Back from the root page. Repeat ordinary
touch entry on a phone to check that the native keyboard and touch layout remain
usable. Do not clear an existing installation's data to repeat setup.

## Build an APK

Use Linux and a separate Python 3.15 environment. Install Git, a C/C++ compiler,
make, CMake, Ninja, zip/unzip, autoconf, automake, libtool, pkg-config and JDK 21.
Install Apache Ant as well: `sudo pacman -S --needed apache-ant` on Arch Linux,
or `sudo apt-get install ant` on Debian/Ubuntu. The wrapper finds its installation
through `ANT_HOME`, the resolved `ant` executable on `PATH`, or a valid configured
`android.ant_path`. It reports a missing installation before building, rather
than downloading Buildozer's legacy Ant archive or writing into `/usr/share`.
The working toolchain uses SDK Platform 36, Build Tools 36.0.0 and
**NDK r28c (28.2.13676358)**. The minimum Android version is API 28.
See the [companion setup guide](https://github.com/EchterAlsFake/PySide6-to-Android#environment-setup-sdkndk)
for SDK installation. Set `ANDROID_HOME` to your SDK directory, then install
and accept the required packages:

```sh
"$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" \
  'platform-tools' 'platforms;android-36' 'build-tools;36.0.0' 'ndk;28.2.13676358'
"$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" --licenses
# Buildozer also looks for tools/bin/sdkmanager. Keep any existing tools folder.
if [ ! -e "$ANDROID_HOME/tools" ]; then
  ln -s "$ANDROID_HOME/cmdline-tools/latest" "$ANDROID_HOME/tools"
fi
"$ANDROID_HOME/tools/bin/sdkmanager" --version
```

The build wrapper also creates this compatibility link automatically when
`tools` is absent. It supports both `cmdline-tools/latest` and the direct
`cmdline-tools` layout installed by Qt's `cross_compile_android/main.py
--download-only --auto-accept-license` helper. It links the whole directory so
sdkmanager can find its libraries. Existing `tools` directories and symlinks are
preserved; an unusable one produces an error before compilation.

From the repository root, create the host environment outside the checkout:

```sh
uv venv --python 3.15 ../pornfetch-android-env
export VIRTUAL_ENV="$(cd ../pornfetch-android-env && pwd)"
export UV_PROJECT_ENVIRONMENT="$VIRTUAL_ENV"
export PATH="$VIRTUAL_ENV/bin:$PATH"
uv sync --upgrade --extra gui --extra build --extra android-build
uv pip install --python "$VIRTUAL_ENV/bin/python" 'PySide6==6.12.0' 'Cython==3.3.0' \
  'buildozer @ git+https://github.com/kivy/buildozer.git@fe2a18cfedd28d45329d47eae8545c81c6e8fe9a'
```

Buildozer's pinned commit supports Cython 3; release 1.6.0 requires Cython <3.
The wrapper installs that same pinned commit into the selected build environment
when it is missing or different, preventing the local Cython dependency conflict.
These host tools must match the selected target wheels. Do not install desktop
wheels into the Android app.

Download the PySide6 and Shiboken6 wheels from
[6.12.0-api28](https://github.com/EchterAlsFake/PySide6-to-Android/releases/tag/6.12.0-api28).
Use the `cp315-cp315` pair for your architecture. Verify the original downloads
against `packaging/android_wheels.sha256` before the wrapper patches them.
To download and verify all four pairs with GitHub CLI:

```sh
mkdir -p android-wheels
gh release download 6.12.0-api28 --repo EchterAlsFake/PySide6-to-Android \
  --pattern '*cp315-cp315-android_*.whl' --dir android-wheels
(cd android-wheels && sha256sum -c ../packaging/android_wheels.sha256)
```

Build a debug APK for your own device (replace the SDK paths):

```sh
./build_android.sh --architecture aarch64 --wheels-dir "$PWD/android-wheels" \
  --sdk-path "$ANDROID_HOME" --ndk-path "$ANDROID_HOME/ndk/28.2.13676358" \
  --build-mode debug --output-dir "$PWD/dist/android"
```

Architectures are `aarch64`, `armv7a`, `x86_64`, `i686`, or `all`.
The wrapper stages a checksum-verified Tor runtime for each architecture
before deployment and checks the ELF architecture of `libTor.so` in the APK.
[Tor Browser 16](https://blog.torproject.org/new-release-tor-browser-160/)
discontinued the Android x86 package. The `i686` build uses the Linux x64
NDK toolchain, Perl and the pinned Tor, OpenSSL and libevent sources instead.
Other Android ABIs use the Tor Project expert bundles. The app starts Tor on
demand from the native library directory, without root or a device VPN.
See [network privacy](NETWORK_PRIVACY.md) for scope and limitations.

The wrapper regenerates machine paths from the tracked templates, patches Qt
and QtAsyncio, extracts the required JARs and checks the APK. Use `--clean`
after changing native recipes or Qt wheels. Downloaded archives are retained.
Wheel discovery skips older Python ABIs, and explicitly supplied incompatible
wheels fail with an explanation. A Python 3.14 Shiboken wheel with the Python
3.15 runtime fails in Android's native loader before Python starts, reporting
`libpython3.14.so not found`. After replacing such wheels, use `--clean` once
to remove their cached native libraries. Local builds now run the same APK
runtime check as CI before signing, including Python references in Qt bindings.
The wrapper keeps `.buildozer/` between runs. Qt preload libraries must be named
`libQt*.abi3.so` in the APK so Android 13 extracts them; the assembly hook does this.
The deployment patch preserves the template's Qt modules during PySide's base
configuration initialization. The template explicitly includes QtSvg and its
SVG image/icon plugins in the APK's native library folder so payment logos,
flags and help icons render on Android. The APK check requires these libraries.
It also requires the Android Qt network information plugin and checks the
Python bundle for PyJWT and the hybrid TLS guard in both halves of curl_cffi.
Licensing imports PyJWT before the first-use screen.

Rebuild and install the APK after changing `PornFetchPlatform.java`. Its
default-network callback updates the timestamp of an empty app-private file
named `default-network.signal`. The GUI watches this file and uses Qt network
notifications as a fallback if the bridge is unavailable. Test switches with
both networks available as described in the
[Android privacy checks](../src/tests/manual/NETWORK_PRIVACY.md#android).

Every build is aligned, signed and verified automatically. The default build
mode is release: it uses `my-release-key.jks` / `my-key-alias` in the project root
when present, otherwise it uses the standard `~/.android/debug.keystore`.
Debug builds use that debug key too. The wrapper creates it with JDK `keytool`
when missing and reuses it on later builds, without password prompts.
The final output is `app-signed.apk` in the project root or `--output-dir`;
`--architecture all` adds architecture suffixes. Alignment intermediates stay
in a temporary directory. Signing tools are found on `PATH` or in the selected
SDK's `build-tools` directory.

Supply a release key explicitly with `--keystore` and `--key-alias`.
An explicit missing keystore or a signing failure stops the build, preserving
any previous signed output. Set `ANDROID_KEYSTORE_PASSWORD` and
`ANDROID_KEY_PASSWORD` to sign without prompts; `ANDROID_KEY_ALIAS` sets the
default release alias. Otherwise apksigner asks for release passwords.
A development key cannot update an official installation signed with a different
key. Keep your own key safe if you want to update your builds.
Android or security software may warn about sideloaded or self-built APKs.

The **Cross-Platform Build Pipeline** has an `android` target for all four ABIs.
It uses the same wrapper and release signing credentials when configured.
Build-only runs without credentials produce debug-signed, installable APKs;
publishing requires complete release credentials. See [release operations](RELEASING.md) for signing
secrets and publication. SDK, native recipes and target wheels are updated as a
set; ordinary Python package resolution uses fresh compatible dependencies.

## Termux CLI

Termux runs the CLI without Qt. Its system Python must be 3.15. From this checkout:

```sh
bash scripts/install_termux.sh
.venv-termux/bin/python Porn_Fetch_CLI.py
```

The script installs system build tools, FFmpeg and current compatible Python
packages. Some native dependencies may need compilation. It runs from source;
it does not promise a portable Android executable. Use current Termux packages.

## Check on a device

Check startup, touch and Back navigation, the keyboard, URL loading, license
import, account login, pause/resume, and output-folder access after a restart.
Try a phone and a tablet in both orientations. Confirm completed files play.
Successful compilation alone does not show that these features work on a device.
