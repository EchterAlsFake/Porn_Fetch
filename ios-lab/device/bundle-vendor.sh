#!/bin/bash
set -eu
DEVICE_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
rsync -ac --exclude='__pycache__/' "$DEVICE_DIR/vendor/" "$CODESIGNING_FOLDER_PATH/packages/"
PYFRAMEWORK=${IOS_PYTHON_XCFRAMEWORK:?Missing iOS Python framework}
REL_FRAMEWORK=$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1],sys.argv[2]))' "$PYFRAMEWORK" "$PROJECT_DIR")
source "$PYFRAMEWORK/build/utils.sh"
export EXPANDED_CODE_SIGN_IDENTITY="${EXPANDED_CODE_SIGN_IDENTITY:--}"
export EXPANDED_CODE_SIGN_IDENTITY_NAME="${EXPANDED_CODE_SIGN_IDENTITY_NAME:-ad-hoc}"
process_dylibs "$REL_FRAMEWORK" packages
