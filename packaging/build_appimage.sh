#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPDIR="$ROOT_DIR/build/AppDir"
OUT_APPIMAGE="$ROOT_DIR/build/Gestionnaire-des-taches-x86_64.AppImage"
APP_ID="io.github.limule.GestionnaireTaches"

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" \
         "$APPDIR/usr/lib/python" \
         "$APPDIR/usr/share/applications" \
         "$APPDIR/usr/share/metainfo" \
         "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
         "$APPDIR/usr/share/icons/hicolor/scalable/apps"

# Copy application package
cp -r "$ROOT_DIR/task_manager" "$APPDIR/usr/lib/python/"
cp "$ROOT_DIR/gestionnaire-taches" "$APPDIR/usr/bin/gestionnaire-taches"
chmod +x "$APPDIR/usr/bin/gestionnaire-taches"

# Bundle psutil pure/binary package from current Python environment when available
PSUTIL_DIR="$(python3 -c 'import os, psutil; print(os.path.dirname(psutil.__file__))' 2>/dev/null || true)"
if [ -n "$PSUTIL_DIR" ] && [ -d "$PSUTIL_DIR" ]; then
  cp -r "$PSUTIL_DIR" "$APPDIR/usr/lib/python/"
fi

# AppRun, desktop entry & AppStream metainfo
cp "$ROOT_DIR/packaging/AppRun" "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"

cp "$ROOT_DIR/packaging/${APP_ID}.desktop" "$APPDIR/${APP_ID}.desktop"
cp "$ROOT_DIR/packaging/${APP_ID}.desktop" "$APPDIR/usr/share/applications/${APP_ID}.desktop"
cp "$ROOT_DIR/packaging/${APP_ID}.appdata.xml" "$APPDIR/usr/share/metainfo/${APP_ID}.appdata.xml"

# Render 256x256 PNG icon for .DirIcon and desktop integration
SVG_ICON="$ROOT_DIR/packaging/${APP_ID}.svg"
PNG_ICON="$APPDIR/${APP_ID}.png"
if command -v rsvg-convert >/dev/null 2>&1; then
  rsvg-convert -w 256 -h 256 "$SVG_ICON" -o "$PNG_ICON"
else
  python3 - "$SVG_ICON" "$PNG_ICON" <<'PY'
import sys, gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf
pb = GdkPixbuf.Pixbuf.new_from_file_at_size(sys.argv[1], 256, 256)
pb.savev(sys.argv[2], "png", [], [])
PY
fi

cp "$PNG_ICON" "$APPDIR/.DirIcon"
cp "$PNG_ICON" "$APPDIR/usr/share/icons/hicolor/256x256/apps/${APP_ID}.png"
cp "$SVG_ICON" "$APPDIR/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"

if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$APPDIR/${APP_ID}.desktop"
fi

echo "AppDir prêt : $APPDIR"

if [[ "${1:-}" == "--prepare-only" ]]; then
  exit 0
fi

APPIMAGETOOL=""
if command -v appimagetool >/dev/null 2>&1; then
  APPIMAGETOOL="$(command -v appimagetool)"
elif [ -x "$ROOT_DIR/tools/appimagetool-x86_64.AppImage" ]; then
  APPIMAGETOOL="$ROOT_DIR/tools/appimagetool-x86_64.AppImage"
fi

if [ -z "$APPIMAGETOOL" ]; then
  echo "Erreur : 'appimagetool' introuvable." >&2
  echo "Installez 'appimagetool' et 'squashfs-tools' puis relancez : ./packaging/build_appimage.sh" >&2
  exit 2
fi

EXTRA_ARGS=(--no-appstream)
if [ -f "$ROOT_DIR/tools/runtime-x86_64" ]; then
  EXTRA_ARGS+=(--runtime-file "$ROOT_DIR/tools/runtime-x86_64")
fi

ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN="${APPIMAGE_EXTRACT_AND_RUN:-1}" \
  "$APPIMAGETOOL" "${EXTRA_ARGS[@]}" "$APPDIR" "$OUT_APPIMAGE"
chmod +x "$OUT_APPIMAGE"
echo "AppImage générée : $OUT_APPIMAGE"
