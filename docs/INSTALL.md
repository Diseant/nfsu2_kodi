# Instalacja / Installation

## Wymagania

- **Kodi 19+** (Python 3 / `xbmc.python` ≥ 3.0.1)
- Dostęp do internetu przy pierwszym uruchomieniu (pobranie Chrome for Testing)
- Dla LibreELEC/CoreELEC Generic x86_64: typowy box z GPU/Vulkan lub fallback soft GPU
- Gra na stronie [nfsu2.xyz](https://nfsu2.xyz) — własna kopia / seed zgodnie z zasadami serwisu

## Instalacja z ZIP (wszystkie platformy)

1. Skopiuj `plugin.program.nfsu2-<wersja>.zip` na urządzenie (SMB, pendrive, HTTP).
2. W Kodi: **Add-ons → ⋮ → Install from zip file**.
3. Wskaż zip → potwierdź.
4. Addon pojawi się jako **Underground 2 Revived** (Program / Game).

Aktualizacja = instalacja nowszego zipa nad starym (ustawienia w `addon_data` zostają).

### Skąd wziąć zip

- Release / zip na GitHub: [Diseant/nfsu2_kodi](https://github.com/Diseant/nfsu2_kodi/releases)
- Albo zbuduj lokalnie: `./scripts/pack_zip.sh` (patrz [ARCHITECTURE.md](ARCHITECTURE.md))
- Clone źródła: `git lfs install && git clone … && git lfs pull` — archiwa `resources/bin/*.tar.gz` są w **Git LFS** (bez `lfs pull` zip będzie zepsuty)

## LibreELEC / CoreELEC

Na **LibreELEC Generic** Play = pełnoekranowa sesja gry z **nfsu2.xyz** (DRM handoff), **nie** osobne okno przeglądarki obok Kodi.

Docelowy tor:

1. Play wtyczki (splash w Kodi).
2. Addon pobiera **game runtime** (Chrome for Testing) do `addon_data/runtime` jeśli brak.
3. `systemd-run` startuje sesję poza cgroupem Kodi → szybkie zwolnienie DRM (SIGTERM/SIGKILL) → **cage** (GBM, Wayland) + runtime w kiosku → nfsu2.xyz.
4. Cage retry 2–3× przy zajętym DRM; `LIBSEAT_BACKEND=builtin` gdy brak seatd.
5. Po wyjściu z gry `trap` przywraca Kodi; diagnostyka: `engine/engine.log`.

Bootstrap LE (bez ręcznego SSH):

- Archiwa w `plugin.program.nfsu2/resources/bin/`:
  - `gbm-compat-x86_64.tar.gz` — cage / libseat / …
  - `chrome-deps-x86_64.tar.gz` — GTK/X11/ATK/… + `libbz2.so.1` / `libbz2.so.1.0` dla CFT (Fedora nie ma Debianowego SONAME `.1.0`)
  - `vulkan-radeon-x86_64.tar.gz` — RADV tylko dla LE z GPU AMD (Intel/NVIDIA = soft-skip)
- Przy Play wypakowanie do `userdata/addon_data/plugin.program.nfsu2/` + `LD_LIBRARY_PATH` + `chmod`.
- Marker wersji: `resources/bin/BOOTSTRAP_VERSION` — nowszy addon odświeża bootstrap.
- Desktop Fedora/X11/Wayland: bez cage/RADV hard-require — systemowe GL/Vulkan (Intel/AMD/NVIDIA).

Log silnika:

```text
userdata/addon_data/plugin.program.nfsu2/engine/engine.log
```

**Nie trzeba** ręcznie kopiować bibliotek ani `chmod` przez SSH.

## Desktop Linux (X11 / Wayland)

1. Zainstaluj zip w Kodi desktop (Fedora / Ubuntu / … — Intel, AMD lub NVIDIA).
2. Play → autodetect GPU/OS → system Chrome (gdy waliduje) lub Chrome for Testing w oknie / kiosk (bez DRM cage, bez wymogu RADV/`vulkan-radeon`).
3. Autodetect: **Intel HD Gen7–9** → ANGLE GLES + Dawn OpenGLES Compatibility (bez Vulkan/ANV, bez SwiftShader; Chromium wymaga ANGLE do OpenGLES WebGPU); **Iris Xe / AMD / NVIDIA** → host Vulkan gdy ICD jest; SwiftShader tylko Chromebook / brak DRM. Profil + `gpu_verify` trafiają do `engine.log`.
4. Na Fedorze: **google-chrome** / chromium (system); dla Iris/AMD także `mesa-vulkan-drivers`. Soft/ANGLE fallback jest odrzucany — przy software rendererze jedna próba `desktop` GL, potem głośny `last_error`.
5. Możesz wskazać własną ścieżkę przeglądarki w ustawieniach (`browser_path`), inaczej auto system Chrome → CFT.
6. `chrome-deps` tylko dla LibreELEC/CFT na appliance; na desktopie **nie** wchodzi do `LD_LIBRARY_PATH` (wygrywa host Mesa i965/iris).

## Windows / macOS

- Addon jest oznaczony `platform=all` i pobiera CFT pod hosta.
- Sesja DRM cage jest specyficzna dla Linux/LE — na Win/mac oczekuj okna Chrome.
- Testuj na aktualnym Kodi; zgłaszaj problemy w Issues.

## Pierwszy Play — bootstrap CFT

1. Sprawdzenie / pobranie **Chrome for Testing** → `addon_data/.../runtime/`.
2. Na LE: unpack `*.tar.gz` z `resources/bin/`.
3. Snapshot głośności Kodi → Pulse.
4. Start Chrome z remote debugging (CDP), splash, seed, auto-Play freeroam.

Wyłącz auto-download tylko jeśli CFT jest już lokalnie (`runtime_auto_download` / ścieżka przeglądarki).

## English notes

Install the versioned zip from Kodi’s “Install from zip”. On LibreELEC/CoreELEC the addon unpacks bundled GBM/Chrome dependency tarballs into addon_data and runs a fullscreen cage session. Desktop Linux/Windows/macOS use Chrome for Testing without the Linux DRM cage. First Play downloads CFT automatically unless disabled.
