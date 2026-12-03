#!/usr/bin/env bash
# Pack installable Kodi addon zip from source tree.
# Usage: ./scripts/pack_zip.sh [version]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ADDON="$ROOT/plugin.program.nfsu2"
VER="${1:-}"
if [[ -z "$VER" ]]; then
  # Multiline <addon ... version="x.y.z"> — ignore XML declaration version="1.0"
  VER="$(python3 - <<'PY' "$ADDON/addon.xml"
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'<addon\b[^>]*\bversion="([0-9]+(?:\.[0-9]+)+)"', text, re.S)
if not m:
    sys.exit("addon version not found")
print(m.group(1))
PY
)"
fi
if [[ -z "$VER" ]]; then
  echo "Could not read addon version from addon.xml" >&2
  exit 1
fi
OUT="$ROOT/plugin.program.nfsu2-${VER}.zip"
cd "$ROOT"
rm -f "$OUT" "$ROOT/plugin.program.nfsu2-1.0.zip"
zip -r -q "$OUT" plugin.program.nfsu2 \
  -x '*/__pycache__/*' '*.pyc' '*/.git/*' \
  -x 'plugin.program.nfsu2/resources/bin/chrome-deps/*' \
  -x 'plugin.program.nfsu2/resources/bin/gbm-compat/*' \
  -x 'plugin.program.nfsu2/resources/bin/vulkan-radeon/*'
ls -lh "$OUT"
echo "Packed $OUT"
