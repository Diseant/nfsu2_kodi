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

# Ensure Git LFS objects are real binaries before packing (not pointer stubs)
python3 - <<'PY' "$ADDON/resources/bin"
import os, sys
bdir = sys.argv[1]
bad = []
for name in sorted(os.listdir(bdir)):
    if not name.endswith(".tar.gz"):
        continue
    path = os.path.join(bdir, name)
    with open(path, "rb") as fh:
        head = fh.read(120)
    if head.startswith(b"version https://git-lfs.github.com/spec/v1"):
        bad.append(name)
    elif head[:2] != b"\x1f\x8b":
        bad.append(f"{name} (not gzip)")
if bad:
    sys.exit(
        "Bootstrap archives are not real binaries (run: git lfs pull): "
        + ", ".join(bad)
    )
print("bootstrap tarballs OK")
PY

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
