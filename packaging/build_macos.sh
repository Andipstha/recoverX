#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON="${PYTHON:-$ROOT_DIR/.venv/bin/python}"
PYINSTALLER="${PYINSTALLER:-$ROOT_DIR/.venv/bin/pyinstaller}"
VERSION="1.0.0"
APP="$ROOT_DIR/dist/RecoverX.app"
DMG="$ROOT_DIR/dist/RecoverX-${VERSION}-macOS.dmg"
ENTITLEMENTS="$ROOT_DIR/packaging/entitlements.plist"
SIGN_IDENTITY="${SIGN_IDENTITY:--}"
NOTARY_PROFILE="${NOTARY_PROFILE:-}"

if [ ! -x "$PYINSTALLER" ]; then
  echo "PyInstaller not found at $PYINSTALLER. Install with: .venv/bin/pip install -r requirements-dev.txt"
  exit 1
fi

echo "==> Generating icons..."
"$PYTHON" packaging/make_icons.py

echo "==> Building standalone RecoverX.app..."
"$PYINSTALLER" --noconfirm --clean packaging/RecoverX.spec

# Ensure bundled PhotoRec / TestDisk remain executable
chmod +x "$APP"/Contents/Frameworks/bin/* 2>/dev/null || true
chmod +x "$APP"/Contents/Resources/bin/* 2>/dev/null || true

echo "==> Signing RecoverX.app (identity: $SIGN_IDENTITY)..."
if [ "$SIGN_IDENTITY" = "-" ]; then
  # Ad-hoc signature for local execution
  while IFS= read -r -d '' bin; do
    codesign --force --sign - "$bin"
  done < <(find "$APP/Contents" -type f \( -name "*.so" -o -name "*.dylib" -o -path "*/bin/*" \) -print0)
  codesign --force --deep --sign - "$APP"
else
  # Full Developer ID signing (inside-out) with Hardened Runtime
  while IFS= read -r -d '' bin; do
    codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$SIGN_IDENTITY" "$bin"
  done < <(find "$APP/Contents" -type f \( -name "*.so" -o -name "*.dylib" -o -path "*/bin/*" \) -print0)
  while IFS= read -r -d '' fw; do
    codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$SIGN_IDENTITY" "$fw"
  done < <(find "$APP/Contents/Frameworks" -maxdepth 2 -name "*.framework" -print0 2>/dev/null || true)
  codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$SIGN_IDENTITY" "$APP"
fi

codesign --verify --deep --strict --verbose=2 "$APP"

echo "==> Creating DMG at $DMG..."
STAGING="$(mktemp -d /tmp/recoverx-dmg-XXXXXX)"
trap 'rm -rf "$STAGING"' EXIT
cp -R "$APP" "$STAGING/RecoverX.app"
ln -s /Applications "$STAGING/Applications"
rm -f "$DMG"
hdiutil create -volname "RecoverX ${VERSION}" -srcfolder "$STAGING" -ov -format UDZO "$DMG"

if [ -n "$NOTARY_PROFILE" ] && [ "$SIGN_IDENTITY" != "-" ]; then
  echo "==> Signing and notarizing DMG..."
  codesign --force --timestamp --sign "$SIGN_IDENTITY" "$DMG"
  xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
  spctl -a -t open --context context:primary-signature -v "$DMG"
fi

echo "==> Done: $APP and $DMG"
