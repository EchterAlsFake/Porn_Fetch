# Build and publish a release

For a personal unsigned build, use [the installation guide](INSTALLATION.md).
This page is for maintainers publishing official artifacts.

## Build inputs

Run **Cross-Platform Build Pipeline** from the intended commit. Choose a full
three-part numeric `release_version` (major.minor.patch), such as `3.9.77`, and a target: `cli`, `gui`, `both`,
`android`, or `ios`. GUI includes Android and iOS; CLI-only skips both. Mobile-only targets skip desktop builds. Optional experimental
architectures have separate checks. A tag build uses the tag's version.

The experimental RISC-V job uses GCC 14 explicitly. Ubuntu 24.04's default
GCC 13 rejects the `-mno-omit-leaf-frame-pointer` flag inherited from Python 3.15
when compiling native dependencies.

The iOS build uses the project Python from `.python-version` for both the
deployment environment and the embedded framework. It selects the project's
Qt version, resolves current dependencies for ARM64 iOS, and compiles missing
extensions from source. Run `uv run --no-sync python ios-lab/device/dependencies.py --check`
to check imports before release. See the [device build guide](iOS.md) for kit
updates, build artifacts and local testing.

CI resolves current compatible Python dependencies with `uv sync --upgrade`.
It does not use a committed `uv.lock`. Each job keeps its environment unchanged
after setup and records dependency information with its legal/build output.
GitHub Actions are pinned to verified commits, with daily Dependabot updates.
Keep this latest-dependency policy and python-for-android's `develop`/`HEAD`
selection: Qt currently requires that branch. Release jobs deliberately do not
use `uv.lock`. PocketBase build downloads are checked against the committed
`packaging/pocketbase_checksums.json`; update that manifest when changing its
version. Both build-time fetch entry points share the verified downloader.
Native mobile wheels and checksum-verified tool/source downloads keep matching
versions and hashes. Review and update those together.

All binaries and update metadata use the chosen version and the original workflow
timestamp. A rerun keeps that timestamp. Use a newer version than the published
one. CLI publication checks this before compilation. After changing source or
workflow files, start a new run; rerunning an old job uses its old commit.

GitHub release asset collection copies existing GUI archives, installers, mobile
packages, checksums and platform-specific legal archives unchanged. Only CLI
payloads are bundled with their helpers. Shared files such as `LICENSE` remain
inside bundles and legal archives, avoiding filename collisions between platforms.

Start with publication disabled. Inspect the build logs, signatures and platform
smoke checks. Then test the actual artifacts on clean systems. Passing Python
tests is not a substitute for installation and device tests.

## First v4.0 Beta test run

Run the workflow from the updated `master`, with these inputs:

| Input | First artifact test | Later public Beta/update test |
| --- | --- | --- |
| `release_version` | An unused version such as `3.99.1` | A newer unused version such as `3.99.2` |
| `release_channel` | `beta` | `beta` |
| `build_target` | `both` | `both` |
| `experimental_builds` | `false` initially | Enable separately when testing those targets |
| `create_release` | `false` | `true` only to publish a GitHub prerelease |
| `deploy_repositories` | `false` | `true` for desktop update delivery |
| `deploy_cli_updates` | `false` | `true` for CLI update delivery |
| `deploy_website` | `false` | `true` for the catalog, mobile packages and Android feed |
| `legal_review_complete` | `false` is sufficient for artifact-only builds | Set according to the completed review when publishing |

These example Beta numbers leave `4.0.0` available for the final Stable release.
The workflow accepts numeric versions only, not `4.0.0-beta.1`. Publishing Beta
`4.0.0` would require a higher numeric version for the later Stable release;
the same version cannot be promoted or rebuilt with different bytes.

`both` covers desktop GUI/CLI plus Android and iOS. Verify the downloaded artifacts'
version and Beta identity, run the manual checklist, and explicitly select Beta
in an existing installation: existing preferences intentionally remain Stable.
An artifact-only run does not publish feeds or test update delivery.

