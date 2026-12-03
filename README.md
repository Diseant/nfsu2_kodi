# Underground 2 Revived — Kodi (`plugin.program.nfsu2`)

Uniwersalny launcher oficjalnego **[nfsu2.xyz](https://nfsu2.xyz)** w Kodi.  
Addon uruchamia Chrome for Testing (WebGPU / WebAssembly), przykrywa lobby marketingowe splash’em i wjeżdża w freeroam.

**Autor wtyczki (provider):** [Diseant](https://github.com/Diseant)  
**Licencja:** MIT · **Wersja:** zob. `plugin.program.nfsu2/addon.xml`  
**To nie jest core libretro.** Projekt fanowski — niepowiązany z Electronic Arts.

> English summary below · pełna dokumentacja: [`docs/`](docs/)

---

## Co to robi

| | |
|---|---|
| Źródło gry | Oficjalna strona **nfsu2.xyz** (WebGPU) |
| Runtime | Chrome for Testing (CFT) pobierane do `addon_data/runtime` |
| LibreELEC / CoreELEC | Sesja DRM: stop Kodi → **cage (GBM)** + Chrome → powrót do Kodi |
| Desktop Linux | Okno / kiosk Chrome (X11 / Wayland) |
| Windows / macOS | Kodi + Chrome for Testing (ścieżki desktopowe; DRM cage = Linux) |
| UI | Własny splash + menu Kodi (PL/EN), bez kredytu „by …” w UI |

---

## Szybki start

1. Zainstaluj w Kodi zip: `plugin.program.nfsu2-<wersja>.zip`  
   (Add-ons → Install from zip file).
2. Otwórz **Underground 2 Revived**.
3. Ustaw **Cloud seed** (opcjonalnie, zalecane) w ustawieniach / zakładce Cloud.
4. Wybierz **Play**.

Przy pierwszym Play addon:

- pobiera **Chrome for Testing** pod architekturę hosta,
- na LE/CE wypakowuje **gbm-compat (cage)** i **chrome-deps** z `resources/bin/*.tar.gz`,
- zapisuje profil / seed / jakość w `userdata/addon_data/plugin.program.nfsu2/`.

Szczegóły: [docs/INSTALL.md](docs/INSTALL.md) · [docs/USAGE.md](docs/USAGE.md)

---

## Platformy

| Platforma | Status |
|-----------|--------|
| **LibreELEC Generic** (x86_64) | Główny target — pełny ekran DRM + WebGPU |
| **CoreELEC** (gdy jest GPU/WebGPU + cage) | Wspierany ten sam tor LE |
| **Desktop Linux** (X11/Wayland, Kodi) | Chrome w oknie / kiosk |
| **Chromebook / soft GPU** | Tryb „potato” (SwiftShader / obniżona jakość) — zob. docs |
| **Windows / macOS Kodi** | Bootstrap CFT; bez Linuxowego cage DRM |

---

## Sterowanie (w skrócie)

- **Pad / pilot** — mapowanie w menu Kontroler; D-pad i OK/Back w menu strony; w freeroam pad idzie natywnie do Chrome.
- **VOL+ / VOL− / Mute** — Pulse jak w Kodi + OSD z dużym `%` i paskiem.
- **Escape / Back (krótko)** — w freeroam: menu gry (pause/location); przed grą: modal wyjścia.
- **Home / Stop / Back przytrzymany** — wyjście do Kodi.

---

## Dokumentacja

| Plik | Zawartość |
|------|-----------|
| [docs/INSTALL.md](docs/INSTALL.md) | Instalacja zip, LE/CE, desktop, bootstrap CFT |
| [docs/USAGE.md](docs/USAGE.md) | Play, seed/cloud, ustawienia, pad, głośność, wyjście |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Struktura katalogów, silnik, CDP, packing |
| [docs/CREDITS.md](docs/CREDITS.md) | Ikony game-icons.net (CC BY 3.0) |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Chromebook / soft GPU / znane ograniczenia |
| [docs/PUBLISH.md](docs/PUBLISH.md) | Push na GitHub (`Diseant/nfsu2_kodi`) |

Pakowanie zip ze źródeł:

```bash
./scripts/pack_zip.sh          # wersja z addon.xml
./scripts/pack_zip.sh 1.7.38   # wymuszona wersja w nazwie pliku
```

---

## English

**Underground 2 Revived** is a Kodi plugin that launches the official [nfsu2.xyz](https://nfsu2.xyz) WebGPU build via Chrome for Testing. On LibreELEC/CoreELEC it hands off the display to a GBM cage session; on desktop Linux it runs Chrome under X11/Wayland. Not a libretro core. Fan project — not affiliated with EA.

- Install the addon zip → open the plugin → set optional **cloud seed** → **Play**.
- First run downloads CFT into addon data and unpacks LE bootstrap archives.
- Full docs (install, usage, architecture, credits, limitations) live under [`docs/`](docs/).
- Provider / author: **Diseant**. License: **MIT**.

---

## Disclaimer

Fan launcher only. You need a legal copy / access path as required by nfsu2.xyz.  
No game assets are redistributed in this repository beyond launcher UI media.
