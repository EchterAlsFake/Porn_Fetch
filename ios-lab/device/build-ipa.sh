#!/bin/bash
# Build and validate a re-signable IPA in the prepared workspace.
set -euo pipefail
: "${IOS_WORK_ROOT:?Prepare the iOS kit first}"
: "${PORN_FETCH_SOURCE:?Set PORN_FETCH_SOURCE to the repository root}"
cd "$PORN_FETCH_SOURCE"
device="$IOS_WORK_ROOT/lab/device"
ipa="$IOS_WORK_ROOT/output/PornFetch_ios_GUI_arm64_resign.ipa"
mkdir -p "$IOS_WORK_ROOT/output"
python scripts/build_output.py --label "Compile iOS app" --log-file "$IOS_WORK_ROOT/xcodebuild.log" -- \
    xcodebuild -project "$device/app/deployment/ios_arm64/PornFetch.xcodeproj" \
    -scheme PornFetch -configuration Release -sdk iphoneos -destination 'generic/platform=iOS' \
    -derivedDataPath "$IOS_WORK_ROOT/derived" -jobs 4 \
    CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY=- \
    EXPANDED_CODE_SIGN_IDENTITY=- EXPANDED_CODE_SIGN_IDENTITY_NAME=ad-hoc build
binary="$IOS_WORK_ROOT/derived/Build/Products/Release-iphoneos/PornFetch.app/PornFetch"
xcrun nm -gU "$binary" | grep -E '[[:space:]]_pf_vault_key$' >/dev/null || {
    echo "Missing exported iOS account vault entry point" >&2
    exit 1
}
for framework in UserNotifications LocalAuthentication Security; do
    xcrun otool -L "$binary" | grep -F "/$framework.framework/$framework " >/dev/null || {
        echo "Missing iOS framework: $framework" >&2
        exit 1
    }
done
python "$IOS_WORK_ROOT/helpers/PySide6-to-iOS/scripts/package-ipa.py" \
    --app "$IOS_WORK_ROOT/derived/Build/Products/Release-iphoneos/PornFetch.app" \
    --output "$ipa" --display-name 'Porn Fetch' --share-documents
python packaging/check_ios_app.py "$ipa" --manifest "$device/dependencies.json"
