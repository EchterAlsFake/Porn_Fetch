# Physical device recipes

Target verified on 2026-10-28: iPhone 7, arm64, iOS 15.8.8, palera1n rootless.

See the [build guide](../../docs/iOS.md) for prerequisites, source build
order, project generation, signing, deployment, and incremental rebuilds.
The [implementation notes](../../docs/iOS.md) explain the Qt patch,
GPU entitlement, framework packaging, FFmpeg integration, and validation scope.

For a current re-signable IPA, run the kit preparation, `setup-host.sh`,
`prepare-application.py` and `build-ipa.sh` as described in the build guide.
`build-application.sh` and `deploy-app.sh` belong to the historical jailbroken
lab environment. `BUILD-REVISIONS.json` records the original inputs and the
reviewed FFmpeg source. `../results/` contains historical test reports.
