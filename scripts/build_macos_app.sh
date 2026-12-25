#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="YTM Local"
BUNDLE_ID="com.ytmlocal.player"
VERSION="0.2.0"
BUILD_DIR="$ROOT_DIR/build"
DIST_DIR="$ROOT_DIR/dist"
APP_DIR="$DIST_DIR/${APP_NAME}.app"
CONTENTS_DIR="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RES_DIR="$CONTENTS_DIR/Resources"
BACKEND_DIR="$RES_DIR/backend"
VENV_DIR="$RES_DIR/venv"

ICON_ARG=""
INSTALL_TO_APPS=0
SYNC_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --icon)
      ICON_ARG="${2:-}"
      shift 2
      ;;
    --install)
      INSTALL_TO_APPS=1
      shift
      ;;
    --sync)
      SYNC_ONLY=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      echo "Usage: $0 [--icon <path>] [--sync] [--install]" >&2
      exit 1
      ;;
  esac
done

ARCH="$(uname -m)"
SWIFTC_BIN="$(command -v swiftc || echo /usr/bin/swiftc)"
if [ ! -x "$SWIFTC_BIN" ]; then
  echo "Error: swiftc not found. Install Apple Command Line Tools (`xcode-select --install`)." >&2
  exit 1
fi

# 1. Build AppIcon.icns when requested or missing
ICNS_PATH="$ROOT_DIR/assets/AppIcon.icns"
if [ -n "$ICON_ARG" ] || [ ! -f "$ICNS_PATH" ]; then
  SRC_ICON="${ICON_ARG:-$ROOT_DIR/assets/icon_source.png}"
  if [ ! -f "$SRC_ICON" ]; then
    echo "Error: icon source not found at $SRC_ICON" >&2
    exit 1
  fi
  PNG_TMP="$BUILD_DIR/icon_converted.png"
  mkdir -p "$BUILD_DIR"
  case "$(printf '%s' "$SRC_ICON" | tr '[:upper:]' '[:lower:]')" in
    *.png)
      cp "$SRC_ICON" "$PNG_TMP"
      ;;
    *)
      sips -s format png "$SRC_ICON" --out "$PNG_TMP" >/dev/null
      ;;
  esac
  ICON_PY="$(command -v python3 || echo /Library/Frameworks/Python.framework/Versions/3.14/bin/python3)"
  if ! "$ICON_PY" -c "import PIL" >/dev/null 2>&1; then
    ICON_PY="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
  fi
  "$ICON_PY" "$ROOT_DIR/scripts/make_icns.py" \
    --src "$PNG_TMP" \
    --out-png "$ROOT_DIR/assets/icon_1024.png" \
    --out-icns "$ICNS_PATH"
fi

# Fast hot-patch sync mode: update app/static & llama_metal inside existing bundle & re-sign in <1s
if [ "$SYNC_ONLY" -eq 1 ] && [ -d "$APP_DIR/Contents/Resources/python" ] && [ -x "$MACOS_DIR/YTMLocal" ]; then
  echo "Hot-syncing backend & static assets into existing ${APP_NAME}.app..."
  rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' \
    "$ROOT_DIR/app" "$ROOT_DIR/static" "$ROOT_DIR/requirements.txt" \
    "$BACKEND_DIR/"
  if [ -d "$HOME/.ytm_player/bin/llama_metal" ]; then
    rsync -a --delete "$HOME/.ytm_player/bin/llama_metal/" "$RES_DIR/llama_metal/"
    find "$RES_DIR/llama_metal" -type f \( -name '*.dylib' -o -name 'llama-server' \) -exec codesign --force --sign - {} \;
  fi
  codesign --force --deep --sign - "$APP_DIR"
  echo "Synced: $APP_DIR"
  if [ "$INSTALL_TO_APPS" -eq 1 ]; then
    TARGET_APP="/Applications/${APP_NAME}.app"
    rm -rf "$TARGET_APP"
    ditto "$APP_DIR" "$TARGET_APP"
    codesign --force --deep --sign - "$TARGET_APP"
    echo "Installed: $TARGET_APP"
  fi
  exit 0
fi

# 2. Compile native Swift WKWebView wrapper
mkdir -p "$BUILD_DIR" "$DIST_DIR"
BIN_PATH="$BUILD_DIR/YTMLocal"
echo "Compiling native macOS WKWebView launcher ($ARCH)..."
"$SWIFTC_BIN" -O -target "${ARCH}-apple-macosx13.0" \
  -framework Cocoa -framework WebKit \
  "$ROOT_DIR/macos/YTMLocalApp.swift" \
  -o "$BIN_PATH"