For an update test, first install an older candidate, publish a newer Beta with
the required switches above, then verify that Beta subscribers see it while
Stable subscribers do not. Check actual installation, including Android signing
identity and permission return. Website-only retry is available through the
separate publication workflow; it must reuse the original build identity.
`create_release=true` also requests desktop/CLI feed publication for applicable
targets, so it is not a build-only switch.

There is no automatic Beta build schedule. **Refresh Update Metadata** runs
`19 3 */3 * *`: at 03:19 UTC on days 1, 4, 7, and so on of each month, subject to
GitHub scheduling delays. It renews signatures/expiry and metadata counters;
it does not build, promote or publish new application versions. It can also be
dispatched manually. Before the first publication, missing channel feeds are
skipped. After publication, run it and verify that release versions and payload
hashes remain unchanged while metadata versions/expiry advance. A successful
empty-feed run alone does not verify renewal of a published Beta.

## Stable and Beta channels

Choose `release_channel` in the build workflow. It stamps `BUILD_CHANNEL`, the
frozen CLI build identity, signed update metadata, the website catalog and the
GitHub prerelease flag. Stable is the default, including numeric tag builds.
The GitHub Environment named `beta` still stores signing/deployment credentials;
its name does not select an application's update channel.

Versions remain numeric `major.minor.patch`, with a newer version for each build:
for example Stable 3.9.1, Beta 3.9.2, then Stable 3.9.3. Do not republish different
bytes or promote a Beta build under the same version. The immutable website
catalog rejects conflicting reuse. An existing-build website retry must match
that build's `release-identity` artifact, including channel, commit and timestamp.
Builds predating that artifact require a new build for this publication workflow.
The separate Python packaging job stamps the same release version/channel before
building its wheel and sdist, installs the wheel into a fresh environment and
runs the offline CLI checks outside the checkout. These distributions are included
in GitHub releases; ordinary validation artifacts are named `development-python`.
Requested experimental CLI builds must pass before any CLI/GitHub publication.

Stable subscribers check only Stable. Beta subscribers check both signed feeds
and receive the newer eligible release, including a newer Stable release. Both
frontends save their preference independently of the installed build's channel.
Existing settings migrate to Stable; fresh installations follow `BUILD_CHANNEL`.
Switching to Stable never downgrades a newer Beta installation. Component
management also refuses repositories older than the installed application.

The application uses these independent feeds and metadata caches:

- Desktop: `https://api.pornfetch.to/repo/{channel}/{platform}/`
- CLI: `https://api.pornfetch.to/repo/cli/{channel}/`
- Android: `https://pornfetch.to/repo/android/{channel}/`
- iOS: the existing website catalog, filtered by the same eligibility policy;
  installation remains manual sideloading.

Every signed release/target identifies its actual channel. Clients reject a
channel mismatch and never fall back to unsigned discovery. An accepted desktop
offer pins its manifest and payload hashes. Android rechecks the offered version
and APK hash before installation. CLI overrides such as `self-update --channel
beta --check` apply only to that invocation; interactive Settings saves a choice.
For a development CLI repository override, `PORNFETCH_CLI_UPDATE_REPO_URL` is an
exact feed URL; `{channel}` in that URL enables testing two independent feeds.

Deploy in this order:

1. Deploy the Server's Android publication/routes and both Caddy snippets.
   The channel is part of `/ci/android-updates/{channel}` and
   `/repo/android/{channel}/...`; publication verifies it against the catalog.
2. Deploy `pornfetch-infrastructure/ops/release_intake.py`. Desktop and CLI
   uploads use `X-CI-Channel`; Caddy's existing `/repo/*` static mapping already
   serves the new desktop/CLI directories. The metadata refresh endpoint is
   `/ci/deploy/ifw-metadata` and may only renew an unchanged release and targets.
3. Publish and verify the first channel repositories, then distribute the clients.
   Missing feeds return no offer; invalid or expired feeds remain errors.

Stable desktop publication also updates the legacy desktop endpoint when its
version is newer. Stable CLI publication signs a separate legacy snapshot with
its own advancing TUF counters. These bridge builds let older clients upgrade
and acquire the channel setting. A higher legacy version is retained until
Stable overtakes it. Beta publications do not replace those compatibility feeds.
The legacy Android publisher retains its prior Stable-preference behavior.

