# -*- coding: utf-8 -*-
"""
Game runtime host for official nfsu2.xyz (needs a Chromium-class WebGPU binary).

Universal policy (LibreELEC / CoreELEC / desktop Linux / Windows / macOS):
  1) settings browser_path — only if it actually runs
  2) cached Chrome for Testing under addon_data/runtime — preferred
  3) auto-download matching CFT for this OS/arch
  4) system chromium ONLY as last resort when it validates (never broken MX chromium)
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from typing import Callable, List, Optional, Tuple
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from . import profile as profile_mod

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")

CFT_JSON = (
    "https://googlechromelabs.github.io/chrome-for-testing/"
    "last-known-good-versions-with-downloads.json"
)
USER_AGENT = "plugin.program.nfsu2/1.7.46"

# PCI vendor IDs seen under /sys/class/drm/*/device/vendor
_GPU_VENDOR_AMD = "0x1002"
_GPU_VENDOR_INTEL = "0x8086"
_GPU_VENDOR_NVIDIA = "0x10de"


def runtime_root() -> str:
    path = os.path.join(profile_mod.addon_data_dir(), "runtime")
    os.makedirs(path, exist_ok=True)
    return path


def chrome_profile_dir() -> str:
    path = os.path.join(profile_mod.addon_data_dir(), "chrome-profile")
    os.makedirs(path, exist_ok=True)
    return path


def _splash_logo_src() -> str:
    """Prefer compact splash-logo.png, then logo.png / clearlogo.png from addon media."""
    try:
        addon_path = ADDON.getAddonInfo("path")
    except Exception:
        addon_path = ""
    media = os.path.join(addon_path, "resources", "media")
    for name in ("splash-logo.png", "logo.png", "clearlogo.png", "icon.png"):
        p = os.path.join(media, name)
        if os.path.isfile(p):
            return p
    return ""


def boot_blank_html_path() -> str:
    """Local black splash as --app= first paint (never white Chrome / NTP / landing)."""
    profile = chrome_profile_dir()
    path = os.path.join(profile, "nfsu2-boot.html")
    logo_dst = os.path.join(profile, "nfsu2-splash-logo.png")
    src = _splash_logo_src()
    if src:
        try:
            shutil.copy2(src, logo_dst)
        except OSError as exc:
            xbmc.log(f"[nfsu2] splash logo copy: {exc}", xbmc.LOGWARNING)
    logo_uri = "file://" + logo_dst if os.path.isfile(logo_dst) else ""
    img = (
        f'<img id="logo" src="{logo_uri}" alt="" />'
        if logo_uri
        else '<div id="logo-fallback">Underground 2 Revived</div>'
    )
    # 16:9-safe centered loader — logo keeps aspect (object-fit:contain), never stretched.
    html = f"""<!DOCTYPE html>
<html lang="en" style="background:#000;cursor:none;overflow:hidden"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark only">
<meta name="theme-color" content="#000000">
<title>Underground 2 Revived</title>
<style>
html,body{{margin:0;padding:0;background:#000!important;color:#c4c4c4;cursor:none!important;
  overflow:hidden!important;height:100%;width:100%;overscroll-behavior:none!important;
  scrollbar-width:none!important;-ms-overflow-style:none!important;
  font-family:"Helvetica Neue",Helvetica,Arial,sans-serif}}
html::-webkit-scrollbar,body::-webkit-scrollbar,*::-webkit-scrollbar{{display:none!important;width:0!important;height:0!important}}
html,body,*,*::before,*::after{{cursor:none!important}}
#splash{{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;
  background:#000!important;cursor:none!important;overflow:hidden!important;z-index:2147483646}}
#inner{{display:flex;flex-direction:column;align-items:center;justify-content:center;
  width:min(90vw,720px);max-height:90vh;padding:24px;box-sizing:border-box}}
#logo{{display:block;width:auto;height:auto;max-width:min(42vw,420px);max-height:min(28vh,220px);
  object-fit:contain;object-position:center;pointer-events:none}}
#logo-fallback{{color:#fff;font-size:clamp(22px,3.2vw,40px);font-weight:600;font-style:italic;
  letter-spacing:.02em;text-align:center;padding:0 16px}}
#tag{{margin-top:18px;color:#8a8a8a;font-size:13px;font-style:italic;letter-spacing:.08em}}
#loading{{margin-top:28px;color:#c4c4c4;font-size:clamp(15px,1.8vw,20px);font-weight:600;
  font-style:italic;letter-spacing:.14em;text-transform:uppercase}}
