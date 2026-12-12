#!/bin/bash
# Prepare an isolated copy of the release recipes and deployment tools.
set -euo pipefail
: "${IOS_WORK_ROOT:?Prepare the iOS kit first}"
: "${IOS_DEPLOY_VENV:?Missing deployment venv location}"
: "${IOS_QT_VERSION:?Missing Qt version}"
: "${PORN_FETCH_SOURCE:?Set PORN_FETCH_SOURCE to the repository root}"
cd "$PORN_FETCH_SOURCE"
python -m venv "$IOS_DEPLOY_VENV"
python="$IOS_DEPLOY_VENV/bin/python"
"$python" -m pip install "PySide6-Essentials==$IOS_QT_VERSION"
requirements=$("$python" -c 'from pathlib import Path; import PySide6; print(Path(PySide6.__file__).parent / "scripts/requirements-ios.txt")')
"$python" -m pip install -r "$requirements"
"$python" -c 'import platform; assert platform.machine() == "arm64"'
"$python" "$IOS_WORK_ROOT/helpers/PySide6-to-iOS/scripts/patch-ios-deploy.py" --python "$python"
"$python" scripts/patch_ios_deploy.py
mkdir -p "$IOS_WORK_ROOT/lab/device/wheels"
# Import only checked-in recipes and native bridge sources, never an old vendor tree.
rsync -a --exclude='__pycache__/' --exclude='vendor/' --exclude='native-cache/' \
    --exclude='deployment/' --exclude='wheels/' --exclude='*-build/' --exclude='*-derived/' \
    --exclude='native/' --exclude='artifacts/' --exclude='qt-*/' --exclude='ffmpeg/ffmpeg-*/' \
    ios-lab/device/ "$IOS_WORK_ROOT/lab/device/"
mkdir -p "$IOS_WORK_ROOT/lab/device/native/packages"
cp ios-lab/device/native/packages/ios_*.py "$IOS_WORK_ROOT/lab/device/native/packages/"
cp ios-lab/env.sh "$IOS_WORK_ROOT/lab/"
rsync -a --exclude='__pycache__/' ios-lab/toolchain/ "$IOS_WORK_ROOT/lab/toolchain/"
cp "$IOS_WORK_ROOT/wheels/"*.whl "$IOS_WORK_ROOT/lab/device/wheels/"
