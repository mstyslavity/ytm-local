#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY_DST="$ROOT/android/app/src/main/python"

if [ -d "/opt/homebrew/opt/openjdk@25/libexec/openjdk.jdk/Contents/Home" ]; then
  export JAVA_HOME="/opt/homebrew/opt/openjdk@25/libexec/openjdk.jdk/Contents/Home"
fi
export PATH="$JAVA_HOME/bin:/opt/homebrew/bin:$PATH"
export ANDROID_HOME="/Users/admin/android-sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export GRADLE_USER_HOME="$ANDROID_HOME/.gradle"

# Sync latest Python backend & frontend static assets
rm -rf "$PY_DST/app" "$PY_DST/static"
mkdir -p "$PY_DST/app" "$PY_DST/static"
rsync -a --exclude='__pycache__' --exclude='*.pyc' --exclude='hf_transcribe_runner.py' --exclude='transcribe_service.py' "$ROOT/app/" "$PY_DST/app/"
rsync -a --exclude='.DS_Store' "$ROOT/static/" "$PY_DST/static/"

cd "$ROOT/android"
"$ANDROID_HOME/gradle-9.2.1/bin/gradle" assembleDebug --no-daemon

mkdir -p "$ROOT/dist"
cp -f "$ROOT/android/app/build/outputs/apk/debug/app-debug.apk" "$ROOT/dist/YTM_Player_NASTIUSHKA-v0.2-arm64.apk"
echo "Built: $ROOT/dist/YTM_Player_NASTIUSHKA-v0.2-arm64.apk"
