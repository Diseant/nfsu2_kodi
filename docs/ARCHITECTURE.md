# Architektura / Architecture

## Drzewo repozytorium

```text
nfsu2_kodi/
├── README.md
├── LICENSE                 # MIT
├── docs/                   # dokumentacja PL(+EN)
├── scripts/pack_zip.sh     # budowa zipa instalacyjnego
└── plugin.program.nfsu2/   # źródło addonu Kodi
    ├── addon.xml
    ├── default.py
    └── resources/
        ├── settings.xml
        ├── language/       # en_GB, pl_PL
        ├── media/          # icon, fanart, splash-logo, …
        ├── skins/default/  # WindowXML UI + ICONS.md
        ├── bin/            # *.tar.gz bootstrap LE (+ BOOTSTRAP_VERSION)
        ├── games/          # gamepace helpers
        └── lib/            # Python silnik
```

## Moduły Python (`resources/lib/`)

| Moduł | Rola |
|-------|------|
| `launcher.py` / `engine.py` / `engine_worker.py` | Start sesji, wrapper, watchdog |
| `runtime.py` | CFT, Chromebook/soft GPU, flagi Chrome |
| `compat.py` | cage / GBM / LE handoff |
| `bootstrap.py` | Wersja bootstrapu binarek |
| `cdp.py` | Chrome DevTools Protocol: splash, lobby hide, seed, auto-play |
| `session.py` | Sesja gry / status splash |
| `input_bridge.py` | Pilot/pad → CDP; volume; exit |
| `audio.py` | Snapshot / Pulse volume |
| `skin_osd.py` | OSD głośności + modal wyjścia UG2 |
| `quality.py` | Auto profil jakości |
| `gui.py` / `menu.py` | UI Kodi |
| `profile.py` / `site.py` / `sitemap.py` | Profil, URL, nawigacja |
| `padmap.py` | Mapowanie pada |

## Przepływ runtime (LE)

```text
Kodi UI Play
  → snapshot volume / mute Kodi
  → ensure CFT + unpack bin/*.tar.gz
  → stop Kodi, start cage + Chrome (--remote-debugging-port)
  → CDP: early hide + splash + seed + quality ini + Play
  → freeroam live → fade splash; soft lobby-only re-hide
  → input_bridge (volume / exit / keys)
  → exit → kill Chrome/cage → start Kodi
```

## Co jest w Gicie vs lokalnie

| Commitowane | Ignorowane |
|-------------|------------|
| Źródła addonu, docs, LICENSE | `compat-stage/` |
| `resources/bin/*-x86_64.tar.gz` | wypakowane `chrome-deps/`, `gbm-compat/` |
| skrypty pack | historyczne `plugin.program.nfsu2-*.zip` w root |
| | `addon_data/`, sekrety, `__pycache__` |

## Pakowanie zip

```bash
./scripts/pack_zip.sh
# → plugin.program.nfsu2-<wersja>.zip
```

Zip **nie** zawiera wypakowanych katalogów deps (tylko `.tar.gz`), zgodnie z `pack_zip.sh`.

## English

The Kodi addon lives under `plugin.program.nfsu2/`. LibreELEC play path stops Kodi, runs a GBM cage + Chrome for Testing, drives the page over CDP (splash, seed, auto freeroam), then restores Kodi. Pack installable zips with `scripts/pack_zip.sh`. Keep secrets and extracted bootstrap trees out of git.
