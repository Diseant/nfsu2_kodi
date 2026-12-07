#!/usr/bin/env bash
# Build Diseant remote Kodi repository tree + installable repository ZIP.
# Usage: ./scripts/pack_repo.sh [plugin-version]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN="$ROOT/plugin.program.nfsu2"
REPO_ADDON="$ROOT/repository.diseant"
OUT_REPO="$ROOT/repo"
DIST="$ROOT/dist"

PLUGIN_VER="${1:-}"
if [[ -z "$PLUGIN_VER" ]]; then
  PLUGIN_VER="$(python3 - <<'PY' "$PLUGIN/addon.xml"
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'<addon\b[^>]*\bversion="([0-9]+(?:\.[0-9]+)+)"', text, re.S)
if not m:
    sys.exit("plugin version not found")
print(m.group(1))
PY
)"
fi
REPO_VER="$(python3 - <<'PY' "$REPO_ADDON/addon.xml"
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'<addon\b[^>]*\bversion="([0-9]+(?:\.[0-9]+)+)"', text, re.S)
if not m:
    sys.exit("repository version not found")
print(m.group(1))
PY
)"

echo "Packing plugin $PLUGIN_VER + repository $REPO_VER"

# 1) Full installable plugin zip (embeds real bootstrap tarballs)
"$ROOT/scripts/pack_zip.sh" "$PLUGIN_VER"
PLUGIN_ZIP="$ROOT/plugin.program.nfsu2-${PLUGIN_VER}.zip"

# Refuse LFS pointer stubs inside the zip
python3 - <<'PY' "$PLUGIN_ZIP"
import sys, zipfile
zpath = sys.argv[1]
bad = []
with zipfile.ZipFile(zpath) as zf:
    for name in zf.namelist():
        if not name.endswith(".tar.gz"):
            continue
        data = zf.read(name)[:120]
        if data.startswith(b"version https://git-lfs.github.com/spec/v1"):
            bad.append(name)
if bad:
    sys.exit("Refusing to publish zip with Git LFS pointers: " + ", ".join(bad))
print("plugin zip OK (no LFS pointers)")
PY

# 2) repository.diseant zip (Install from zip → enables remote repo)
mkdir -p "$DIST"
REPO_ZIP="$DIST/repository.diseant-${REPO_VER}.zip"
rm -f "$REPO_ZIP"
(
  cd "$ROOT"
  zip -r -q "$REPO_ZIP" repository.diseant \
    -x '*/__pycache__/*' '*.pyc' '*/.git/*'
)
# Also drop a copy at repo root for convenience
cp -f "$REPO_ZIP" "$ROOT/repository.diseant-${REPO_VER}.zip"

# 3) Remote repository tree consumed by Kodi (addons.xml + zips)
rm -rf "$OUT_REPO"
mkdir -p "$OUT_REPO/plugin.program.nfsu2" "$OUT_REPO/repository.diseant"
cp -f "$PLUGIN_ZIP" "$OUT_REPO/plugin.program.nfsu2/plugin.program.nfsu2-${PLUGIN_VER}.zip"
cp -f "$REPO_ZIP" "$OUT_REPO/repository.diseant/repository.diseant-${REPO_VER}.zip"

python3 - <<'PY' "$PLUGIN/addon.xml" "$REPO_ADDON/addon.xml" "$OUT_REPO" "$PLUGIN_VER" "$REPO_VER"
import hashlib, re, sys, pathlib
plugin_xml = open(sys.argv[1], encoding="utf-8").read()
repo_xml = open(sys.argv[2], encoding="utf-8").read()
out = pathlib.Path(sys.argv[3])
plugin_ver, repo_ver = sys.argv[4], sys.argv[5]

def strip_xml_decl(text: str) -> str:
    return re.sub(r"<\?xml[^!]*\?>\s*", "", text, count=1, flags=re.I).strip()

# Kodi repository index = concatenation of each addon's addon.xml
body = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    "<addons>\n"
    f"{strip_xml_decl(plugin_xml)}\n"
    f"{strip_xml_decl(repo_xml)}\n"
    "</addons>\n"
)
addons_path = out / "addons.xml"
addons_path.write_text(body, encoding="utf-8")
digest = hashlib.md5(body.encode("utf-8")).hexdigest()
(out / "addons.xml.md5").write_text(digest + "\n", encoding="utf-8")
print(f"Wrote {addons_path} md5={digest}")
print(f"plugin={plugin_ver} repository={repo_ver}")
PY

ls -lh "$PLUGIN_ZIP" "$REPO_ZIP" "$OUT_REPO/addons.xml" \
  "$OUT_REPO/plugin.program.nfsu2/" "$OUT_REPO/repository.diseant/"
echo "Diseant Repository pack ready."
echo "  Install-from-zip: $ROOT/repository.diseant-${REPO_VER}.zip"
echo "  Plugin zip:       $PLUGIN_ZIP"
echo "  Remote tree:      $OUT_REPO/"
