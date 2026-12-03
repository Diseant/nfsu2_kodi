#!/usr/bin/env bash
# Pack installable Kodi addon zip from source tree.
# Usage: ./scripts/pack_zip.sh [version]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ADDON="$ROOT/plugin.program.nfsu2"
VER="${1:-}"
if [[ -z "$VER" ]]; then
  VER="$(sed -n 's/.*version="\([0-9.]*\)".*/\1/p' "$ADDON/addon.xml" | head -1)"
fi
OUT="$ROOT/plugin.program.nfsu2-${VER}.zip"
cd "$ROOT"
rm -f "$OUT"
zip -r -q "$OUT" plugin.program.nfsu2 \
  -x '*/__pycache__/*' '*.pyc' '*/.git/*' \
  -x 'plugin.program.nfsu2/resources/bin/chrome-deps/*' \
  -x 'plugin.program.nfsu2/resources/bin/gbm-compat/*' \
  -x 'plugin.program.nfsu2/resources/bin/vulkan-radeon/*'
ls -lh "$OUT"
echo "Packed $OUT"
