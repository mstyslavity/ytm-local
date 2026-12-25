#!/usr/bin/env bash
set -euo pipefail

unset QT_QPA_PLATFORM || true
export ANDROID_SDK_ROOT="/Users/admin/android-sdk"
export ANDROID_HOME="/Users/admin/android-sdk"
export ANDROID_AVD_HOME="/Users/admin/.android/avd"
export PATH="$ANDROID_SDK_ROOT/emulator:$ANDROID_SDK_ROOT/platform-tools:$PATH"

AVD_NAME="Pixel_YTM"
APK_PATH="/Users/admin/ytm_player/dist/YTM_Player_NASTIUSHKA-v0.2-arm64.apk"

if ! adb devices | grep -qE '^emulator-[0-9]+[[:space:]]+device$'; then
  echo "Starting official Android Emulator ($AVD_NAME)..."
  nohup emulator -avd "$AVD_NAME" -no-metrics -netdelay none -netspeed full >/tmp/pixel_ytm_emulator.log 2>&1 &
  echo "Waiting for Android to boot (first boot takes ~20-40s)..."
  adb wait-for-device
  until [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; do
    sleep 2
  done
  sleep 2
fi

if [ -f "$APK_PATH" ]; then
  echo "Installing $APK_PATH..."
  adb install -r "$APK_PATH"
  echo "Launching YTM Player NASTIUSHKA..."
  adb shell am start -n com.local.ytmplayer/.MainActivity
else
  echo "APK not found at $APK_PATH"
fi

echo "Done! Emulator is running."
