# Underground 2 Revived — Kodi (`plugin.program.nfsu2`)

Universal Kodi launcher for the official **[nfsu2.xyz](https://nfsu2.xyz)** WebGPU client (default), with optional support for other browser ports such as **[NFS Most Wanted Online](https://nfsmwo.com/)** (`web.nfsmwo.com`).

The add-on downloads **Chrome for Testing** (CFT) into `addon_data/runtime`, covers the marketing lobby with a splash, then enters freeroam. On LibreELEC / CoreELEC Generic it uses a full-screen **DRM handoff** (not a browser window beside Kodi). On desktop Linux it **autodetects** GPU/OS (Intel HD → ANGLE GLES + Dawn OpenGLES Compatibility WebGPU; Iris/AMD/NVIDIA → host Vulkan) and prefers system Chrome with host Mesa — never SwiftShader on DRM desktops.

Switch ports from the **Play** / **Info** tab (**Game port**) or Settings → General. The live nfsu2.xyz menu is fetched on Refresh so plugin tabs stay current with the site.

| | |
|---|---|
| **Provider** | [Diseant](https://github.com/Diseant) |
| **License** | MIT |
| **Version** | See `plugin.program.nfsu2/addon.xml` |
| **Source** | https://github.com/Diseant/nfsu2_kodi |

This is **not** a libretro core. Fan project — not affiliated with Electronic Arts.

Polish docs (optional): [`docs/`](docs/) (install/usage still bilingual where noted).

---

## Screenshots

![Kodi add-on information for Underground 2 Revived](docs/screenshots/01-kodi-addon-info.png)

*Kodi add-on page: summary, Open, Configure, and the usual install actions.*

![Play menu with Start freeroam selected](docs/screenshots/02-play-menu.png)

*Play menu: start freeroam, choose the game port and cloud seed, and see who is online.*

![nfsu2.xyz loading splash](docs/screenshots/03-loading-splash.png)

*Full-screen nfsu2.xyz splash while the session loads.*

![In-car freeroam cockpit with minimap and speedometer](docs/screenshots/04-freeroam-cockpit.png)

*In-car freeroam: cockpit view with the minimap and speedometer.*

---

## What it does

| | |
|---|---|
| Game source | Official **nfsu2.xyz** (WebGPU, default) · optional **nfsmwo.com** / `web.nfsmwo.com` |
| Menu sync | Live `#page-nav` / sections from the active port site |
| Language | Follows Kodi UI language for plugin strings + in-game `language` (when enabled) |
| Runtime | Chrome for Testing → `userdata/addon_data/plugin.program.nfsu2/runtime/` (or validated system Chrome on desktop) |
| LibreELEC / CoreELEC | Play = full-screen DRM: stop Kodi → **cage (GBM)** + WebGPU runtime → restore Kodi |
| Desktop Linux | Chrome window / kiosk (X11 / Wayland), forced host-GPU WebGPU (EGL/Vulkan) |
| Windows / macOS | CFT under Kodi (no Linux DRM cage) |
| UI | Plugin splash + Kodi menu (EN/PL) |

---

## Quick start

1. Install `plugin.program.nfsu2-<version>.zip` from [Releases](https://github.com/Diseant/nfsu2_kodi/releases) (Add-ons → Install from zip file).
2. Open **Underground 2 Revived**.
3. Optionally set a **Cloud seed** (Cloud tab / settings).
4. Choose **Play**.

On first Play the add-on:

- downloads **Chrome for Testing** for the host architecture (or uses a validated system Chrome/Chromium on desktop),
- on LE/CE unpacks **gbm-compat (cage)**, **chrome-deps** (incl. libbz2), and optional **vulkan-radeon** (AMD only),
- stores profile / seed / quality under `userdata/addon_data/plugin.program.nfsu2/`.

Details: [docs/INSTALL.md](docs/INSTALL.md) · [docs/USAGE.md](docs/USAGE.md)

---

## Platforms

| Platform | Status |
|----------|--------|
| **LibreELEC Generic** (x86_64) | Primary target — full-screen DRM + WebGPU |
| **CoreELEC** (GPU/WebGPU + cage) | Same LE-style path |
| **Desktop Linux** (X11/Wayland) | Chrome window / kiosk — Intel/AMD/NVIDIA host Vulkan |
| **Chromebook / soft GPU** | “Potato” profile (SwiftShader / lower quality) — see limitations |
| **Windows / macOS Kodi** | CFT bootstrap; no Linux DRM cage |

---

## LibreELEC Generic (DRM handoff)

Play is a **game session**, not “Chrome next to Kodi”:

1. Splash in Kodi → bootstrap deps + CFT if needed.
2. `systemd-run` starts the session **outside** the `kodi` cgroup.
3. Fast DRM release (SIGTERM/SIGKILL) → **cage** (Wayland) + kiosk runtime → nfsu2.xyz.
4. On exit, a shell `trap` starts Kodi again.

Engine log:

```text
userdata/addon_data/plugin.program.nfsu2/engine/engine.log
```

---

## Controls (short)

- **Pad / remote** — Controller menu mapping; D-pad / OK / Back in site UI; native pad in freeroam.
- **VOL+ / VOL− / Mute** — follows Kodi level on Pulse + on-screen % bar.
- **Escape / short Back** — in freeroam: in-game menus; before play: exit modal.
- **Home / Stop / long Back** — return to Kodi.

---

## Bootstrap binaries (Git LFS)

Large archives under `plugin.program.nfsu2/resources/bin/` are stored with **[Git LFS](https://git-lfs.com)**:

| Archive | Role |
|---------|------|
| `gbm-compat-x86_64.tar.gz` | cage / wlroots stack for LE GBM |
| `chrome-deps-x86_64.tar.gz` | extra libs for CFT on LE (NSS/GTK/X11 + libbz2.so.1/.1.0) |
| `vulkan-radeon-x86_64.tar.gz` | Mesa RADV ICD for LE AMD GPUs (skipped on Intel/NVIDIA/desktop) |

```bash
git lfs install
git clone https://github.com/Diseant/nfsu2_kodi.git
cd nfsu2_kodi
git lfs pull
```

Packaging an installable Kodi zip (embeds real tarballs, not LFS pointers):

```bash
./scripts/pack_zip.sh            # version from addon.xml
./scripts/pack_zip.sh 1.7.46     # force name version
```

---

## Documentation

| File | Contents |
|------|----------|
| [docs/INSTALL.md](docs/INSTALL.md) | Zip install, LE/CE, desktop, CFT bootstrap |
| [docs/USAGE.md](docs/USAGE.md) | Play, seed/cloud, settings, pad, volume, exit |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layout, engine, CDP, packing |
| [docs/CREDITS.md](docs/CREDITS.md) | game-icons.net (CC BY 3.0) |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Chromebook / soft GPU / known limits |
| [docs/PUBLISH.md](docs/PUBLISH.md) | Publishing to GitHub + LFS |

---

## Disclaimer

Fan launcher only. You need a legal copy / access path as required by nfsu2.xyz.  
This repository does not redistribute game assets beyond launcher UI media.
