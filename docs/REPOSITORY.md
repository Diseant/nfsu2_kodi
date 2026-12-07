# Diseant Repository (zdalne / remote)

Oficjalne **zdalne repozytorium Kodi** providera **Diseant**.

| | |
|---|---|
| **Źródło** | https://github.com/Diseant/nfsu2_kodi |
| **Addon repo** | `repository.diseant` ≥ **1.0.1** |
| **Indeks** | [`repo/addons.xml`](../repo/addons.xml) |
| **Datadir** | `media.githubusercontent.com` (prawdziwe ZIP-y LFS, **nie** wskaźniki) |

## Instalacja (Install from zip)

1. Pobierz paczkę: **`repository.diseant-1.0.1.zip`**
   - z [Releases](https://github.com/Diseant/nfsu2_kodi/releases/tag/v1.7.40) albo po `./scripts/pack_repo.sh`
2. W Kodi: **Add-ons → ⋮ → Install from zip file** → wskaż zip.
3. Potem: **Install from repository → Diseant Repository → Program add-ons** → **Underground 2 Revived**.

Ważne: starsze `repository.diseant-1.0.0` wskazywało na `raw.githubusercontent.com` / `github.com/raw`, które dla plików LFS oddają **wskaźnik 133 B** zamiast ZIP-a — Kodi wtedy „nie widzi” dodatku albo instaluje pustkę. Od **1.0.1** datadir idzie przez `media.githubusercontent.com`.

Aktualizacje wtyczki idą przez to samo repozytorium (gdy pojawi się nowszy wpis w `repo/addons.xml`).

## Budowa lokalna

```bash
git lfs install && git lfs pull
./scripts/pack_repo.sh          # wersja z addon.xml
./scripts/pack_repo.sh 1.7.39   # wymuszenie wersji pluginu
```

Wynik:

| Plik | Rola |
|------|------|
| `repository.diseant-<ver>.zip` | Paczka „Install from zip” włączająca zdalne repo |
| `plugin.program.nfsu2-<ver>.zip` | Pełny zip wtyczki (z binarkami bootstrap) |
| `repo/` | Drzewo zdalne: `addons.xml`, `addons.xml.md5`, zipy addonów |

`repo/plugin.program.nfsu2/*.zip` jest w **Git LFS** (duży artefakt).

## English

Install `repository.diseant-*.zip` via Kodi’s “Install from zip”, then install **Underground 2 Revived** from **Diseant Repository**. Rebuild the remote tree with `./scripts/pack_repo.sh` after bumping `plugin.program.nfsu2` / `repository.diseant` versions.
