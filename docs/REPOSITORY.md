# Diseant Repository

Remote Kodi repository for Diseant add-ons.

| | |
|---|---|
| Source | https://github.com/Diseant/nfsu2_kodi |
| Repository add-on | `repository.diseant` (≥ 1.0.1) |
| Index | [`repo/addons.xml`](../repo/addons.xml) |
| Datadir | `media.githubusercontent.com` (Git LFS binaries) |

## Install

1. Download [`repository.diseant-1.0.1.zip`](https://github.com/Diseant/nfsu2_kodi/releases/download/v1.7.40/repository.diseant-1.0.1.zip).
2. In Kodi: **Add-ons → Install from zip file**.
3. **Install from repository → Diseant Repository → Program add-ons → Underground 2 Revived**.

Remove `repository.diseant` 1.0.0 before installing 1.0.1. Version 1.0.0 used `raw.githubusercontent.com` as the datadir; that endpoint returns Git LFS pointer files instead of zip archives, so Kodi cannot install the add-on.

## Build

```bash
git lfs install && git lfs pull
./scripts/pack_repo.sh
./scripts/pack_repo.sh 1.7.40   # optional version override
```

| Output | Role |
|--------|------|
| `repository.diseant-<ver>.zip` | Install-from-zip package for the remote repository |
| `plugin.program.nfsu2-<ver>.zip` | Direct add-on package (includes bootstrap tarballs) |
| `repo/` | Remote tree: `addons.xml`, checksum, and add-on zips |

Add-on zips under `repo/plugin.program.nfsu2/` are stored with Git LFS.
