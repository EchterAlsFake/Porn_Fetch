# Building for iOS

Porn Fetch officially supports iOS 15.0 and later with a native ARM64 GUI. The IPA is installed through a sideloading tool that re-signs and provisions it; no jailbreak is required. Device testing includes an iPhone 7 on iOS 15.8.8.

The app checks for new iOS releases at startup after first-use setup. Settings
lets you disable startup checks or update dialogs and check manually. When a
new IPA is available, **Open downloads** opens the iOS download page. Install
the new IPA with your sideloading tool.

## Network privacy on iPhone and iPad

The device build supports DNS over HTTPS, ECH, proxy routing, hybrid TLS and
[app-level Tor routing](NETWORK_PRIVACY.md). Choose **All app traffic** in
the Tor settings to include websites and downloads. The services-only mode
leaves media on its own route. Keep Porn Fetch in the foreground during
transfers. iOS can suspend the app and interrupt its connections.

The app starts one embedded Tor client on demand. A private socket controls
the client. Turning Tor off closes its loopback SOCKS listener and circuits
and disables its networking. Turning it back on reuses the worker. After a
control connection failure, reopen the app to start a new worker. Requests
assigned to Tor fail if the client cannot connect.

Tor keeps guard state under Library/Application Support in the app container,
outside the shared Documents folder and excluded from backups. This routing
covers Porn Fetch alone. Local networks can still identify Tor use. Strict
post-quantum mode blocks the app's non-TLS onion service and requires hybrid
TLS for HTTPS destinations reached through Tor.

## Release builds

Choose `ios`, `gui` or `both` in **Cross-Platform Build Pipeline**. The reusable
[iOS device workflow](../.github/workflows/ios.yml) receives the version, original
run timestamp and channel. Its Monday and standalone runs build a test IPA
(version 0.0.0) without publishing it. The IPA needs provisioning and re-signing
before installation. Verify startup, a download and playback on a real phone.