#loading span{{display:inline-block;animation:pulse 1.4s ease-in-out infinite}}
@keyframes pulse{{0%,100%{{opacity:.35}}50%{{opacity:1}}}}
</style>
<script>
try{{document.documentElement.style.cssText='background:#000!important;cursor:none!important;overflow:hidden!important';}}catch(e){{}}
</script>
</head>
<body style="background:#000;cursor:none;overflow:hidden">
<div id="splash"><div id="inner">{img}<div id="tag">nfsu2.xyz</div><div id="loading"><span>Loading</span></div></div></div>
</body></html>
"""
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
    except OSError as exc:
        xbmc.log(f"[nfsu2] boot html write failed: {exc}", xbmc.LOGWARNING)
    return path


def _x11_env() -> dict:
    """DISPLAY-aware env for cursor helpers (desktop / Chromebook Sommelier)."""
    env = os.environ.copy()
    if not env.get("DISPLAY") and os.path.isdir("/tmp/.X11-unix"):
        try:
            for name in sorted(os.listdir("/tmp/.X11-unix")):
                if name.startswith("X"):
                    env["DISPLAY"] = f":{name[1:]}"
                    break
        except OSError:
            pass
    # Tiny blank cursor theme fallback when CSS cursor:none is late
    env.setdefault("XCURSOR_SIZE", "1")
    return env


def hide_system_cursor_x11() -> None:
    """Blank the X11 root cursor so Chromebook/desktop kiosk has no OS mouse pointer."""
    if not has_x11():
        return
    profile = chrome_profile_dir()
    try:
        os.makedirs(profile, exist_ok=True)
    except OSError:
        return
    xbm = os.path.join(profile, "nfsu2-blank-cursor.xbm")
    # 1×1 empty bitmap — xsetroot -cursor mask mask
    payload = (
        "#define blank_width 1\n"
        "#define blank_height 1\n"
        "static unsigned char blank_bits[] = { 0x00 };\n"
    )
    try:
        with open(xbm, "w", encoding="utf-8") as fh:
            fh.write(payload)
    except OSError as exc:
        xbmc.log(f"[nfsu2] blank cursor write: {exc}", xbmc.LOGWARNING)
        return
    env = _x11_env()
    if not env.get("DISPLAY"):
        return
    blanked = False
    # Prefer empty bitmap; fall back to named "none"/invisible if the theme provides it
    for args in (
        ["xsetroot", "-cursor", xbm, xbm],
        ["xsetroot", "-cursor_name", "none"],
        ["xsetroot", "-cursor_name", "invisible"],
    ):
        if not shutil.which(args[0]):
            continue
        try:
            subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            blanked = True
            xbmc.log(f"[nfsu2] X11 cursor blanked ({' '.join(args[:2])})", xbmc.LOGINFO)
            break
        except OSError as exc:
            xbmc.log(f"[nfsu2] cursor hide via {args[0]} skipped: {exc}", xbmc.LOGDEBUG)
    # Keep pointer invisible even if the window manager restores the default later
    if shutil.which("unclutter"):
        try:
            subprocess.Popen(
                ["unclutter", "-idle", "0", "-root", "-noevents"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
            )
            blanked = True
            xbmc.log("[nfsu2] X11 cursor hidden (unclutter)", xbmc.LOGINFO)
        except OSError as exc:
            xbmc.log(f"[nfsu2] unclutter cursor hide skipped: {exc}", xbmc.LOGDEBUG)
    if not blanked:
        xbmc.log("[nfsu2] X11 cursor hide: no xsetroot/unclutter available", xbmc.LOGDEBUG)


def apply_cursor_hide_env(env: Optional[dict] = None) -> dict:
    """Env tweaks so Chrome/X11/Wayland paint without a visible OS pointer."""
    out = dict(env or os.environ)
    out.setdefault("XCURSOR_SIZE", "1")
    # Software cursor path is easier to blank via CSS on cage / Chromebook
    out.setdefault("WLR_NO_HARDWARE_CURSORS", "1")
    return out


def boot_blank_url() -> str:
    path = boot_blank_html_path()
    return "file://" + path


def has_x11() -> bool:
    """True only when a real X11 display server is present (not LibreELEC Generic GBM)."""
    if os.environ.get("DISPLAY"):
        # LibreELEC Generic has no X; don't trust a stale DISPLAY from nowhere
        if os.path.isdir("/tmp/.X11-unix"):
            try:
                if any(name.startswith("X") for name in os.listdir("/tmp/.X11-unix")):
                    return True
            except OSError:
                pass
        # Desktop often has DISPLAY + socket
        return True
    if os.path.isdir("/tmp/.X11-unix"):
        try:
            return any(name.startswith("X") for name in os.listdir("/tmp/.X11-unix"))
        except OSError:
            pass
    return False


def has_wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def has_display() -> bool:
    """Any windowing display usable by stock Chrome for Testing (X11 or Wayland)."""
    return has_x11() or has_wayland()


def is_appliance_os() -> bool:
    """LibreELEC / CoreELEC / similar appliance with /storage/.kodi."""
    if os.path.isdir("/storage/.kodi"):
        return True
    if os.path.isfile("/etc/os-release"):
        try:
            with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read().lower()
            if "libreelec" in data or "coreelec" in data:
                return True
        except OSError:
            pass
    return False


def is_gbm_only() -> bool:
    """
    Appliance GBM (LibreELEC Generic / CoreELEC): Kodi owns DRM, no X11/Wayland.
    Stock CFT needs cage handoff here.
    """
    if has_x11() or has_wayland():
        return False
    if os.path.isdir("/storage/.kodi") and not os.path.isdir("/tmp/.X11-unix"):
        return True
    if os.path.isfile("/etc/os-release"):
        try:
            with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read().lower()
            if ("libreelec" in data or "coreelec" in data) and not has_x11():
                return True
        except OSError:
            pass
    return False


def host_os() -> str:
    return platform.system().lower()


def is_desktop_host() -> bool:
    """True when we keep Kodi running and open an inplace Chrome window."""
    system = host_os()
    if system in ("windows", "darwin"):
        return True
    if system == "linux" and has_display() and not is_gbm_only() and not is_appliance_os():
        return True
    # Appliance with real X11/Wayland (rare) can still use inplace
    if has_display() and not is_gbm_only() and not is_appliance_os():
        return True
    return False


def is_chromebook() -> bool:
    """Dell Chromebook / ChromeOS / Crostini / Flex — weak/no discrete Vulkan GPU."""
    markers = []
    for path in (
        "/etc/os-release",
        "/etc/lsb-release",
        "/sys/class/dmi/id/product_name",
        "/sys/class/dmi/id/sys_vendor",
        "/sys/class/dmi/id/board_name",
        "/sys/class/dmi/id/chassis_type",
        "/sys/devices/virtual/dmi/id/product_name",
        "/sys/devices/virtual/dmi/id/board_name",
        "/run/chromeos-config/v1/identity/board-name",
    ):
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    markers.append(fh.read().lower())
            except OSError:
                pass
    blob = " ".join(markers)
    if any(
        s in blob
        for s in (
            "chromeos",
            "chrome os",
            "chromiumos",
            "chromebook",
            "chromebox",
            "chromeos flex",
            "cros-",
            "google_bertha",
            "reven",  # ChromeOS Flex board
            "brya",
            "dedede",
            "octopus",
            "hatch",
            "volteer",
            "guybrush",
            "zork",
            "nissa",
            "skyrim",
        )
    ):
        return True
    # Dell Chromebook / Flex product names often omit "chromeos" in DMI
    if "dell" in blob and any(
        s in blob for s in ("chromebook", "latitude 3", "latitude 5", "inspiron chromebook")
    ):
        return True
    if os.path.isdir("/opt/google/cros-containers") or os.path.isdir("/mnt/chromeos"):
        return True
    if os.path.isdir("/usr/share/chromeos-assets") or os.path.isdir("/usr/share/chromeos"):
        return True
    if os.path.exists("/dev/disk/by-label/CROS") or os.path.exists("/dev/disk/by-label/EFI-SYSTEM"):
        if "chrome" in blob or "google" in blob:
            return True
    if os.environ.get("SOMMELIER_X11") or os.environ.get("CROS_SESSION") or os.environ.get("SOMELIER_VERSION"):
        return True
    # Crostini / termina guest marker
    if os.path.isfile("/dev/.cros_milestone") or os.path.isdir("/mnt/shared"):
        if os.environ.get("DISPLAY") and not has_drm_gpu():
            return True
    return False


def has_drm_gpu() -> bool:
    dri = "/dev/dri"
    if not os.path.isdir(dri):
        return False
    try:
        return any(n.startswith("card") for n in os.listdir(dri))
    except OSError:
        return False


def drm_gpu_vendors() -> set:
    """
    Return normalized GPU vendor tags from DRM PCI ids: {'amd','intel','nvidia'}.
    Empty when /sys is unavailable (common in some containers).
    """
    vendors: set = set()
    dri = "/sys/class/drm"
    if not os.path.isdir(dri):
        return vendors
    try:
        names = os.listdir(dri)
    except OSError:
        return vendors
    for name in names:
        # Prefer cardN (not cardN-DP-1 connectors)
        if not name.startswith("card") or "-" in name:
            continue
        path = os.path.join(dri, name, "device", "vendor")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                raw = fh.read().strip().lower()
        except OSError:
            continue
        if not raw.startswith("0x"):
            raw = "0x" + raw
        if raw == _GPU_VENDOR_AMD:
            vendors.add("amd")
        elif raw == _GPU_VENDOR_INTEL:
            vendors.add("intel")
        elif raw == _GPU_VENDOR_NVIDIA:
            vendors.add("nvidia")
    return vendors


def primary_gpu_vendor() -> str:
    """Best-effort single vendor tag for ANGLE/ICD selection ('' if unknown)."""
    vendors = drm_gpu_vendors()
    for tag in ("amd", "intel", "nvidia"):
        if tag in vendors:
            return tag
    return ""


def system_vulkan_icd_paths() -> List[str]:
    """Host Vulkan ICD JSON paths (Mesa ANV/RADV, NVIDIA, …) — never the plugin RADV bundle."""
    found: List[str] = []
    dirs = (
        "/usr/share/vulkan/icd.d",
        "/etc/vulkan/icd.d",
        "/usr/lib/x86_64-linux-gnu/vulkan/icd.d",
        "/usr/lib64/vulkan/icd.d",
        "/usr/lib/vulkan/icd.d",
        "/usr/local/share/vulkan/icd.d",
        # Flatpak / snap host mirrors (rare)
        "/usr/lib/x86_64-linux-gnu/GL/vulkan/icd.d",
    )
    for d in dirs:
        if not os.path.isdir(d):
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".json"):
                continue
            # Skip explicit software ICDs in host dirs
            low = name.lower()
            if "swiftshader" in low or "lavapipe" in low or "lvp_" in low:
                continue
            path = os.path.join(d, name)
            if os.path.isfile(path):
                found.append(path)
    return found


def preferred_host_vulkan_icd() -> Optional[str]:
    """
    Pick the best host Vulkan ICD for this GPU (Intel ANV, AMD RADV, NVIDIA).
    Matches Firefox WGPU/Vulkan on Fedora Intel when mesa-vulkan-drivers is installed.
    """
    paths = system_vulkan_icd_paths()
    if not paths:
        return None
    vendor = primary_gpu_vendor()

    def _rank(path: str) -> int:
        name = os.path.basename(path).lower()
        if vendor == "intel":
            if "intel" in name or "anv" in name:
                return 0
        elif vendor == "amd":
            if "radeon" in name or "radv" in name:
                return 0
        elif vendor == "nvidia":
            if "nvidia" in name:
                return 0
        if "intel" in name or "anv" in name:
            return 1
        if "radeon" in name or "radv" in name:
            return 2
        if "nvidia" in name:
            return 3
        return 9

    ranked = sorted(paths, key=_rank)
    return ranked[0] if ranked else None


def has_usable_vulkan() -> bool:
    """True when the host (or plugin AMD RADV on appliance) can expose a Vulkan ICD."""
    if system_vulkan_icd_paths():
        return True
    # Bundled RADV only helps AMD (or unknown LE boxes that historically ship AMD)
    try:
        from . import bootstrap as bootstrap_mod

        icd = os.path.join(bootstrap_mod.vulkan_staging(), "icd.d", "radeon_icd.json")
        if os.path.isfile(icd):
            vendor = primary_gpu_vendor()
            if vendor in ("", "amd"):
                return True
    except Exception:
        pass
    return False


def should_use_bundled_radv() -> bool:
    """
    Bundled Mesa RADV is for LibreELEC Generic AMD boxes (stock LE has no Vulkan ICD).
    Never force it on Fedora/desktop Intel/NVIDIA — that breaks Play.
    """
    if is_desktop_host() or has_x11() or has_wayland():
        return False
    if not (is_appliance_os() or is_gbm_only()):
        return False
    vendor = primary_gpu_vendor()
    # Unknown vendor on LE: keep RADV optional (caller soft-fails); do not hard-pin here.
    return vendor in ("", "amd")


def needs_software_gpu() -> bool:
    """Prefer SwiftShader when Chromebook / no DRM / explicit soft setting."""
    if is_chromebook():
        return True
    try:
        pref = (ADDON.getSetting("desktop_angle") or "").strip().lower()
        if pref in ("swiftshader", "soft", "software", "vesa"):
            return True
        if pref in ("", "auto") and is_desktop_host() and not has_drm_gpu():
            return True
    except Exception:
        if is_desktop_host() and not has_drm_gpu():
            return True
    return False


def preferred_angle() -> str:
    """vulkan | gl | swiftshader — Chromebooks always soft (site GPU-ADAPTER-LINUX).

    Prefer host Vulkan (Intel ANV / AMD RADV / NVIDIA) like Firefox WGPU. GL is a
    secondary ANGLE path when no ICD exists — never pin OpenGLES/SwiftShader on a
    desktop Intel box that has mesa-vulkan-drivers. Soft is Chromebook-only / explicit.
    """
    try:
        pref = (ADDON.getSetting("desktop_angle") or "").strip().lower()
    except Exception:
        pref = ""
    # Chromebook / no DRM: never start on vulkan — site stays Not ready / Graphics
    if is_chromebook() or needs_software_gpu():
        if pref in ("gl", "opengl"):
            return "gl"
        return "swiftshader"
    if pref in ("gl", "opengl"):
        return "gl"
    if pref in ("swiftshader", "soft", "software", "vesa"):
        return "swiftshader"
    if pref == "vulkan":
        return "vulkan"
    # auto: host Vulkan ICD (ANV/RADV/NVIDIA) → vulkan; else GL ANGLE (still hardware)
    if has_usable_vulkan():
        return "vulkan"
    return "gl"


def webgpu_force_flags(angle_backend: str) -> List[str]:
    """
    Enable WebGPU without forcing a crippled software Dawn path on desktop GPUs.

    - Vulkan ANGLE → default Dawn adapter (host ANV/RADV/NVIDIA) — Firefox-class.
    - GL ANGLE (no Vulkan ICD) → default adapter; do NOT force OpenGLES/SwiftShader
      (those stutter badly vs Firefox on Fedora Intel).
    - SwiftShader → explicit soft path for Chromebook / no-GPU only.
    Desktop DRM hosts: minimal flag set (match a normal Chrome WebGPU session).
    """
    backend = (angle_backend or "vulkan").strip().lower() or "vulkan"
    if backend in ("soft", "software", "vesa"):
        backend = "swiftshader"
    if backend == "opengl":
        backend = "gl"
    desktop_hw = False
    try:
        desktop_hw = (
            is_desktop_host()
            and not is_chromebook()
            and backend != "swiftshader"
            and not is_appliance_os()
            and not is_gbm_only()
        )
    except Exception:
        desktop_hw = False
    if desktop_hw:
        # Same ballpark as opening nfsu2.xyz in stock Chrome/Firefox — no Dawn
        # feature soup, no forced soft adapters.
        flags = [
            "--enable-unsafe-webgpu",
            "--ignore-gpu-blocklist",
            "--enable-gpu",
            "--enable-gpu-rasterization",
            "--enable-zero-copy",
            "--use-webgpu-adapter=default",
        ]
        if backend == "vulkan" or has_usable_vulkan():
            flags.extend(["--enable-vulkan", "--use-vulkan=native"])
        return flags
    flags = [
        "--enable-unsafe-webgpu",
        "--enable-webgpu-developer-features",
        "--enable-dawn-features=allow_unsafe_apis",
        "--disable-dawn-features=use_dxc",
        "--ignore-gpu-blocklist",
        "--disable-gpu-driver-bug-workarounds",
        "--enable-gpu",
        "--enable-gpu-rasterization",
        "--enable-zero-copy",
    ]
    if backend == "swiftshader":
        flags.extend(
            [
                "--enable-unsafe-swiftshader",
                "--use-webgpu-adapter=swiftshader",
                "--use-vulkan=swiftshader",
                "--enable-vulkan",
            ]
        )
    elif backend == "gl":
        # Hardware GL: keep default Dawn adapter selection. Do not force OpenGLES
        # (slow) or enable-unsafe-swiftshader (start_chrome used to mis-detect soft).
        flags.extend(
            [
                "--use-webgpu-adapter=default",
            ]
        )
    else:
        flags.extend(
            [
                "--use-webgpu-adapter=default",
                "--enable-vulkan",
                "--use-vulkan=native",
            ]
        )
    return flags


def swiftshader_icd_path(chrome_binary: Optional[str] = None) -> Optional[str]:
    """Path to CFT-bundled vk_swiftshader_icd.json (software Vulkan / WebGPU)."""
    roots = []
    if chrome_binary:
        roots.append(os.path.dirname(os.path.abspath(chrome_binary)))
    cached = find_cached_runtime()
    if cached:
        roots.append(os.path.dirname(os.path.abspath(cached)))
    roots.append(runtime_root())
    for root in roots:
        for name in ("vk_swiftshader_icd.json", "vk_swiftshader_icd.json.disabled"):
            path = os.path.join(root, name)
            if os.path.isfile(path):
                # Ensure not disabled
                if path.endswith(".disabled"):
                    live = path[: -len(".disabled")]
                    try:
                        if not os.path.isfile(live):
                            os.rename(path, live)
                        path = live
                    except OSError:
                        continue
                return path
        # Walk one level for chrome-linux64/
        if os.path.isdir(root):
            try:
                for ent in os.listdir(root):
                    cand = os.path.join(root, ent, "vk_swiftshader_icd.json")
                    if os.path.isfile(cand):
                        return cand
            except OSError:
                pass
    return None


def platform_slug() -> Optional[str]:
    """Chrome-for-Testing platform id for this host."""
    system = host_os()
    machine = platform.machine().lower()
    if system == "linux" and machine in ("x86_64", "amd64"):
        return "linux64"
    if system == "linux" and machine in ("aarch64", "arm64"):
        return "linux-arm64"
    if system == "linux" and machine.startswith("arm"):
        # CFT has no armv7 build
        return None
    if system == "darwin" and machine in ("arm64", "aarch64"):
        return "mac-arm64"
    if system == "darwin":
        return "mac-x64"
    if system == "windows":
        # Prefer 64-bit CFT; win32 exists but WebGPU is better on win64
        if machine in ("amd64", "x86_64", "x64") or os.environ.get("PROCESSOR_ARCHITEW6432"):
            return "win64"
        if machine in ("arm64", "aarch64"):
            # No official CFT win-arm64 in Stable yet — try win64 under emulation if present later
            return "win64"
        return "win64"
    return None


def platform_label() -> str:
    slug = platform_slug() or f"{host_os()}-{platform.machine()}"
    return slug


def _is_runnable(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    if path.endswith(".exe"):
        return True
    try:
        os.chmod(path, os.stat(path).st_mode | 0o111)
    except OSError:
        pass
    return os.access(path, os.X_OK) or True  # LE zip may need chmod; still try exec


def is_bundled_cft(path: Optional[str]) -> bool:
    """True when binary lives under our addon_data/runtime tree."""
    if not path:
        return False
    try:
        root = os.path.realpath(runtime_root())
        real = os.path.realpath(path)
        return real == root or real.startswith(root + os.sep)
    except OSError:
        return "addon_data" in path.replace("\\", "/") and "/runtime/" in path.replace("\\", "/")


def _probe_env_for(binary: str) -> dict:
    env = os.environ.copy()
    try:
        from . import bootstrap

        bootstrap.ensure_bootstrap(ADDON.getAddonInfo("path"))
        env = bootstrap.apply_ld_path(env, ADDON.getAddonInfo("path"), binary)
    except Exception:
        cdir = os.path.dirname(os.path.abspath(binary))
        prev = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = cdir + (":" + prev if prev else "")
    return env


def validate_runtime(path: Optional[str], *, timeout: float = 20.0) -> Tuple[bool, str]:
    """
    Prove the binary can start. Rejects MX system chromium with symbol lookup
    errors (exit 127) so we fall through to Chrome for Testing.
    """
    if not path or not _is_runnable(path):
        return False, "missing"
    system = host_os()
    # macOS .app helper / Windows: existence is enough (no LD symbol drama)
    if system == "windows" or path.endswith(".exe"):
        return True, "ok-windows"
    if system == "darwin" or "Google Chrome for Testing.app" in path:
        return True, "ok-darwin"

    env = _probe_env_for(path)
    cmd = [path, "--version", "--no-sandbox", "--disable-gpu"]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        # Hung probe — treat as usable (CFT sometimes slow on LE)
        return True, "ok-timeout"
    except OSError as exc:
        return False, f"exec-failed:{exc}"

    err = (proc.stderr or b"").decode("utf-8", errors="replace")
    out = (proc.stdout or b"").decode("utf-8", errors="replace")
    text = (out + "\n" + err).strip()
    low = text.lower()
    if "symbol lookup error" in low or "undefined symbol" in low:
        return False, f"symbol-lookup:{text[-200:]}"
    if "error while loading shared libraries" in low:
        return False, f"missing-libs:{text[-200:]}"
    if proc.returncode not in (0, None) and not any(
        s in text for s in ("Chrome", "Chromium", "Google Chrome")
    ):
        # Non-zero without version banner — unusable (e.g. 127)
        return False, f"exit-{proc.returncode}:{text[-200:]}"
    if any(s in text for s in ("Chrome", "Chromium", "Google Chrome")):
        return True, "ok-version"
    if proc.returncode == 0:
        return True, "ok-exit0"
    return False, f"bad:{text[-200:]}"


def find_cached_runtime(root: Optional[str] = None) -> Optional[str]:
    """Binary already extracted under addon_data/runtime (all arches)."""
    root = root or runtime_root()
    slug = platform_slug()
    candidates = [
        os.path.join(root, "chrome-linux64", "chrome"),
        os.path.join(root, "chrome-linux-arm64", "chrome"),
        os.path.join(
            root,
            "chrome-mac-arm64",
            "Google Chrome for Testing.app",
            "Contents",
            "MacOS",
            "Google Chrome for Testing",
        ),
        os.path.join(
            root,
            "chrome-mac-x64",
            "Google Chrome for Testing.app",
            "Contents",
            "MacOS",
            "Google Chrome for Testing",
        ),
        os.path.join(root, "chrome-win64", "chrome.exe"),
        os.path.join(root, "chrome-win32", "chrome.exe"),
    ]
    # Prefer folder matching current slug
    if slug == "linux64":
        candidates = [candidates[0]] + [c for c in candidates if c != candidates[0]]
    elif slug == "linux-arm64":
        candidates = [candidates[1]] + [c for c in candidates if c != candidates[1]]
    elif slug == "mac-arm64":
        candidates = [candidates[2]] + [c for c in candidates if c != candidates[2]]
    elif slug == "mac-x64":
        candidates = [candidates[3]] + [c for c in candidates if c != candidates[3]]
    elif slug == "win64":
        candidates = [candidates[4]] + [c for c in candidates if c != candidates[4]]

    for path in candidates:
        if _is_runnable(path):
            return path
    if not os.path.isdir(root):
        return None
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name in ("chrome", "chrome.exe", "Google Chrome for Testing"):
                path = os.path.join(dirpath, name)
                if _is_runnable(path):
                    return path
    return None


def find_local_chrome(root: Optional[str] = None) -> Optional[str]:
    """Back-compat alias → cached private runtime only."""
    return find_cached_runtime(root)


def _system_candidates() -> List[str]:
    """Last-resort system browsers (validated before use)."""
    paths: List[str] = []
    system = host_os()
    if system == "darwin":
        for p in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        ):
            paths.append(p)
    elif system == "windows":
        local = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        for base in (local, pf, pf86):
            if not base:
                continue
            for rel in (
                r"Google\Chrome\Application\chrome.exe",
                r"Chromium\Application\chrome.exe",
                r"Microsoft\Edge\Application\msedge.exe",
            ):
                paths.append(os.path.join(base, rel))
    else:
        for p in (
            "/storage/.kodi/addons/browser.chrome/bin/chrome",
            "/storage/.kodi/addons/browser.chrome/chrome-linux/chrome",
            "/storage/.kodi/addons/browser.chromium/bin/chromium",
            "/storage/.kodi/addons/browser.chromium/bin/chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/google-chrome",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/chrome",
            "/usr/bin/brave-browser",
            "/usr/bin/brave-browser-stable",
            "/usr/bin/microsoft-edge",
            "/usr/bin/microsoft-edge-stable",
            "/usr/bin/vivaldi",
            "/usr/bin/vivaldi-stable",
            "/snap/bin/chromium",
            "/opt/google/chrome/chrome",
            "/opt/brave.com/brave/brave",
            "/opt/microsoft/msedge/msedge",
            "/opt/chromium.org/chromium/chrome",
        ):
            paths.append(p)
        for name in (
            "google-chrome-stable",
            "google-chrome",
            "chromium",
            "chromium-browser",
            "chrome",
            "brave-browser",
            "microsoft-edge",
            "vivaldi",
        ):
            found = shutil.which(name)
            if found:
                paths.append(found)
    seen = set()
    out: List[str] = []
    for p in paths:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def find_system_runtime() -> Optional[str]:
    """Return a system browser only if validate_runtime passes."""
    for path in _system_candidates():
        ok, why = validate_runtime(path)
        if ok:
            xbmc.log(f"[nfsu2] system runtime ok: {path} ({why})", xbmc.LOGINFO)
            return path
        if _is_runnable(path):
            xbmc.log(f"[nfsu2] skip broken system runtime: {path} ({why})", xbmc.LOGWARNING)
    return None


def configured_runtime() -> Optional[str]:
    raw = (ADDON.getSetting("browser_path") or "").strip()
    if not raw:
        return None
    path = xbmcvfs.translatePath(raw) if raw.startswith("special://") else raw
    if _is_runnable(path):
        return path
    return None


def allow_system_runtime() -> bool:
    """
    Prefer validated system Chrome/Chromium on desktop hardware (better Mesa/Vulkan
    than CFT). Explicit setting overrides; default True on desktop DRM hosts.
    """
    val = ADDON.getSetting("runtime_allow_system")
    if val != "":
        return val.lower() in ("true", "1", "yes")
    # Default: desktop with a real GPU may use system Chrome (Firefox-class WebGPU).
    if is_chromebook() or needs_software_gpu():
        return False
    if is_appliance_os() or is_gbm_only():
        return False
    return bool(is_desktop_host() and has_drm_gpu())


def resolve_game_runtime() -> Tuple[Optional[str], str]:
    """
    setting (if valid) → system Chrome on desktop hardware → cached CFT → missing
    System chromium is preferred on Fedora/desktop when it validates (Mesa ANV/RADV).
    """
    cfg = configured_runtime()
    if cfg:
        ok, why = validate_runtime(cfg)
        if ok:
            return cfg, "setting"
        xbmc.log(f"[nfsu2] configured runtime invalid ({why}): {cfg}", xbmc.LOGWARNING)

    if allow_system_runtime():
        system = find_system_runtime()
        if system:
            return system, "system"

    cached = find_cached_runtime()
    if cached:
        ok, why = validate_runtime(cached)
        if ok:
            return cached, "cached"
        xbmc.log(f"[nfsu2] cached CFT invalid ({why}): {cached}", xbmc.LOGWARNING)

    return None, "missing"


def auto_download_allowed() -> bool:
    val = ADDON.getSetting("runtime_auto_download")
    if val == "":
        return True
    return val.lower() in ("true", "1", "yes")


def _download(
    url: str,
    dest: str,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> None:
    """Stream download; status goes to splash/loader via progress_cb — no DialogProgress."""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=180) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        read = 0
        last_pct = -1
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)
            read += len(chunk)
            if progress_cb and total:
                pct = min(99, int(read * 100 / total))
                if pct != last_pct and (pct % 2 == 0 or pct >= 99):
                    last_pct = pct
                    mb = read // (1024 * 1024)
                    tot_mb = max(1, total // (1024 * 1024))
                    progress_cb(f"Downloading… {pct}% ({mb}/{tot_mb} MB)")


def _pick_download(slug: str) -> Tuple[str, str]:
    req = Request(CFT_JSON, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    channel = data.get("channels", {}).get("Stable") or data.get("channels", {}).get("Full")
    if not channel:
        raise RuntimeError("Chrome for Testing metadata missing Stable channel")
    version = channel.get("version", "")
    downloads = (channel.get("downloads") or {}).get("chrome") or []
    for item in downloads:
        if item.get("platform") == slug:
            return version, item["url"]
    available = sorted({item.get("platform") for item in downloads if item.get("platform")})
    raise RuntimeError(
        f"No Chrome for Testing build for {slug}. Available: {', '.join(available)}"
    )


def _fix_chrome_tree(chrome_dir: str) -> None:
    for dirpath, _, files in os.walk(chrome_dir):
        for name in files:
            path = os.path.join(dirpath, name)
            try:
                mode = os.stat(path).st_mode
                if (
                    name == "chrome"
                    or name.endswith(".so")
                    or "crashpad" in name
                    or name in ("chrome_sandbox", "chrome-sandbox", "nacl_helper")
                    or (mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
                ):
                    os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
    for helper in ("chrome_sandbox", "chrome-sandbox"):
        hp = os.path.join(chrome_dir, helper)
        if os.path.isfile(hp):
            try:
                os.chmod(hp, 0o4755)
            except OSError:
                pass


def _download_cft(progress_cb: Optional[Callable[[str], None]] = None) -> str:
    """Download + extract Chrome for Testing for this arch; return binary path."""
    if not auto_download_allowed():
        raise RuntimeError(
            "No usable Chrome for Testing and auto-download is disabled.\n"
            "Enable «Auto-download game runtime» in addon settings."
        )

    slug = platform_slug()
    if not slug:
        raise RuntimeError(
            f"Unsupported platform for Chrome for Testing: "
            f"{platform.system()} {platform.machine()}.\n"
            "Supported: linux x86_64 / aarch64, Windows x64, macOS Intel/Apple Silicon.\n"
            "armv7 and similar need a manual Game runtime path."
        )

    on_appliance = is_appliance_os()
    desktop = is_desktop_host()
    def _status(msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(msg)
            except Exception:
                pass
        try:
            from . import session as session_mod

            session_mod.update_splash_status(msg)
        except Exception:
            pass

    _status(f"Downloading Chrome for Testing ({slug})…")
    version, url = _pick_download(slug)
    xbmc.log(
        f"[nfsu2] downloading Chrome for Testing {version} ({slug}) "
        f"desktop={desktop} appliance={on_appliance}",
        xbmc.LOGINFO,
    )

    if desktop:
        where = f"desktop/{slug}"
    elif on_appliance:
        where = f"appliance/{slug}"
    else:
        where = slug
    _status(f"Chrome for Testing {version} ({where})…")
    root = runtime_root()
    suffix = ".zip" if url.endswith(".zip") else ".tar.gz"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp_path = tmp.name
    try:
        _download(url, tmp_path, progress_cb=_status)
        _status("Extracting Chrome for Testing…")
        if suffix == ".zip":
            with zipfile.ZipFile(tmp_path, "r") as zf:
                zf.extractall(root)
        else:
            with tarfile.open(tmp_path, "r:gz") as tf:
                tf.extractall(root)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    binary = find_cached_runtime(root)
    if not binary:
        raise RuntimeError(
            "Chrome for Testing downloaded but chrome binary not found under "
            f"{root}"
        )
    _fix_chrome_tree(os.path.dirname(binary))

    try:
        from . import bootstrap

        ok_b, bmsg = bootstrap.ensure_bootstrap(ADDON.getAddonInfo("path"))
        xbmc.log(f"[nfsu2] post-CFT bootstrap: {bmsg} ok={ok_b}", xbmc.LOGINFO)
    except Exception as boot_exc:
        xbmc.log(f"[nfsu2] post-CFT bootstrap: {boot_exc}", xbmc.LOGWARNING)

    ok, why = validate_runtime(binary)
    if not ok:
        raise RuntimeError(
            f"Chrome for Testing extracted but still unusable ({why}).\n"
            f"Binary: {binary}\n"
            "On desktop Linux, chrome-deps should provide GTK/NSS. "
            "Check GPU drivers / vulkan."
        )

    xbmc.log(f"[nfsu2] game runtime ready (downloaded): {binary}", xbmc.LOGINFO)
    return binary


def ensure_runtime(
    progress_cb: Optional[Callable[[str], None]] = None,
    *,
    force_download: bool = False,
) -> str:
    """
    Resolve a working game runtime. Prefers cached CFT; downloads when missing
    or broken. Never silently returns broken system /usr/bin/chromium.
    """
    if force_download:
        xbmc.log("[nfsu2] force CFT download requested", xbmc.LOGINFO)
        return _download_cft(progress_cb)

    path, source = resolve_game_runtime()
    if path:
        if source == "cached":
            _fix_chrome_tree(os.path.dirname(path))
            # Ensure chrome-deps for CFT on Linux
            try:
                from . import bootstrap

                bootstrap.ensure_bootstrap(ADDON.getAddonInfo("path"))
            except Exception:
                pass
        xbmc.log(f"[nfsu2] game runtime ({source}): {path}", xbmc.LOGINFO)
        return path

    # Download CFT; only then optionally fall back to a validated system browser
    try:
        return _download_cft(progress_cb)
    except Exception as download_exc:
        if allow_system_runtime():
            system = find_system_runtime()
            if system:
                xbmc.log(
                    f"[nfsu2] CFT download failed ({download_exc}); using system {system}",
                    xbmc.LOGWARNING,
                )
                return system
        raise


def disable_chrome_swiftshader(chrome_dir: Optional[str] = None) -> None:
    """Legacy helper — prefer restore_chrome_swiftshader + VK_ICD_FILENAMES=RADV."""
    restore_chrome_swiftshader(chrome_dir)


def restore_chrome_swiftshader(chrome_dir: Optional[str] = None) -> None:
    """
    Ensure SwiftShader libs exist as Dawn fallback (avoids exit 133 if RADV probe
    races). RADV is still preferred via VK_ICD_FILENAMES / VK_DRIVER_FILES.
    """
    if not chrome_dir or not os.path.isdir(chrome_dir):
        return
    for name in ("vk_swiftshader_icd.json", "libvk_swiftshader.so"):
        src = os.path.join(chrome_dir, name)
        dst = src + ".disabled"
        if os.path.isfile(dst) and not os.path.isfile(src):
            try:
                os.rename(dst, src)
                xbmc.log(f"[nfsu2] restored {name} (Dawn fallback; RADV via ICD)", xbmc.LOGINFO)
            except OSError as exc:
                xbmc.log(f"[nfsu2] cannot restore {name}: {exc}", xbmc.LOGWARNING)


def ensure_chrome_gpu_prefs(profile_dir: Optional[str] = None) -> None:
    """
    Hardware accel ON + kill Google NTP / crash-restore / sign-in chrome UI.
    Must run every launch — leftover exit_type=Crashed opens Google/NTP on LE TVs.
    """
    import json as _json

    profile_dir = profile_dir or chrome_profile_dir()
    boot_blank_html_path()
    default = os.path.join(profile_dir, "Default")
    os.makedirs(default, exist_ok=True)

    # Wipe session restore artifacts that resurrect Google NTP / previous tabs
    for name in (
        "Current Session",
        "Current Tabs",
        "Last Session",
        "Last Tabs",
        "Session Storage",
        "Sessions",
    ):
        path = os.path.join(default, name)
        try:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
    sessions_dir = os.path.join(default, "Sessions")
    if os.path.isdir(sessions_dir):
        try:
            for fn in os.listdir(sessions_dir):
                try:
                    os.remove(os.path.join(sessions_dir, fn))
                except OSError:
                    pass
        except OSError:
            pass

    pref_path = os.path.join(default, "Preferences")
    data: dict = {}
    if os.path.isfile(pref_path):
        try:
            with open(pref_path, "r", encoding="utf-8") as fh:
                data = _json.load(fh)
        except Exception:
            data = {}

    data["hardware_acceleration_mode_enabled"] = True
    data["hardware_acceleration_mode_previous"] = True
    data["hardware_acceleration_mode"] = {"enabled": True}
    data.pop("hardware_acceleration_mode_enabled_by_user", None)
    data["homepage"] = "about:blank"
    data["homepage_is_newtabpage"] = False
    data["browser"] = data.get("browser") if isinstance(data.get("browser"), dict) else {}
    data["browser"]["show_hub_popup_menu"] = False
    data["browser"]["has_seen_welcome_page"] = True
    data["browser"]["should_reset_check_default_browser"] = False
    data["session"] = {
        "restore_on_startup": 5,  # open specific URLs
        "startup_urls": ["about:blank"],
    }
    profile = data.get("profile") if isinstance(data.get("profile"), dict) else {}
    profile["exit_type"] = "Normal"
    profile["exited_cleanly"] = True
    data["profile"] = profile
    signin = data.get("signin") if isinstance(data.get("signin"), dict) else {}
    signin["allowed"] = False
    data["signin"] = signin
    data["search"] = {"suggest_enabled": False}
    data["ntp"] = {"custom_backgrounds": {}}
    data["translate"] = {"enabled": False}
    data["credentials_enable_service"] = False
    data["credentials_enable_autosignin"] = False
    data["password_manager"] = {"saving_enabled": False, "auto_signin": False}
    data["autofill"] = {"enabled": False, "profile_enabled": False, "credit_card_enabled": False}
    data["default_apps"] = "noinstall"
    data["enable_do_not_track"] = True
    data["safebrowsing"] = {"enabled": False}
    settings = data.setdefault("settings", {})
    if isinstance(settings, dict):
        settings["hardware_acceleration_mode_enabled"] = True
    profile["password_manager_enabled"] = False
    profile["default_content_setting_values"] = {
        "notifications": 2,
        "geolocation": 2,
        "media_stream_mic": 1,
        "media_stream_camera": 1,
        "automatic_downloads": 2,
    }
    data["profile"] = profile
    for key in ("gpu", "gpu_driver_bug_list_version", "gpu_blacklist_version"):
        data.pop(key, None)
    try:
        with open(pref_path, "w", encoding="utf-8") as fh:
            _json.dump(data, fh)
    except OSError as exc:
        xbmc.log(f"[nfsu2] chrome prefs write failed: {exc}", xbmc.LOGWARNING)

    local_state = os.path.join(profile_dir, "Local State")
    ls: dict = {}
    if os.path.isfile(local_state):
        try:
            with open(local_state, "r", encoding="utf-8") as fh:
                ls = _json.load(fh)
        except Exception:
            ls = {}
    ls["hardware_acceleration_mode_enabled"] = True
    ls["hardware_acceleration_mode_previous"] = True
    ls["hardware_acceleration_mode"] = {"enabled": True}
    for key in ("gpu_blocklist", "gpu_feature_info", "gpu"):
        if key in ls and isinstance(ls[key], dict):
            ls[key].pop("software_rendering", None)
    try:
        with open(local_state, "w", encoding="utf-8") as fh:
            _json.dump(ls, fh)
    except OSError:
        pass


def build_launch_args(
    binary: str,
    url: str,
    *,
    port: int = 9222,
    kiosk: bool = True,
    ozone: str = "x11",
    angle: str = "vulkan",
) -> list:
    """
    LibreELEC cage = Wayland compositor (Vulkan/RADV).

    Desktop Dell Chromebook / weak GPU: angle='swiftshader' forces software
    Vulkan ICD bundled with Chrome for Testing (VESA-like fallback) so WebGPU
    can still start without discrete GPU.
    """
    ensure_chrome_gpu_prefs()
    # Always keep SwiftShader libs on disk (Chromebook / soft fallback).
    restore_chrome_swiftshader(os.path.dirname(os.path.abspath(binary)))

    wayland = ozone == "wayland"
    linux = host_os() == "linux"
    angle_backend = (angle or "vulkan").strip().lower() or "vulkan"
    if angle_backend in ("soft", "software", "vesa"):
        angle_backend = "swiftshader"
    use_soft = angle_backend == "swiftshader"
    use_vk = angle_backend == "vulkan"
    use_gl = angle_backend in ("gl", "opengl")
    if use_gl:
        angle_backend = "gl"
    # Prefer Vulkan ANGLE on capable GPUs; soft = SwiftShader WebGPU path only.
    # Soft/Chromebook: skip CanvasOopRasterization / RawDraw — they burn CPU and
    # make freeroam feel like ~1 FPS while the in-game counter still looks fine.
    # IMPORTANT: do NOT fold needs_software_gpu() into soft_or_weak when the
    # caller already chose vulkan/gl — a flaky DRM probe used to disable GPU
    # rasterization and re-enable ANGLE on Fedora desktops (~1 FPS).
    soft_or_weak = use_soft or is_chromebook()
    # Fedora/desktop display: never enable RawDraw / ANGLE feature soup —
    # those nested compositor paths tank WebGPU vs stock Firefox (~1 FPS vs 20–30).
    desktop_hw = (
        is_desktop_host()
        and not use_soft
        and not is_chromebook()
        and not is_appliance_os()
        and not is_gbm_only()
    )
    # Hardware GL: do NOT enable UnsafeSwiftShader (that made start_chrome pin
    # SwiftShader ICD and stutter on Fedora Intel). Vulkan features stay off for
    # ANGLE-GL; Dawn still gets --use-webgpu-adapter=default from force flags.
    if desktop_hw:
        # Minimal enable-features — match a normal browser WebGPU session.
        gpu_features = "WebGPU,WebGPUService"
        if use_vk and has_usable_vulkan():
            gpu_features += ",Vulkan"
    else:
        gpu_features = ",".join(
            (
                [
                    "Vulkan",
                    "DefaultANGLEVulkan",
                    "VulkanFromANGLE",
                ]
                if use_vk
                else []
            )
            + (
                [
                    "Vulkan",
                    "DefaultANGLEVulkan",
                    "VulkanFromANGLE",
                    "UnsafeSwiftShader",
                ]
                if use_soft
                else []
            )
            + [
                "WebGPU",
                "WebGPUService",
            ]
            + ([] if soft_or_weak else ["UseSkiaRenderer", "CanvasOopRasterization"])
            + (["UseOzonePlatform"] if linux else [])
            # RawDraw only on LibreELEC cage — never desktop (1 FPS / jank)
            + (
                ["RawDraw"]
                if (linux and not wayland and not soft_or_weak and not desktop_hw)
                else []
            )
        )

    disable_ui_parts = [
        "TranslateUI",
        "UseChromeOSDirectVideoDecoder",
        "MediaRouter",
        "DialMediaRouteProvider",
        "PasswordManagerOnboarding",
        "AutofillServerCommunication",
        "InfiniteSessionRestore",
        "ChromeWhatsNewUI",
        "SigninInterceptBubble",
        "AccountConsistency",
        "PrivacySandboxSettings4",
        "NotificationTriggers",
        "PasswordImport",
        "AutofillEnableAccountWalletStorage",
        "GlobalMediaControls",
        "HappinessTrackingSurveysForDesktop",
        "ImprovedCookieControls",
    ]
    disable_ui = ",".join(disable_ui_parts)
    # First paint MUST be local black HTML — never nfsu2 landing, never Google NTP,
    # never default white Chrome compositor (Chromebook white-screen bug).
    # CDP navigates to the game URL under blackout after the runtime is up.
    first_paint = boot_blank_url()
    args = [
        binary,
        f"--user-data-dir={chrome_profile_dir()}",
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-service-autorun",
        "--disable-session-crashed-bubble",
        "--disable-infobars",
        "--disable-translate",
        "--disable-notifications",
        "--disable-desktop-notifications",
        "--disable-component-update",
        "--disable-domain-reliability",
        "--disable-client-side-phishing-detection",
        "--disable-hang-monitor",
        "--disable-prompt-on-repost",
        "--disable-search-engine-choice-screen",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-default-apps",
        "--disable-breakpad",
        "--noerrdialogs",
        "--disable-features=" + disable_ui,
        "--autoplay-policy=no-user-gesture-required",
        "--hide-crash-restore-bubble",
        "--suppress-message-center-popups",
        "--disable-save-password-bubble",
        "--disable-single-click-autofill",
        "--disable-prompt-on-repost",
        "--disable-component-extensions-with-background-pages",
        "--disable-ipc-flooding-protection",
        "--homepage=about:blank",
        # ARGB black — prevents white flash before boot HTML / if compositor stalls
        "--default-background-color=FF000000",
        "--force-dark-mode",
        f"--enable-features={gpu_features}",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--password-store=basic",
        "--use-mock-keychain",
        "--check-for-update-interval=31536000",
    ]
    if desktop_hw:
        # Native GPU path like stock Chrome — do NOT force ANGLE/SwiftShader adapters.
        # (--use-gl=angle + use-angle=gl/vulkan was a common 1 FPS path on Fedora Intel.)
        args.extend(
            [
                "--disable-gpu-sandbox",
                "--enable-native-gpu-memory-buffers",
            ]
        )
    else:
        args.extend(
            [
                "--disable-gpu-sandbox",
                "--use-gl=angle",
                f"--use-angle={'swiftshader' if use_soft else angle_backend}",
            ]
        )
    # WebGPU enable flags (Vulkan / GL / SwiftShader) — never omit.
    for flag in webgpu_force_flags(angle_backend):
        key = flag.split("=", 1)[0]
        if flag in args:
            continue
        if any(a == key or a.startswith(key + "=") for a in args):
            continue
        args.append(flag)
    if soft_or_weak:
        # Pace frames — uncapped SwiftShader burns CPU and freeroam feels like 1 FPS
        # while the site FPS counter still reports ~50+. Keep vsync / frame limit ON.
        args.extend(
            [
                "--disable-gpu-rasterization",
                "--disable-accelerated-2d-canvas",
                "--disable-accelerated-video-decode",
                "--disable-zero-copy",
                "--disable-smooth-scrolling",
                "--disable-lcd-text",
                "--disable-threaded-animation",
                "--disable-threaded-scrolling",
                "--num-raster-threads=1",
                "--renderer-process-limit=1",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--max-gum-fps=30",
            ]
        )
        # Strip any accidental uncapped flags from older launch profiles
        args = [
            a
            for a in args
            if a
            not in (
                "--disable-frame-rate-limit",
                "--disable-gpu-vsync",
                "--enable-gpu-rasterization",
                "--enable-zero-copy",
                "--enable-accelerated-2d-canvas",
                "--enable-accelerated-video-decode",
            )
        ]
    else:
        args.extend(
            [
                "--enable-gpu-rasterization",
                "--enable-zero-copy",
                "--enable-accelerated-2d-canvas",
                "--enable-accelerated-video-decode",
            ]
        )
    # --enable-vulkan / --use-webgpu-adapter* come from webgpu_force_flags above.
    if use_soft:
        # Chromebook / MX: NEVER --in-process-gpu — deadlocks SwiftShader WebGPU
        # and freezes the whole window on Dell Chromebook 1.
        args = [a for a in args if a != "--in-process-gpu"]
    if linux:
        # Prefer X11 on Chromebook (Sommelier) — Wayland ozone flickers more with CFT
        if is_chromebook() and has_x11():
            ozone = "x11"
            wayland = False
        args.append(f"--ozone-platform={ozone}")
        if wayland:
            args.append("--ozone-platform-hint=wayland")
    # Stash soft mode for start_chrome env (SwiftShader ICD)
    try:
        args._nfsu2_soft = use_soft  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        from . import audio as audio_mod

        for flag in audio_mod.chrome_audio_flags():
            if flag not in args and not any(
                a.startswith(flag.split("=")[0] + "=") for a in args if "=" in flag
            ):
                args.append(flag)
    except Exception:
        pass
    if kiosk:
        # Soft/Chromebook: 960×540 — SwiftShader freeroam dies at 720p+
        soft_scale = (ADDON.getSetting("soft_render_scale") or "960x540").strip().lower()
        soft_map = {
            "800x450": "800,450",
            "960x540": "960,540",
            "1024x576": "1024,576",
            "1280x720": "1280,720",
        }
        win = soft_map.get(soft_scale, "960,540") if soft_or_weak else "1920,1080"
        args.extend(
            [
                "--kiosk",
                f"--app={first_paint}",
                "--start-fullscreen",
                "--window-position=0,0",
                f"--window-size={win}",
                "--force-device-scale-factor=1",
                "--class=nfsu2-engine",
                "--name=Underground 2 Revived",
            ]
        )
        if not soft_or_weak:
            args.append("--start-maximized")
        else:
            extra_dis = (
                "CalculateNativeWinOcclusion,IntensiveWakeUpThrottling,"
                "BackForwardCache,MediaRouter,AudioServiceOutOfProcess,"
                "VizDisplayCompositor"
            )
            for i, a in enumerate(args):
                if a.startswith("--disable-features="):
                    args[i] = a + "," + extra_dis
                    break
            args.extend(
                [
                    "--disable-partial-raster",
                    "--disable-checker-imaging",
                    "--disable-composited-antialiasing",
                    "--disable-font-subpixel-positioning",
                    "--disable-canvas-aa",
                    "--disable-2d-canvas-clip-aa",
                    "--disable-yuv-image-decoding",
                    "--disable-software-rasterizer",  # keep ANGLE path; strip if breaks
                ]
            )
            # Prefer keeping software rasterizer for SwiftShader — remove the disable
            args = [a for a in args if a != "--disable-software-rasterizer"]
            try:
                args._nfsu2_soft_res = soft_scale if soft_scale in soft_map else "960x540"  # type: ignore
            except Exception:
                pass
    else:
        # Still never open marketing URL as the first window.
        args.extend(["--new-window", first_paint])
    # Keep caller url available for logging only (CDP uses launch.json url).
    _ = url
    return args


def start_chrome(args: list, env: Optional[dict] = None) -> subprocess.Popen:
    """Start the hidden WebGPU game host (Chromium-based runtime)."""
    run_env = dict(env) if env is not None else os.environ.copy()
    binary = args[0] if args else None
    soft = False
    try:
        soft = bool(getattr(args, "_nfsu2_soft", False))
    except Exception:
        soft = False
    # Only treat as software when we intentionally chose SwiftShader ANGLE.
    # Do NOT scan for --enable-unsafe-swiftshader — that flag used to leak onto
    # the GL path and incorrectly pinned VK_ICD to SwiftShader (Fedora stutter).
    joined = " ".join(str(a) for a in args)
    if "--use-angle=swiftshader" in joined or "--use-webgpu-adapter=swiftshader" in joined:
        soft = True
    try:
        from . import bootstrap

        bootstrap.ensure_bootstrap(ADDON.getAddonInfo("path"))
        run_env = bootstrap.apply_ld_path(
            run_env,
            ADDON.getAddonInfo("path"),
            binary,
            prefer_swiftshader=soft or needs_software_gpu(),
        )
    except Exception:
        if binary:
            cdir = os.path.dirname(os.path.abspath(binary))
            prev = run_env.get("LD_LIBRARY_PATH", "")
            run_env["LD_LIBRARY_PATH"] = cdir + (":" + prev if prev else "")
    if soft or needs_software_gpu():
        icd = swiftshader_icd_path(binary)
        if icd:
            # Exclusive ICD list — host Mesa must not win over CFT SwiftShader
            run_env["VK_ICD_FILENAMES"] = icd
            run_env["VK_DRIVER_FILES"] = icd
            xbmc.log(f"[nfsu2] software GPU ICD: {icd}", xbmc.LOGINFO)
        else:
            xbmc.log(
                "[nfsu2] WARNING: vk_swiftshader_icd.json missing — CFT incomplete",
                xbmc.LOGWARNING,
            )
        # Do NOT set LIBGL_ALWAYS_SOFTWARE — it fights ANGLE SwiftShader on Chromebook
        run_env.pop("LIBGL_ALWAYS_SOFTWARE", None)
        run_env.pop("GALLIUM_DRIVER", None)
        run_env.pop("MESA_VK_DEVICE_SELECT", None)
        run_env["ANGLE_DEFAULT_PLATFORM"] = "swiftshader"
        run_env["CHROME_HEADLESS"] = "0"
    else:
        # Hardware path: pin host ICD (Intel ANV / AMD RADV / NVIDIA) when known.
        # Never leave a stale SwiftShader / RADV pin from a previous soft session.
        host_icd = preferred_host_vulkan_icd()
        if host_icd:
            run_env["VK_ICD_FILENAMES"] = host_icd
            run_env["VK_DRIVER_FILES"] = host_icd
            xbmc.log(f"[nfsu2] host Vulkan ICD: {host_icd}", xbmc.LOGINFO)
        else:
            for key in ("VK_ICD_FILENAMES", "VK_DRIVER_FILES"):
                val = (run_env.get(key) or "").lower()
                if "swiftshader" in val or "lavapipe" in val:
                    run_env.pop(key, None)
        vendor = primary_gpu_vendor()
        if vendor == "intel":
            run_env["MESA_VK_DEVICE_SELECT"] = "8086:*"
            run_env["ANGLE_DEFAULT_PLATFORM"] = "vulkan" if has_usable_vulkan() else "gl"
        elif vendor == "amd":
            run_env["MESA_VK_DEVICE_SELECT"] = "1002:*"
            run_env["ANGLE_DEFAULT_PLATFORM"] = "vulkan" if has_usable_vulkan() else "gl"
        elif vendor == "nvidia":
            run_env.pop("MESA_VK_DEVICE_SELECT", None)
            run_env["ANGLE_DEFAULT_PLATFORM"] = "vulkan" if has_usable_vulkan() else "gl"
        else:
            run_env.pop("MESA_VK_DEVICE_SELECT", None)
            if has_usable_vulkan():
                run_env.setdefault("ANGLE_DEFAULT_PLATFORM", "vulkan")
        run_env.pop("LIBGL_ALWAYS_SOFTWARE", None)
        run_env.pop("GALLIUM_DRIVER", None)
    if not run_env.get("DISPLAY") and has_x11() and os.path.isdir("/tmp/.X11-unix"):
        try:
            for name in sorted(os.listdir("/tmp/.X11-unix")):
                if name.startswith("X"):
                    run_env["DISPLAY"] = f":{name[1:]}"
                    break
        except OSError:
            pass
    # Chromebook Sommelier often has both; prefer X11 for CFT stability
    if has_wayland() and not has_x11():
        args = [a for a in args if not a.startswith("--ozone-platform=")]
        args = [args[0], "--ozone-platform=wayland"] + args[1:]
    # Hide OS pointer before kiosk paints (CSS cursor:none alone is late on Chromebook).
    try:
        run_env = apply_cursor_hide_env(run_env)
        hide_system_cursor_x11()
    except Exception as cur_exc:
        xbmc.log(f"[nfsu2] cursor hide: {cur_exc}", xbmc.LOGDEBUG)
    try:
        from . import audio as audio_mod

        run_env = audio_mod.apply_audio_env(run_env)
    except Exception as aexc:
        xbmc.log(f"[nfsu2] audio env: {aexc}", xbmc.LOGWARNING)
    # Desktop hardware: drop accidental soft pins and prefer high-performance GPU.
    if not soft and is_desktop_host() and not needs_software_gpu():
        run_env.pop("LIBGL_ALWAYS_SOFTWARE", None)
        run_env.pop("GALLIUM_DRIVER", None)
        run_env.pop("CHROME_HEADLESS", None)
        # Discourage Chrome from picking a low-power / SwiftShader adapter.
        run_env.setdefault("VK_LOADER_DRIVERS_DISABLE", "libvulkan_lvp*")
    xbmc.log(
        f"[nfsu2] start_chrome soft={soft} chromebook={is_chromebook()} "
        f"desktop={is_desktop_host()} cft={is_bundled_cft(binary)} "
        f"DISPLAY={run_env.get('DISPLAY','')} VK_ICD={run_env.get('VK_ICD_FILENAMES','')} "
        f"ANGLE={run_env.get('ANGLE_DEFAULT_PLATFORM','')} "
        f"LD={((run_env.get('LD_LIBRARY_PATH') or '')[:180])} "
        f"audio={run_env.get('NFSU2_AUDIO_BACKEND','')} sink={run_env.get('PULSE_SINK','')} "
        f"alsa={run_env.get('NFSU2_ALSA_DEVICE','')}",
        xbmc.LOGINFO,
    )
    proc = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env=run_env,
    )
    # Best-effort: raise Chrome scheduling priority vs Kodi on desktop.
    if not soft and is_desktop_host():
        try:
            os.setpriority(os.PRIO_PROCESS, proc.pid, -5)
        except Exception:
            try:
                subprocess.Popen(
                    ["renice", "-n", "-5", "-p", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass
    # Best-effort raise on X11 (wmctrl / xdotool if present)
    if has_x11():
        for helper, hargs in (
            ("wmctrl", ["-a", "Underground 2 Revived"]),
            ("xdotool", ["search", "--name", "Underground 2 Revived", "windowactivate"]),
        ):
            if shutil.which(helper):
                try:
                    subprocess.Popen(
                        [helper] + hargs,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    pass
                break
    return proc


def clear_runtime() -> None:
    root = runtime_root()
    if os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