The scheduled **Refresh Update Metadata** workflow renews Stable, Beta and legacy
feeds. Desktop, CLI and Android refresh jobs share concurrency groups with their
respective publishers. Desktop renewal preserves the release and every payload
reference. Keys and trust roots are shared with existing releases; never
initialize replacement trust roots for a channel.

## Signing credentials

PR tests never need production signing keys. Desktop signing uses the GitHub
Environment `signing`:

| Secret | Use |
| --- | --- |
| `CERTUM_EMAIL` | Certum SimplySign account |
| `CERTUM_OTP` | Base32 TOTP seed or otpauth URI, not a current six-digit code |
| `MACOS_CERT_P12_BASE64` | P12 with one Developer ID Application identity and private key |
| `MACOS_CERT_PASSWORD` | P12 password |
| `APPLE_ID` | Apple notarization account |
| `APPLE_APP_PASSWORD` | App-specific password |
| `APPLE_TEAM_ID` | Apple Developer team ID |

Android signing uses Environment `beta`: `ANDROID_KEYSTORE_BASE64`,
`ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`.
The shared Android builder signs and verifies every APK. CI passes the release
keystore and password environment variables to it; incomplete credentials fail.
Build-only runs without credentials use the standard debug key, while website
and GitHub release publication require all four release secrets before building.
Before website publication, both workflows re-sign downloaded APKs using these
GitHub keystore secrets. This publication step leaves the Android build script
unchanged. It checks the resulting signer against the certificate exported from
the keystore, then the website publisher calculates final payload hashes. APKs
already signed by this key are verified and retained byte-for-byte on retries.
Reuse the same Android key for updates and keep an encrypted backup. See
[Android](ANDROID.md) for local signing.

The updater uses `CLI_UPDATE_SIGNING_KEY` in `beta`, containing the complete
online PEM key. The deployment API uses repository secret `CI_TOKEN`. Website
publication uses `WEBSITE_RELEASE_TOKEN` and optional variable `WEBSITE_ORIGIN`.
Do not put private keys, session files or keystores in artifacts or source control.

GitHub release publication uses `RELEASE_TOKEN` from Environment `build`. Grant
the token Contents and Workflows write access (classic PAT: `repo` and `workflow`)
so it can create the release tag even if workflow files change on the default
branch during the build.

## Windows

`packaging/sign_windows.ps1` signs EXE/DLL/PYD files and verifies Authenticode.
Native dependencies are signed before packaging; the final EXE/setup is signed
last. Valid vendor signatures are preserved. Drivers must retain their valid
vendor signature. A publisher certificate cannot replace driver signing.

The CLI signs copies of native payloads before creating the onefile executable.
UPX is disabled for signed Windows/macOS payloads. Windows x64 installers include
a signed maintenance component, not just a signed setup EXE. CI installs it in a
temporary folder, checks the installed maintenance binary, then uninstalls it.
Windows ARM64 currently uses the portable GUI build.

The application requires `eaf-base-api>=4.2.6` for FFmpeg remux/tagging launches
that do not inherit Windows console input handles. Publish the matching library
release before building the app; a fix in a sibling checkout does not reach CI's
PyPI dependency installation. The Windows FFmpeg fixture checks include a real
windowless child process with an invalid inherited input handle, matching the
Explorer/Start Menu failure mode.

Certum sessions live only in the runner's temporary folder and are cleaned up
on failure too. Signing or timestamp failures stop the release job.

Windows can display the whole signing-certificate subject as the publisher,
including country, state, locality, organization and common name. Repeating a
personal name in organization (`O`) and common name (`CN`) is valid. The app's
version information, IFW Publisher and `ssign --name` do not override this identity.
Inspect a published executable in PowerShell with
`(Get-AuthenticodeSignature -LiteralPath '.\Porn Fetch.exe').SignerCertificate.Subject`.
Changing those signed identity fields requires a certificate reissue through
Certum, subject to its validation requirements; changing app metadata cannot
remove location fields from an existing certificate.

## macOS

`packaging/sign_macos.py` creates a temporary keychain, imports the Developer ID
identity, checks notarization credentials, and removes the keychain afterwards.
Local builds are only ad-hoc signed; official releases must not fall back to that.