# 3. Assemble .app bundle
echo "Assembling ${APP_NAME}.app bundle..."
rm -rf "$APP_DIR"
mkdir -p "$MACOS_DIR" "$BACKEND_DIR"

cp "$BIN_PATH" "$MACOS_DIR/YTMLocal"
chmod +x "$MACOS_DIR/YTMLocal"
cp "$ICNS_PATH" "$RES_DIR/AppIcon.icns"

cat > "$CONTENTS_DIR/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleExecutable</key>
  <string>YTMLocal</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>${BUNDLE_ID}</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSApplicationCategoryType</key>
  <string>public.app-category.music</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
  <key>NSAppleEventsUsageDescription</key>
  <string>YTM Local uses Apple Events when requesting optional macOS wired GPU memory allocation.</string>
</dict>
</plist>
EOF

# 4. Copy backend & static frontend
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' \
  "$ROOT_DIR/app" "$ROOT_DIR/static" "$ROOT_DIR/requirements.txt" \
  "$BACKEND_DIR/"

# 4b. Copy self-contained Metal llama-server runtime if available
if [ -d "$HOME/.ytm_player/bin/llama_metal" ]; then
  rsync -a --delete "$HOME/.ytm_player/bin/llama_metal/" "$RES_DIR/llama_metal/"
fi

# 5. Bundle standalone relocatable Python + backend dependencies (no external symlinks)
echo "Bundling standalone Python runtime and backend dependencies..."
PYTHON_BUNDLE_DIR="$RES_DIR/python"
STANDALONE_PY_SRC=""
if [ -L "$ROOT_DIR/.venv/bin/python" ]; then
  PY_EXE_SRC="$(readlink "$ROOT_DIR/.venv/bin/python" || true)"
  if [ -n "$PY_EXE_SRC" ] && [ -x "$PY_EXE_SRC" ]; then
    STANDALONE_PY_SRC="$(cd "$(dirname "$PY_EXE_SRC")/.." && pwd)"
  fi
fi
if [ -z "$STANDALONE_PY_SRC" ] && [ -d "$HOME/.local/share/uv/python" ]; then
  STANDALONE_PY_SRC="$(find "$HOME/.local/share/uv/python" -maxdepth 1 -type d -name 'cpython-3.12*' ! -type l | head -n1)"
fi

if [ -n "$STANDALONE_PY_SRC" ] && [ -d "$STANDALONE_PY_SRC" ] && command -v uv >/dev/null 2>&1; then
  rsync -a \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude 'share' \
    --exclude 'lib/tcl*' \
    --exclude 'lib/tk*' \
    --exclude 'lib/itcl*' \
    --exclude 'lib/thread*' \
    --exclude 'lib/python3.12/test' \
    --exclude 'lib/python3.12/tkinter' \
    --exclude 'lib/python3.12/idlelib' \
    --exclude 'lib/python3.12/turtledemo' \
    --exclude 'lib/python3.12/EXTERNALLY-MANAGED' \
    "$STANDALONE_PY_SRC/" "$PYTHON_BUNDLE_DIR/"
  PY_BIN="$PYTHON_BUNDLE_DIR/bin/python3.12"
  uv pip install --python "$PY_BIN" --break-system-packages -r "$BACKEND_DIR/requirements.txt"
else
  python3 -m venv --copies "$VENV_DIR"
  "$VENV_DIR/bin/pip" install --upgrade pip
  "$VENV_DIR/bin/pip" install -r "$BACKEND_DIR/requirements.txt"
fi

# 6. Ad-hoc sign all Mach-O binaries inside the bundle, then sign bundle strictly
find "$CONTENTS_DIR" -type f \( -name '*.dylib' -o -name '*.so' -o -name 'llama-server' \) -exec codesign --force --sign - {} \;
codesign --force --deep --sign - "$APP_DIR"

echo "Built: $APP_DIR ($(du -sh "$APP_DIR" | awk '{print $1}'))"

if [ "$INSTALL_TO_APPS" -eq 1 ]; then
  TARGET_APP="/Applications/${APP_NAME}.app"
  echo "Installing to $TARGET_APP..."
  rm -rf "$TARGET_APP"
  ditto "$APP_DIR" "$TARGET_APP"
  codesign --force --deep --sign - "$TARGET_APP"
  echo "Installed: $TARGET_APP"
fi