The device workflow uses [PySide6-to-iOS](https://github.com/EchterAlsFake/PySide6-to-iOS)
and public sources. It requires no lab snapshot or write token. The independent
Intel simulator and historical experiments below still use the original lab.

## Dependency updates

The source of application requirements is [pyproject.toml](../pyproject.toml).
`[tool.pyside6-ios]` adds the GUI extra and omits the desktop browser extractor.
On every build, uv resolves the latest versions allowed by the project with
device markers, extras and transitive dependencies. It writes a disposable
`pylock.ios.toml` outside the project root. Installations use hashes from that
resolution. No previous vendor directory contributes packages to the next build.

Run the portable check from a checkout with an up-to-date uv installation.

```sh
uv run --no-project --python "$(cat ios-lab/.python-version)" python ios-lab/device/dependencies.py --check
```

It stages target wheels and the Python files from native source distributions,
applies the FFmpeg adapter, checks versions, and imports the providers selected
in `clients.py`. The isolated smoke test substitutes host extension binaries
only in a temporary test copy. A successful check doesn't test Apple's linker
or launch the GUI.

On macOS, missing device wheels use source recipes for chompjs, selectolax,
cryptography and curl-cffi. New unsupported extensions stop the build with the
package name. The cache keys include native sources, build scripts, tool versions
and the Python runtime. FFmpeg uses the reviewed source in `BUILD-REVISIONS.json`.
Its build generates the corresponding legal materials for the IPA and notices
archive. The QtAsyncio patch applies to files from the verified device wheel.

Both the Xcode bundle phase and IPA check compare the dependency inventory
against the staged files, including native framework links. The diagnostics
artifact contains the resolution and `dependencies.json`. Inspect these for
version differences if a release behaves differently from a local installation.

The device build links the ARM64 slice of
[iCepa Tor.framework](https://github.com/iCepa/Tor.framework) into the
signed `_ios_tor` Python extension. When updating Tor, check the release
and license hashes in [the iOS manifest](../ios-lab/device/tor/sources.json)
against the project [Tor version](../packaging/tor_sources.json). Run the
[device checks](../src/tests/manual/NETWORK_PRIVACY.md#ios) on the oldest
supported iOS version after updating the library.

### Updating the toolchain

The iOS build uses Python from [ios-lab/.python-version](../ios-lab/.python-version)
and PySide6 from [ios-lab/pyproject.toml](../ios-lab/pyproject.toml). These pins
are independent of the desktop and Android environments. Update
the verified runtime or device kit checksums in PySide6-to-iOS when changing
these inputs. An ABI change also requires matching bindings and extension
recipes. Keep iOS 15 as the minimum when auditing the rebuilt artifacts.

The files under `ios-lab/toolchain/` mirror the sibling project's toolchain
and the resources packaged with its CLI. After reviewing changes there, run
the sync command and verify the result.

```sh
python packaging/sync_ios_toolchain.py ../PySide6-to-iOS
python packaging/sync_ios_toolchain.py ../PySide6-to-iOS --check
```

### Local ARM64 device IPA

Use a clean work directory outside the checkout, macOS ARM64, Xcode 27.2,
the iOS Python version, uv, rustup, curl, rsync and the standard build tools.
Run the following from the repository root with Bash. Use a fresh output
directory for each IPA because the packager protects existing artifacts.

```sh
set -euo pipefail
export DEVELOPER_DIR=/Applications/Xcode_27.2.app/Contents/Developer
export PORN_FETCH_SOURCE="$PWD"
export IOS_APP_VERSION=0.0.0
work=$(mktemp -d)
python ios-lab/toolchain/kit.py "$work" --project ios-lab --env-file "$work/kit.env"
source "$work/kit.env"
bash ios-lab/device/setup-host.sh
export PATH="$IOS_DEPLOY_VENV/bin:$PATH"
python "$IOS_WORK_ROOT/lab/device/prepare-application.py"
bash ios-lab/device/build-ipa.sh
ls "$IOS_WORK_ROOT/output/"
```

## Historical lab and simulator

The remaining sections describe the October 2026 experiments. To reproduce
the original device scripts, use the revision recorded with that snapshot.
Use the release build above for current device dependencies.

### Download and verify

Install the GitHub CLI, GnuPG and zstd, authenticate `gh` with an account that
can read the draft, then download into an empty directory:

```sh
gh release download ios-iphone7-snapshot-2026-10-28 \
  --repo EchterAlsFake/Porn_Fetch --dir ios-snapshot
cd ios-snapshot
gpg --verify SHA256SUMS.asc SHA256SUMS
shasum -a 256 -c SHA256SUMS
cat ios-lab-full-snapshot.tar.zst.part-* | zstd -d | tar -xf -
```

Import the signer's [public key](https://github.com/EchterAlsFake/EchterAlsFake/blob/main/public-key_v3.asc) through your trusted channel before verifying.
The recorded fingerprint is
`7082BBFF855D47C6BB13C3BF6AC58B8CA26D1C5F` (Johannes Habel).
On Linux, `sha256sum -c SHA256SUMS` can replace `shasum`.

The four numbered parts are **one** zstd-compressed tar archive; concatenate
them in filename order. Compressed size is about 7.43 GB and the archived file
contents total about 21.16 GB. Allow additional disk space for downloads,
extraction, the current checkout, Xcode and rebuilding. All part sizes and hashes
are in [`snapshot-assets.json`](../ios-lab/snapshot-assets.json).

Extraction produces:

```text
ios-lab/
python-ios/3.15.0rc2/
```

Keep an untouched extracted copy if you need the historical state. For a baseline
rebuild, place these trees at the original macOS paths without overwriting an
existing lab:

```text
/Users/asuna/ios-lab/
/Users/asuna/.pyside6_ios/Python-iOS/3.15.0rc2/
```

For example, if neither destination exists:

```sh
test ! -e /Users/asuna/ios-lab && mv ios-lab /Users/asuna/ios-lab
mkdir -p /Users/asuna/.pyside6_ios/Python-iOS
test ! -e /Users/asuna/.pyside6_ios/Python-iOS/3.15.0rc2 && \
  mv python-ios/3.15.0rc2 /Users/asuna/.pyside6_ios/Python-iOS/3.15.0rc2
```

The original paths appear in generated projects, venv shebangs and native build
configuration. Restoring elsewhere requires updating those paths and rebuilding
or regenerating affected components. The snapshot's macOS tools and iOS binaries
cannot build or run natively on Linux.


## Prepare the workspace

Keep the current Git checkout at `/Users/asuna/Porn_Fetch` and the restored lab
at `/Users/asuna/ios-lab`. After restoration, overlay the maintained build sources
onto the restored lab, preserving its ignored dependency/build directories:

```sh
cd /Users/asuna/Porn_Fetch
rsync -a --exclude='.gitignore' ios-lab/ /Users/asuna/ios-lab/
export PORN_FETCH_SOURCE=/Users/asuna/Porn_Fetch
cd /Users/asuna/ios-lab
. ./env.sh
mkdir -p build device/artifacts
xcodebuild -version
xcrun --sdk iphoneos --show-sdk-path
.venv/bin/python --version
.venv/bin/pyside6-ios-deploy --help
test -x device/tools/ldid
test -d device/qt-ios15/lib/cmake/Qt6
test -d /Users/asuna/.pyside6_ios/Python-iOS/3.15.0rc2/Python.xcframework
```

Use a normal macOS Terminal user. Do not run the build or Simulator as root.
Complete Xcode's first-launch setup if requested. The deployment environment
must have `pyside6-rcc` and `pyside6-ios-deploy` from the matching 6.12.0 host tools.
If a restored venv cannot start, recreate it at the same path with Python 3.13
and the package versions recorded in `HOST-ENVIRONMENT.json`; the custom host
generator wheel is preserved under `device/artifacts/`.

## Install and launch on the phone

Use the already configured palera1n rootless phone with SSH, `sudo`, `uicache`,
and `uiopen`. Jailbreak installation itself is outside this build guide.
Create your own `ios-lab/ssh/config` and private key; these are not in the
snapshot. For example, replace the host, user and identity values:

```sshconfig
Host ios-phone
    HostName YOUR_PHONE_ADDRESS
    User mobile
    IdentityFile /absolute/path/to/your/private_key
    IdentitiesOnly yes
```

Verify the host key and key authentication in your terminal, then deploy:

```sh
cd /Users/asuna/ios-lab/device
ssh -F ../ssh/config ios-phone 'uname -m'
sh deploy-app.sh PornFetch
```

The script stops the lab app, replaces
`/var/jb/Applications/PornFetch.app`, registers it and launches bundle ID
`local.asuna.PornFetch`. Installation prompts for the phone user's sudo password;
the script does not store it. The app's separate data container is retained.

The launcher writes `Documents/PornFetch/ios-runtime.log` in its data container.
Downloads and runtime files live in `Documents/PornFetch`; Files sharing exposes
the Documents folder. Licensing uses Qt's writable AppDataLocation. Container
UUIDs vary, so do not reuse the historical absolute data-container path.

Verify the actual interface on the phone and inspect its runtime log. A successful
Xcode build alone does not establish successful launch, rendering or downloading.
Representative downloads and playback are manual, opt-in checks.

## Rebuild device dependencies from preserved sources

This section is optional when reusing the restored kit. Source revisions and
hashes are in [`BUILD-REVISIONS.json`](../ios-lab/device/BUILD-REVISIONS.json)
and [`native-build-manifest.json`](../ios-lab/pornfetch/native-build-manifest.json).
Keep simulator and device build products separate.

### Qt and PySide

Qt sources are under `device/qt-src/`: qtbase, qtshadertools, qtsvg,
qtdeclarative, qt5compat, and pyside-setup, all at the recorded 6.12.0 revisions.
The snapshot already contains the patched Qt source. If replacing qtbase with
a fresh checkout at its pinned revision, apply
`device/patches/qtbase-ios15.patch` once, before building. Do not reapply it to
the restored source. It includes the older Mach-semaphore implementation with
its upstream license notice.

```sh
cd /Users/asuna/ios-lab/device
sh build-qt-host.sh
sh build-qt-host-modules.sh
sh build-qt-device-base.sh
sh build-qt-modules.sh
PYSIDE_MODULES=Core,Gui,Network,OpenGL,Svg sh build-pyside.sh
sh build-pyside.sh --reuse-build
```

The first PySide pass builds OpenGL before the full Quick bindings so its
generated headers are available. The second uses the default complete subset:
Core, Gui, Network, OpenGL, Svg, Qml, Quick, QuickControls2. The kit is static,
arm64, with deployment target 15.0. Target compilation enables errors for
unguarded newer Apple APIs. Host QML tools are built separately; disabling
`qml_animation` there skips unneeded host Qt Quick libraries.

Confirm `device/wheels/` contains one full matching PySide/shiboken pair before
regenerating the app. The manifest distinguishes the earlier Core-only wheels
from the full application wheels. Their names are the same; their hashes differ.
Locally rebuilt wheel hashes may differ from the archived artifacts.

## Intel simulator

This target was verified on an x86_64 Mac, with an iOS 26.3 simulator runtime,
official Qt/PySide 6.12.0 Intel simulator wheels (minimum iOS 18), the same
embedded Python, and separately compiled x86_64 native dependencies. It does not
use the phone's iOS 15 kit or FFmpeg adapter. Apple Silicon simulator builds need
a different wheel/native target and have not been validated.

Restore the snapshot and overlay the maintained scripts as above. If the runtime
is missing, `sh setup-simulator.sh` runs Xcode setup and downloads a universal
iOS runtime; use Xcode to create a simulator if necessary. Select its actual UUID:

```sh
cd /Users/asuna/ios-lab
. ./env.sh
xcrun simctl list devices available
export SIM_ID=YOUR_SIMULATOR_UUID
sh run-native.sh "$SIM_ID"
cd pornfetch
../.venv/bin/python prepare-application.py
bash run-application.sh
```

Preparation uses the restored unpacked official wheel kit at
`qt/deployment/ios_x86_64_simulator/_wheels`, applies the repository's QtAsyncio
patch for embedded Python 3.15, and generates the app project. The launcher
boots the simulator, builds, installs and opens the real app. Use
`bash run-application.sh --launch-only` to reopen an already installed build.
Runtime output is in `ios-lab/build/app-runtime.log` and `.err`.

The VM launcher selects `QT_QUICK_BACKEND=rhi`, `QSG_RHI_BACKEND=opengl` and
`QSG_RENDER_LOOP=basic`. Qt's software adaptation produced a black window in
that VM. These overrides do not belong in the physical-device launcher.

To rebuild the simulator dependencies from the preserved inputs:

```sh
cd /Users/asuna/ios-lab/pornfetch
sh build-libffi.sh
LIBFFI_IOS_PREFIX="$PWD/native/libffi-ios" sh build-small-extensions.sh
../.venv/bin/python build-selectolax.py
../.venv/bin/python build-curl-wrapper.py
sh build-openssl.sh
sh build-cryptography.sh
../.venv/bin/python prepare-pure-deps.py
../.venv/bin/python prepare-probe.py
bash run-probe.sh
../.venv/bin/python prepare-application.py
bash run-application.sh
```

`run-probe.sh` expects the selected simulator to be booted; `run-native.sh`
above establishes that state. The Rust toolchain needs `x86_64-apple-ios`.
`prepare-qt.sh` can regenerate the initial Qt simulator probe using official
wheels, but it is not a bootstrap for the full app's native dependencies.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Missing kit, vendor package, source archive or signing tool | For historical builds restore the complete snapshot. For releases rerun kit preparation |
| Generated project uses an obsolete repository path | Export `PORN_FETCH_SOURCE` and rerun preparation without `--stage-only` |
| Python version rejected by project installation | Use the isolated lab environments; do not install the desktop project into embedded Python |
| Newer-iOS symbol or minimum-OS loader failure | Use the patched device Qt kit and arm64/iOS 15 native artifacts, not official iOS 18 wheels |
| Phone UI is black | Check the main executable's GPU entitlement and scene metadata from the finalizer |
| Simulator UUID not found | Select an available device and export its `SIM_ID`; archived CoreSimulator devices are not included |
| Download has `.mp4` name but is unplayable MPEG-TS | Verify `_ios_ffmpeg` is bundled, the base_api patch is applied and remuxing is enabled |

For upstream background, see [Qt for Python's iOS deployment tool](https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-ios-deploy.html),
[Qt's supported iOS configurations](https://doc.qt.io/qt-6/ios.html), and
[CPython's iOS embedding and extension packaging](https://docs.python.org/3.15/using/ios.html).
The local patches and jailbreak installation steps extend beyond those supported
upstream workflows.