Runtime data is moved to `Contents/Resources/runtime` before signing, with relative
symlinks preserving the paths expected by bundled packages. Data must not occupy
macOS code locations; see [Apple's bundle layout guidance](https://developer.apple.com/library/archive/technotes/tn2206/).
The macOS deployment template excludes `src/frontend/graphics/ios`: its source
asset catalog is only used by iOS staging and breaks macOS signing if copied into
`Contents/MacOS` as an uncompiled nested bundle.

`packaging/repair_macos_bundle.py` runs for every architecture before signing.
Both macOS desktop build jobs install Homebrew LZ4 before syncing Python packages
and check for `lib/liblz4.1.dylib` under `brew --prefix lz4`. Do not assume the
runner image includes it: some Python wheels reference it without bundling it.
The repair stage relinks Homebrew OpenSSL references to the bundled `libssl.dylib` and
`libcrypto.dylib`, preserving Python's separate versioned copies. Other missing
native libraries, including liblz4 used by the compression extensions, are copied
from their recorded build paths into `Contents/Frameworks` and relinked there.
Homebrew source symlinks are resolved before inspecting/copying the binary; the
bundled file retains its ABI name, such as `liblz4.1.dylib`, on both architectures.
Their transitive dependencies are repaired too. The repaired and Universal bundles
reject remaining absolute non-system library dependencies, even if the build
runner can load them. A library's own install-name identity is excluded from that
check. The LZ4 library notice is retained in `LICENSES/LZ4.txt` and legal bundles.

The Universal merger recreates its architecture scratch files before each native
binary. Signed inputs can be read-only, and preserving those permissions with
`copy2` must not prevent the next library from being staged. Input bundles remain
unchanged; the merged app is signed again before publication.

1. Repair native dependencies, sign inner Mach-O files and bundles, then sign
   the app. Use hardened runtime and only the required entitlements.
2. Notarize and staple the app, then make, sign, notarize and staple its DMG.
3. Re-sign the Universal app after merging architecture slices.
4. IFW removes optional helpers from its app payload. Sign/notarize that exact
   staged app again. Ship a signed maintenance app and updater component.
5. Verify the installed app and maintenance tool before publishing.

Notarization must return `Accepted`. Bare CLI executables and ZIP files cannot
be stapled; macOS retrieves their tickets online. Rejections and missing credentials
fail the job. Each upload records its submission ID before waiting up to 60 minutes.
If the wait times out, CI checks that same submission and retains its status and
the tool's stdout/stderr in the build diagnostics. `In Progress` means Apple is
still processing it; use the recorded ID with `notarytool info` or `wait` and your
notarization credentials to check it later. See
[Apple's notarization guide](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)
and [Qt's maintenance component procedure](https://doc.qt.io/qtinstallerframework/ifw-updates.html#populating-the-maintenance-tool-component).

## Installers and update feeds

Desktop installers use Qt Installer Framework. The core app is required; FFmpeg
and PocketBase are optional. Optional tools live outside the macOS app bundle so
adding or removing one does not invalidate the app signature.

For a local installer/repository, prepare the IFW tools with
`uv run --no-sync python packaging/install_ifw.py --help`, then run:

```sh
uv run --no-sync python packaging/generate_repository.py \
  --dist-dir /path/to/complete/app-folder --platform linux --arch x64 \
  --pocketbase-binary /path/to/pocketbase --ffmpeg-binary /path/to/ffmpeg \
  --output-repo /path/to/repository \
  --output-installer /path/to/PornFetch_Setup
```

Do not pass a lone GUI executable as `--dist-dir`. On macOS supply the app bundle.
Keep these local outputs separate from production repositories. The local command
has no release publisher signature unless you configure and run signing yourself.

Desktop updates verify signed metadata and stage verified repository bytes before
launching Qt Maintenance Tool. CLI updates use TUF; Android uses a separate TUF
feed and asks the OS installer for permission and confirmation. Updates are free
and do not need a Premium license. Portable GUI/source copies update manually.

Update payloads use HTTP/1.1: the production HTTP/2 route was observed resetting
CLI transfers at exactly 1 MiB. TUF downloads resume interrupted streams with a
validated HTTP Range response, with at most three attempts; final signed lengths
and hashes are still mandatory. Desktop staging retries interrupted transfers
before launching IFW and shows download progress. Successful launch uses the
normal cooperative shutdown to save the queue and release services.

The signed maintenance component stays forced, virtual and a dependency of the
core app, but is not Essential. IFW prioritizes Essential updates and requires a
restart before installing other updates, which caused Windows users to run each
release update twice. The signed replacement tool can be installed alongside
the app using IFW's deferred tool replacement.

`src/cli/update_root.json` is the shared public trust anchor. Keep its root private
key offline, with verified encrypted backups. The online key signs release/update
metadata. Never upload the root private key to GitHub or a deployment server.
After clients have shipped, rotate trust roots with signatures from both the old
and new roots. A new unrelated version-1 root cannot update those clients.
`packaging/init_cli_updates.py` is for deliberate initialization, not an automatic
repair for missing private keys.

Publish signed repositories before announcing a release. The pipeline runs
`packaging/verify_deployment.py` after upload to verify public metadata and actual
payload downloads. Do not ignore a stale, expired or invalid feed. The scheduled
refresh workflow renews metadata between releases; monitor failures before the
seven-day timestamp expiry. CLI publishing and refresh share a concurrency group.
Publication groups use
`queue: max` to retain pending runs. The pinned actionlint predates this field;
CI suppresses only its unknown-`concurrency.queue` schema error.
CLI publishers can renew expired, authenticated metadata after checking its
signatures and snapshot links; client expiry checks remain unchanged. Retrying
an existing CLI version requires identical bundle bytes and release identity.
GitHub publication resumes draft uploads, checks the tag commit/channel and
compares existing asset bytes before publishing the completed draft.

Use **Publish website release** to retry publication from an eligible existing
build without compiling again. Android-only and iOS-only publication retain desktop variants from earlier releases. iOS publishes the native ARM64 IPA for iOS 15+, its checksum and dependency notices. Users re-sign and provision it with their sideloading tool. Public APKs must be signed; `_unsigned.apk` files are diagnostics.

## Notices, logs and size

Run `packaging/collect_legal.py` on each build environment and distribute its
output. Android uses `packaging/collect_android_legal.py` to read the target's
installed metadata and native recipe notices, including embedded PocketBase
notices, instead of inventorying host packages. Include exact dependency notices,
Qt license information, FFmpeg source
and build files, and the app license. Review contribution/provider permissions
before distribution; see [licensing](LICENSING.md).

Calculate checksums and update metadata **after** signing and stapling. Any later
change invalidates those hashes. Publish checksum and legal files beside the app.
Do not publish compiler logs, private credentials or diagnostic-only artifacts.

`packaging/report_sizes.py --help` explains payload reports. Nuitka's compilation
report and PyInstaller's payload inventory help find oversized dependencies.
`generate_repository.py --benchmark-compression` compares IFW archive choices;
changing compression does not remove the need to test the resulting installer.

Windows ARM64 GUI preparation applies `scripts/patch_nuitka.py` to the active
environment's reviewed Nuitka 4.3.4 PE scanner. It reads normal and delayed import
tables with `fast_load=True` and caches their names until a file's size or
modification time changes. DLL search contexts are still resolved separately.
The patch is idempotent and checks the original and patched syntax trees; an
upstream scanner change stops preparation for review instead of silently editing
new code. The shared desktop builder applies it through `prepare_deploy.py` too.

GUI CI retains Nuitka's dependency and compiler caches per OS, architecture,
runner image, Python/dependency versions and deployment configuration. Application
version changes can reuse unchanged compiler inputs. Both ARM64 Windows jobs
retain vcpkg binary packages; vcpkg validates the port/toolchain ABI before reuse.
Windows FFmpeg caching includes the unsigned executable and complete legal/source
folder, keyed by the runner image, installed MSYS2 packages and build recipe.
Restored payloads pass source/binary hashes, LGPL configuration/license checks and
the existing remux tests before fresh signing. Cached snapshots stay outside the
signed staging folder. First runs populate these caches; later hits avoid builds.
