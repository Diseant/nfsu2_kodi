# Publishing to GitHub

Target: **https://github.com/Diseant/nfsu2_kodi** · branch `main` · provider **Diseant**

## Git LFS (required for bootstrap tarballs)

Large files under `plugin.program.nfsu2/resources/bin/*.tar.gz` are tracked with **Git LFS** (especially `vulkan-radeon-x86_64.tar.gz` ≈ 59 MB).

```bash
# one-time (system or portable binary on PATH)
git lfs install
git lfs pull   # after clone / fetch
```

`.gitattributes` must track:

```text
plugin.program.nfsu2/resources/bin/*.tar.gz filter=lfs diff=lfs merge=lfs -text
```

Do **not** commit raw multi‑dozen‑MB blobs outside LFS. Prefer a normal commit + `git push`; rewrite history (`git lfs migrate` + force-push) only when cleaning past non-LFS blobs from `main`.

## Auth (`gh` / HTTPS)

```bash
export PATH="/path/to/nfsu2_kodi/.tools:$PATH"   # optional portable gh / git-lfs
gh auth login --hostname github.com --git-protocol https --web
```

Or: `printf '%s' "$GH_TOKEN" | gh auth login --hostname github.com --with-token`  
Classic PAT scopes: `repo`, `read:org` (and LFS uses the same HTTPS credentials).

## Push

```bash
git remote add origin https://github.com/Diseant/nfsu2_kodi.git 2>/dev/null || true
git push -u origin main
# LFS objects: git lfs push origin main
```

Avoid force-push to `main` unless you intentionally replaced history (e.g. LFS migrate).

## What belongs in the tree

- `plugin.program.nfsu2/` (sources + LFS-backed `bin/*.tar.gz`)
- `docs/`, English root `README.md`, `LICENSE`, `scripts/pack_zip.sh`, `.gitignore`, `.gitattributes`
- **Not:** packed release zips, `compat-stage/`, secrets, extracted dep trees, `.tools/`

## Installable Kodi zip + Diseant Repository

```bash
git lfs pull                      # required — real bootstrap tarballs
./scripts/pack_zip.sh             # version from addon.xml
./scripts/pack_zip.sh 1.7.39      # override zip name version
./scripts/pack_repo.sh            # plugin zip + repository.diseant zip + repo/
```

Ship via GitHub **Releases**:

- `plugin.program.nfsu2-<ver>.zip` — direct Install from zip
- `repository.diseant-<ver>.zip` — enables the remote **Diseant Repository**
- bootstrap `*.tar.gz` assets (same names as under `resources/bin/`) — runtime download fallback when a source install has LFS pointers

Commit the generated `repo/` tree (plugin zip via Git LFS) so `repository.diseant` can resolve `addons.xml` + datadir from `main`.
