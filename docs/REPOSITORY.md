# Diseant Repository (zdalne / remote)

Oficjalne **zdalne repozytorium Kodi** providera **Diseant**.

| | |
|---|---|
| **Źródło** | https://github.com/Diseant/nfsu2_kodi |
| **Addon repo** | `repository.diseant` |
| **Indeks** | [`repo/addons.xml`](../repo/addons.xml) |

## Instalacja (Install from zip)

1. Pobierz paczkę: **`repository.diseant-1.0.0.zip`**
   - z [Releases](https://github.com/Diseant/nfsu2_kodi/releases) albo z katalogu `dist/` / root po `./scripts/pack_repo.sh`
2. W Kodi: **Add-ons → ⋮ → Install from zip file** → wskaż zip.
3. Potem: **Install from repository → Diseant Repository → Program add-ons / Game** → **Underground 2 Revived**.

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
