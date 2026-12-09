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

import array
import json
import os
import platform
import shutil
import stat
import struct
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
USER_AGENT = "plugin.program.nfsu2/1.8.4"

# PCI vendor IDs seen under /sys/class/drm/*/device/vendor
_GPU_VENDOR_AMD = "0x1002"
_GPU_VENDOR_INTEL = "0x8086"
_GPU_VENDOR_NVIDIA = "0x10de"

# Cached autodetection result for this process
_HOST_PROFILE_CACHE: Optional["HostProfile"] = None


class HostProfile:
    """
    Autodetected launch profile. Applied automatically — no manual tuning.

    Profiles:
      chromebook / soft     — SwiftShader WebGPU
      libreelec_amd         — cage + bundled RADV Vulkan
      libreelec_other       — cage; host Vulkan or GL
      intel_hd              — Gen7–9 HD/UHD: ANGLE GLES + Dawn OpenGLES compat (no soft/ANV)
      intel_iris            — Gen11+ / Iris Xe / Arc: host Vulkan WebGPU
      amd_desktop           — host RADV Vulkan
      nvidia_desktop        — host NVIDIA Vulkan
      desktop_generic       — Vulkan if ICD present else GL
    """

    __slots__ = (
        "name",
        "angle",
        "webgpu_adapter",
        "enable_vulkan",
        "prefer_system_chrome",
        "window_size",
        "render_scale",
        "quality_class",
        "gpu_vendor",
        "gpu_gen",
        "device_ids",
        "vulkan_icd",
        "os_class",
        "runtime_kind",
        "notes",
    )

    def __init__(
        self,
        name: str,
        *,
        angle: str = "vulkan",
        webgpu_adapter: str = "default",
        enable_vulkan: bool = True,
        prefer_system_chrome: bool = True,
        window_size: str = "1920,1080",
        render_scale: str = "",
        quality_class: str = "desktop",
        gpu_vendor: str = "",
        gpu_gen: str = "",
        device_ids: Optional[List[str]] = None,
        vulkan_icd: str = "",
        os_class: str = "desktop",
        runtime_kind: str = "auto",
        notes: str = "",
    ) -> None:
        self.name = name
        self.angle = angle
        self.webgpu_adapter = webgpu_adapter
        self.enable_vulkan = enable_vulkan
        self.prefer_system_chrome = prefer_system_chrome
        self.window_size = window_size
        self.render_scale = render_scale
        self.quality_class = quality_class
        self.gpu_vendor = gpu_vendor
        self.gpu_gen = gpu_gen
        self.device_ids = list(device_ids or [])
        self.vulkan_icd = vulkan_icd
        self.os_class = os_class
        self.runtime_kind = runtime_kind
        self.notes = notes

    def summary(self) -> str:
        ids = ",".join(self.device_ids) if self.device_ids else "-"
        return (
            f"name={self.name} os={self.os_class} gpu={self.gpu_vendor or '-'} "
            f"gen={self.gpu_gen or '-'} pci={ids} angle={self.angle} "
            f"webgpu={self.webgpu_adapter} vulkan={int(self.enable_vulkan)} "
            f"scale={self.render_scale or self.window_size} "
            f"chrome={self.runtime_kind} icd={self.vulkan_icd or '-'} "
            f"notes={self.notes or '-'}"
        )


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
    try:
        from . import langutil

        loading_label = langutil.overlay_i18n().get("loading") or "Loading"
        html_lang = langutil.kodi_lang_prefix() or "en"
    except Exception:
        loading_label = "Loading"
        html_lang = "en"
    loading_label = (
        loading_label.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    img = (
        f'<img id="logo" src="{logo_uri}" alt="" />'
        if logo_uri
        else '<div id="logo-fallback">Underground 2 Revived</div>'
    )
    # 16:9-safe centered loader — logo keeps aspect (object-fit:contain), never stretched.
    html = f"""<!DOCTYPE html>
<html lang="{html_lang}" style="background:#000;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0;overflow:hidden"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark only">
<meta name="theme-color" content="#000000">
<title>Underground 2 Revived</title>
<style>
html,body{{margin:0;padding:0;background:#000!important;color:#c4c4c4;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;
  overflow:hidden!important;height:100%;width:100%;overscroll-behavior:none!important;
  scrollbar-width:none!important;-ms-overflow-style:none!important;
  font-family:"Helvetica Neue",Helvetica,Arial,sans-serif}}
html::-webkit-scrollbar,body::-webkit-scrollbar,*::-webkit-scrollbar{{display:none!important;width:0!important;height:0!important}}
html,body,*,*::before,*::after{{cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important}}
#splash{{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;
  background:#000!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;overflow:hidden!important;z-index:2147483646}}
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
try{{document.documentElement.style.cssText='background:#000!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;overflow:hidden!important';}}catch(e){{}}
</script>
</head>
<body style="background:#000;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0;overflow:hidden">
<div id="splash"><div id="inner">{img}<div id="tag">nfsu2.xyz</div><div id="loading"><span>{loading_label}</span></div></div></div>
</body></html>
"""
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
    except OSError as exc:
        xbmc.log(f"[nfsu2] boot html write failed: {exc}", xbmc.LOGWARNING)
    return path


_CURSOR_NAMES = (
    "left_ptr",
    "default",
    "arrow",
    "top_left_arrow",
    "right_ptr",
    "hand",
    "hand1",
    "hand2",
    "pointer",
    "pointing_hand",
    "grab",
    "grabbing",
    "xterm",
    "ibeam",
    "text",
    "crosshair",
    "cross",
    "plus",
    "move",
    "all-scroll",
    "not-allowed",
    "no-drop",
    "wait",
    "watch",
    "progress",
    "help",
    "context-menu",
    "zoom-in",
    "zoom-out",
)


def _blank_xcursor_bytes(sizes: tuple = (16, 24, 32, 48, 64, 96)) -> bytes:
    """Xcursor file cage/wlroots will actually keep.

    A fully transparent image is discarded, and cage then paints its built-in
    arrow (`left_ptr`). One opaque pixel is enough for the theme to load and
    is not a visible pointer on a TV.
    """
    images = []
    for size in sizes:
        header = struct.pack(
            "<IIIIIIIII",
            36,
            0xFFFD0002,
            size,
            1,
            size,
            size,
            0,
            0,
            0,
        )
        pixels = bytearray(b"\x00\x00\x00\x00" * (size * size))
        # CARD32 little-endian ARGB, alpha in the top byte.
        pixels[0:4] = b"\x00\x00\x00\xff"
        images.append(header + bytes(pixels))
    ntoc = len(images)
    pos = 16 + 12 * ntoc
    toc = b""
    blob = b""
    for size, img in zip(sizes, images):
        toc += struct.pack("<III", 0xFFFD0002, size, pos)
        blob += img
        pos += len(img)
    header = struct.pack("<IIII", 0x72756358, 16, 0x00010000, ntoc)
    return header + toc + blob


def _write_cursor_theme(theme_dir: str, payload: bytes) -> None:
    cursors = os.path.join(theme_dir, "cursors")
    os.makedirs(cursors, exist_ok=True)
    # `none` included: a CSS cursor of `none` is a null Wayland surface, and
    # cage substitutes left_ptr. The named cursor has to exist and be tiny.
    names = tuple(_CURSOR_NAMES) + ("none", "invisible", "blank")
    for name in names:
        path = os.path.join(cursors, name)
        try:
            with open(path, "wb") as fh:
                fh.write(payload)
        except OSError:
            continue
    index = os.path.join(theme_dir, "index.theme")
    try:
        with open(index, "w", encoding="utf-8") as fh:
            fh.write(
                "[Icon Theme]\n"
                f"Name={os.path.basename(theme_dir)}\n"
                "Comment=Invisible kiosk cursor\n"
            )
    except OSError:
        pass


def install_blank_cursor_theme(root: str = "/tmp/nfsu2-cursors") -> str:
    """Write `nfsu2-blank` and `default` and return XCURSOR_PATH.

    No Inherits line: inheriting itself makes libxcursor reject the theme,
    and inheriting Adwaita/hicolor brings the arrow back. Cage asks for
    `left_ptr` via the theme in XCURSOR_PATH, then ~/.icons.
    """
    payload = _blank_xcursor_bytes()
    for theme_name in ("nfsu2-blank", "default"):
        _write_cursor_theme(os.path.join(root, theme_name), payload)
    # Desktop sessions must keep the user's icon theme. The appliance home
    # is only mirrored so cage still finds left_ptr if it drops XCURSOR_PATH.
    if os.path.isdir("/storage/.kodi"):
        home = os.environ.get("HOME") or "/storage"
        for base in (
            os.path.join(home, ".icons"),
            os.path.join(home, ".local", "share", "icons"),
        ):
            dest = os.path.join(base, "nfsu2-blank")
            try:
                _write_cursor_theme(dest, payload)
            except OSError:
                continue
    return root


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
    env.setdefault("XCURSOR_SIZE", "32")
    env.setdefault("XCURSOR_THEME", "nfsu2-blank")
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
    """Env tweaks so cage/wlroots and Chrome paint no visible OS pointer.

    A null CSS cursor (`cursor:none`) is a null Wayland surface. cage then
    draws its built-in left_ptr, which is why the pointer stayed on screen.
    Chrome is given a 1×1 cursor image instead, and cage is given a theme
    whose left_ptr is that same dot. Size 1 misses the theme and falls back
    to Adwaita, so the size stays 32. Hardware cursors ignore the theme.
    """
    out = dict(env or os.environ)
    try:
        path = install_blank_cursor_theme()
        extra = []
        home = out.get("HOME") or ""
        if home:
            extra.append(os.path.join(home, ".icons"))
            extra.append(os.path.join(home, ".local", "share", "icons"))
        out["XCURSOR_PATH"] = ":".join([path] + extra)
    except OSError as exc:
        xbmc.log(f"[nfsu2] blank cursor theme: {exc}", xbmc.LOGWARNING)
    out["XCURSOR_THEME"] = "nfsu2-blank"
    out["XCURSOR_SIZE"] = "32"
    out["WLR_NO_HARDWARE_CURSORS"] = "1"
    return out


def blank_drm_hw_cursor() -> None:
    """Clear a hardware cursor plane Kodi may have left on the DRM card.

    cage is started with WLR_NO_HARDWARE_CURSORS, but that does not always
    turn off a cursor plane that is already on. Failures are ignored: the
    theme and the CSS cursor still apply.
    """
    import fcntl

    getresources = 0xC04064A0
    setcursor = 0xC01C64A3
    try:
        names = sorted(os.listdir("/dev/dri"))
    except OSError:
        return
    for name in names:
        if not (name.startswith("card") and name[4:].isdigit()):
            continue
        try:
            fd = os.open(os.path.join("/dev/dri", name), os.O_RDWR | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            info = bytearray(64)
            try:
                fcntl.ioctl(fd, getresources, info, True)
            except OSError as exc:
                xbmc.log(f"[nfsu2] drm resources {name}: {exc}", xbmc.LOGDEBUG)
                continue
            count_fbs = struct.unpack_from("<I", info, 32)[0]
            count_crtcs = struct.unpack_from("<I", info, 36)[0]
            count_connectors = struct.unpack_from("<I", info, 40)[0]
            count_encoders = struct.unpack_from("<I", info, 44)[0]
            if count_crtcs <= 0 or count_crtcs > 16:
                continue
            if count_fbs > 64 or count_connectors > 64 or count_encoders > 64:
                continue
            crtcs = array.array("I", [0]) * count_crtcs
            fbs = array.array("I", [0]) * max(count_fbs, 1)
            conns = array.array("I", [0]) * max(count_connectors, 1)
            encs = array.array("I", [0]) * max(count_encoders, 1)
            packed = struct.pack(
                "<4Q8I",
                fbs.buffer_info()[0],
                crtcs.buffer_info()[0],
                conns.buffer_info()[0],
                encs.buffer_info()[0],
                count_fbs,
                count_crtcs,
                count_connectors,
                count_encoders,
                0,
                0,
                0,
                0,
            )
            buf = bytearray(packed)
            try:
                fcntl.ioctl(fd, getresources, buf, True)
            except OSError as exc:
                xbmc.log(f"[nfsu2] drm resources2 {name}: {exc}", xbmc.LOGDEBUG)
                continue
            for crtc in crtcs:
                if not crtc:
                    continue
                blob = bytearray(struct.pack("<IIiiIII", 1, int(crtc), 0, 0, 0, 0, 0))
                try:
                    fcntl.ioctl(fd, setcursor, blob, True)
                except OSError as exc:
                    xbmc.log(f"[nfsu2] drm cursor {name} crtc={crtc}: {exc}", xbmc.LOGDEBUG)
        finally:
            os.close(fd)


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


def drm_gpu_device_ids(vendor_filter: str = "") -> List[str]:
    """
    PCI device IDs from DRM cards as lowercase hex without 0x (e.g. '1912').
    vendor_filter: 'intel' | 'amd' | 'nvidia' | '' (all).
    """
    want = {
        "intel": _GPU_VENDOR_INTEL,
        "amd": _GPU_VENDOR_AMD,
        "nvidia": _GPU_VENDOR_NVIDIA,
    }.get((vendor_filter or "").lower(), "")
    out: List[str] = []
    dri = "/sys/class/drm"
    if not os.path.isdir(dri):
        return out
    try:
        names = os.listdir(dri)
    except OSError:
        return out
    for name in names:
        if not name.startswith("card") or "-" in name:
            continue
        base = os.path.join(dri, name, "device")
        vpath = os.path.join(base, "vendor")
        dpath = os.path.join(base, "device")
        if not os.path.isfile(vpath) or not os.path.isfile(dpath):
            continue
        try:
            with open(vpath, "r", encoding="utf-8", errors="replace") as fh:
                vend = fh.read().strip().lower()
            with open(dpath, "r", encoding="utf-8", errors="replace") as fh:
                dev = fh.read().strip().lower()
        except OSError:
            continue
        if not vend.startswith("0x"):
            vend = "0x" + vend
        if want and vend != want:
            continue
        if not dev.startswith("0x"):
            dev = "0x" + dev
        hex_id = dev[2:]
        if hex_id and hex_id not in out:
            out.append(hex_id)
    return out


def _intel_name_hint() -> str:
    """Best-effort product/GL name blob for Iris Xe vs HD classification."""
    chunks: List[str] = []
    for path in (
        "/sys/class/dmi/id/product_name",
        "/sys/class/dmi/id/board_name",
        "/proc/driver/i915/gpu_info",
    ):
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    chunks.append(fh.read())
            except OSError:
                pass
    dri = "/sys/class/drm"
    if os.path.isdir(dri):
        try:
            for name in os.listdir(dri):
                if not name.startswith("card") or "-" in name:
                    continue
                for rel in ("device/uevent", "device/label", "device/device/uevent"):
                    path = os.path.join(dri, name, rel)
                    if os.path.isfile(path):
                        try:
                            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                                chunks.append(fh.read())
                        except OSError:
                            pass
        except OSError:
            pass
    if shutil.which("lspci"):
        try:
            proc = subprocess.run(
                ["lspci", "-nn"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            text = (proc.stdout or b"").decode("utf-8", errors="replace")
            for line in text.splitlines():
                low = line.lower()
                if "vga" in low or "display" in low or "3d" in low:
                    if "8086" in low or "intel" in low:
                        chunks.append(line)
        except Exception:
            pass
    return " ".join(chunks).lower()


def classify_intel_generation(device_ids: Optional[List[str]] = None) -> Tuple[str, str]:
    """
    Classify Intel iGPU generation for WebGPU path selection.

    Returns (class, gen_label):
      class: 'hd' (Gen7–9 Dawn/ANV-weak) | 'iris' (Gen11+) | 'arc' | 'unknown'
    """
    ids = device_ids if device_ids is not None else drm_gpu_device_ids("intel")
    hint = _intel_name_hint()
    if any(s in hint for s in ("iris xe", "xe graphics", "xe-lp", " arc ", "alchemist", "battlemage")):
        if "arc" in hint or "alchemist" in hint or "battlemage" in hint:
            return "arc", "arc"
        return "iris", "gen12+"
    if "iris" in hint and "xe" not in hint and not ids:
        return "iris", "iris"
    if ("hd graphics" in hint or "uhd graphics" in hint) and not any(
        s in hint for s in ("iris xe", "xe graphics", "arc")
    ):
        # Name says HD/UHD — still confirm with PCI when possible
        pass

    def _parse(hex_id: str) -> int:
        try:
            return int(hex_id, 16)
        except ValueError:
            return -1

    parsed = [_parse(x) for x in ids]
    parsed = [p for p in parsed if p >= 0]
    if not parsed:
        # No PCI ids (container): treat classic HD/UHD name as weak
        if "hd graphics" in hint or "uhd graphics" in hint:
            return "hd", "hd-name"
        if "iris" in hint:
            return "iris", "iris-name"
        return "unknown", "unknown"

    for did in parsed:
        # Arc Alchemist / Battlemage discrete
        if 0x56A0 <= did <= 0x56FF or 0xE200 <= did <= 0xE2FF:
            return "arc", "arc"
        # Gen12+ integrated (Tiger Lake, ADL, RPL, MTL, …) and DG1
        if (
            0x9A40 <= did <= 0x9AFF  # Tiger Lake
            or 0x4C80 <= did <= 0x4C8F  # Rocket Lake
            or 0x4905 <= did <= 0x4908  # DG1
            or 0x46A0 <= did <= 0x46FF  # Alder Lake
            or 0xA780 <= did <= 0xA78F  # Raptor Lake
            or 0xA720 <= did <= 0xA7AF
            or 0x7D40 <= did <= 0x7DFF  # Meteor / Arrow Lake
            or 0xB080 <= did <= 0xB0FF
            or 0x64A0 <= did <= 0x64AF  # Lunar Lake-ish
        ):
            return "iris", "gen12+"
        # Gen11 Ice Lake — usable Vulkan WebGPU
        if 0x8A50 <= did <= 0x8A5F:
            return "iris", "gen11"
        # Gen9 / Gen9.5 HD+UHD (Skylake → Comet Lake) — Dawn Vulkan/ANV often unusable
        if (
            0x1902 <= did <= 0x193B  # Skylake
            or 0x5902 <= did <= 0x593B  # Kaby
            or 0x5916 <= did <= 0x5917
            or 0x8740 <= did <= 0x87FF  # Amber / Whiskey LP
            or 0x3E90 <= did <= 0x3EA9  # Coffee Lake UHD
            or 0x9B21 <= did <= 0x9BFF  # Comet Lake
            or 0x5A84 <= did <= 0x5A85  # Apollo / Gemini LP
            or 0x3184 <= did <= 0x3186
            or 0x3EA0 <= did <= 0x3EA5
        ):
            return "hd", "gen9"
        # Gen8 Broadwell
        if 0x1602 <= did <= 0x163D:
            return "hd", "gen8"
        # Gen7 Haswell / Ivy Bridge
        if (
            0x0102 <= did <= 0x0166
            or 0x0402 <= did <= 0x0D2E
            or 0x0A06 <= did <= 0x0A2E
            or 0x0C02 <= did <= 0x0C26
            or 0x0D02 <= did <= 0x0D26
            or 0x0F31 <= did <= 0x0F33
        ):
            return "hd", "gen7"

    # Fallback: Intel present but ID not in tables — prefer iris if "xe" else hd
    if "xe" in hint or "iris" in hint:
        return "iris", "intel-misc"
    return "hd", "intel-legacy"


def is_intel_hd_class() -> bool:
    """True for Intel HD/UHD Gen7–9 where Dawn Vulkan via ANV is typically broken/slow."""
    if primary_gpu_vendor() != "intel":
        return False
    cls, _gen = classify_intel_generation()
    return cls == "hd"


def detect_host_profile(*, refresh: bool = False) -> HostProfile:
    """
    Autodetect OS + GPU and pick browser/ANGLE/WebGPU settings.
    Result is cached per process; write via log_host_profile() into engine.log.
    """
    global _HOST_PROFILE_CACHE
    if _HOST_PROFILE_CACHE is not None and not refresh:
        return _HOST_PROFILE_CACHE

    vendor = primary_gpu_vendor()
    intel_ids = drm_gpu_device_ids("intel") if vendor == "intel" else []
    all_ids = drm_gpu_device_ids()
    intel_cls, intel_gen = ("", "")
    if vendor == "intel":
        intel_cls, intel_gen = classify_intel_generation(intel_ids)

    host_icd = ""
    try:
        host_icd = preferred_host_vulkan_icd() or ""
    except Exception:
        host_icd = ""
    has_vk = False
    try:
        has_vk = has_usable_vulkan()
    except Exception:
        has_vk = bool(host_icd)

    appliance = False
    gbm = False
    desktop = False
    chromebook = False
    try:
        appliance = is_appliance_os()
        gbm = is_gbm_only()
        desktop = is_desktop_host()
        chromebook = is_chromebook()
    except Exception:
        desktop = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

    # Explicit addon override still honored later in preferred_angle(); profile is the auto baseline.
    if chromebook or (desktop and not has_drm_gpu()):
        profile = HostProfile(
            "chromebook" if chromebook else "soft",
            angle="swiftshader",
            webgpu_adapter="swiftshader",
            enable_vulkan=False,
            prefer_system_chrome=False,
            window_size="960,540",
            render_scale="960x540",
            quality_class="potato" if chromebook else "soft",
            gpu_vendor=vendor or "none",
            gpu_gen=intel_gen or "soft",
            device_ids=all_ids,
            vulkan_icd="",
            os_class="chromebook" if chromebook else "soft",
            runtime_kind="cft",
            notes="software-webgpu",
        )
    elif appliance or gbm:
        if vendor == "amd" or (not vendor and should_use_bundled_radv()):
            profile = HostProfile(
                "libreelec_amd",
                angle="vulkan",
                webgpu_adapter="default",
                enable_vulkan=True,
                prefer_system_chrome=False,
                window_size="1920,1080",
                quality_class="desktop",
                gpu_vendor=vendor or "amd",
                gpu_gen="radv",
                device_ids=all_ids,
                vulkan_icd=host_icd,
                os_class="libreelec",
                runtime_kind="cft",
                notes="cage-radv",
            )
        elif vendor == "intel" and intel_cls == "hd":
            profile = HostProfile(
                "libreelec_intel_hd",
                angle="gl",
                webgpu_adapter="opengles",
                enable_vulkan=False,
                prefer_system_chrome=False,
                window_size="1280,720",
                render_scale="1280x720",
                quality_class="intel_hd",
                gpu_vendor="intel",
                gpu_gen=intel_gen or "hd",
                device_ids=intel_ids or all_ids,
                vulkan_icd="",
                os_class="libreelec",
                runtime_kind="cft",
                notes="cage-force-hw-angle-opengles",
            )
        else:
            use_vk = has_vk and not (vendor == "intel" and intel_cls == "hd")
            profile = HostProfile(
                "libreelec_other",
                angle="vulkan" if use_vk else "gl",
                webgpu_adapter="default" if use_vk else "opengles",
                enable_vulkan=use_vk,
                prefer_system_chrome=False,
                window_size="1920,1080",
                quality_class="desktop",
                gpu_vendor=vendor or "unknown",
                gpu_gen=intel_gen or vendor or "unknown",
                device_ids=all_ids,
                vulkan_icd=host_icd if use_vk else "",
                os_class="libreelec",
                runtime_kind="cft",
                notes="cage-host-gpu",
            )
    elif vendor == "intel" and intel_cls == "hd":
        # Fedora/desktop Intel HD Gen7–9: Dawn Vulkan/ANV stutters; soft ANGLE/SwiftShader
        # is unplayable. Force ANGLE (host Mesa) + Dawn OpenGLES compat (hardware only).
        # Native --use-gl=egl cannot expose Dawn OpenGLES — Chromium requires ANGLE.
        profile = HostProfile(
            "intel_hd",
            angle="gl",
            webgpu_adapter="opengles",
            enable_vulkan=False,
            prefer_system_chrome=True,
            window_size="1280,720",
            render_scale="1280x720",
            quality_class="intel_hd",
            gpu_vendor="intel",
            gpu_gen=intel_gen or "hd",
            device_ids=intel_ids or all_ids,
            vulkan_icd="",
            os_class="desktop",
            runtime_kind="system-preferred",
            notes="force-hw-angle-opengles",
        )
    elif vendor == "intel":
        use_vk = has_vk
        profile = HostProfile(
            "intel_iris" if intel_cls in ("iris", "arc") else "intel_desktop",
            angle="vulkan" if use_vk else "gl",
            webgpu_adapter="default" if use_vk else "opengles",
            enable_vulkan=use_vk,
            prefer_system_chrome=True,
            window_size="1920,1080",
            quality_class="desktop",
            gpu_vendor="intel",
            gpu_gen=intel_gen or intel_cls or "intel",
            device_ids=intel_ids or all_ids,
            vulkan_icd=host_icd if use_vk else "",
            os_class="desktop",
            runtime_kind="system-preferred",
            notes="host-vulkan" if use_vk else "gl-fallback",
        )
    elif vendor == "amd":
        profile = HostProfile(
            "amd_desktop",
            angle="vulkan" if has_vk else "gl",
            webgpu_adapter="default" if has_vk else "opengles",
            enable_vulkan=has_vk,
            prefer_system_chrome=True,
            window_size="1920,1080",
            quality_class="desktop",
            gpu_vendor="amd",
            gpu_gen="radv" if has_vk else "gl",
            device_ids=all_ids,
            vulkan_icd=host_icd if has_vk else "",
            os_class="desktop",
            runtime_kind="system-preferred",
            notes="host-radv" if has_vk else "gl-fallback",
        )
    elif vendor == "nvidia":
        profile = HostProfile(
            "nvidia_desktop",
            angle="vulkan" if has_vk else "gl",
            webgpu_adapter="default" if has_vk else "opengles",
            enable_vulkan=has_vk,
            prefer_system_chrome=True,
            window_size="1920,1080",
            quality_class="desktop",
            gpu_vendor="nvidia",
            gpu_gen="nvidia",
            device_ids=all_ids,
            vulkan_icd=host_icd if has_vk else "",
            os_class="desktop",
            runtime_kind="system-preferred",
            notes="host-nvidia" if has_vk else "gl-fallback",
        )
    else:
        use_vk = has_vk
        profile = HostProfile(
            "desktop_generic",
            angle="vulkan" if use_vk else "gl",
            webgpu_adapter="default" if use_vk else "opengles",
            enable_vulkan=use_vk,
            prefer_system_chrome=bool(desktop and has_drm_gpu()),
            window_size="1920,1080",
            quality_class="desktop",
            gpu_vendor=vendor or "unknown",
            gpu_gen="unknown",
            device_ids=all_ids,
            vulkan_icd=host_icd if use_vk else "",
            os_class="desktop" if desktop else "unknown",
            runtime_kind="system-preferred" if desktop else "cft",
            notes="generic",
        )

    _HOST_PROFILE_CACHE = profile
    return profile


def log_host_profile(profile: Optional[HostProfile] = None) -> HostProfile:
    """Log autodetection to Kodi log + engine/engine.log."""
    prof = profile or detect_host_profile()
    line = f"[nfsu2] host_profile {prof.summary()}"
    try:
        xbmc.log(line, xbmc.LOGINFO)
    except Exception:
        print(line, flush=True)
    try:
        from . import engine as engine_mod

        path = engine_mod.engine_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    return prof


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
    """vulkan | gl | swiftshader — autodetection unless settings override.

    Auto uses detect_host_profile(): Intel HD Gen7–9 → gl + ANGLE GLES +
    Dawn OpenGLES (no Dawn/ANV Vulkan, no SwiftShader); Iris/AMD/NVIDIA with
    ICD → vulkan; Chromebook → swiftshader.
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
        # Desktop DRM / Intel HD: refuse soft override — force hardware GL.
        try:
            if is_desktop_hardware_host() or is_intel_hd_class():
                return "gl"
        except Exception:
            pass
        return "swiftshader"
    if pref == "vulkan":
        # Honor explicit vulkan only when the host profile says Vulkan is safe.
        # On Intel HD, ignore the override — ANV Dawn is the broken path.
        try:
            prof = detect_host_profile()
            if prof.name in ("intel_hd", "libreelec_intel_hd") or not prof.enable_vulkan:
                return "gl"
        except Exception:
            if is_intel_hd_class():
                return "gl"
        return "vulkan"
    # auto → host profile
    try:
        return detect_host_profile().angle
    except Exception:
        if has_usable_vulkan() and not is_intel_hd_class():
            return "vulkan"
        return "gl"


def is_desktop_hardware_host() -> bool:
    """True for Fedora/desktop DRM hosts that must never take a soft GPU path."""
    try:
        return (
            is_desktop_host()
            and not is_chromebook()
            and not needs_software_gpu()
            and not is_appliance_os()
            and not is_gbm_only()
            and has_drm_gpu()
        )
    except Exception:
        return False


def hardware_gl_modes(*, intel_hd: bool = False) -> List[str]:
    """
    Ordered GL backends for forced hardware acceleration.

    Intel HD + Dawn ``--use-webgpu-adapter=opengles`` **requires ANGLE**
    (Chromium ``CanProbeDawnOpenGLES`` only returns true for
    ``kGLImplementationEGLANGLE``). Native ``--use-gl=egl`` / ``desktop``
    never exposes a web-facing OpenGLES WebGPU adapter — v1.7.48 hit that.
    Never SwiftShader.
    """
    if intel_hd:
        # angle-gles first (Dawn OpenGLES), then ANGLE-GL, then desktop GLX.
        return ["angle-gles", "angle-gl", "desktop"]
    return ["angle-gl", "egl"]


def apply_gl_mode_flags(flags: List[str], gl_mode: str) -> List[str]:
    """Replace --use-gl / --use-angle with a hardware GL mode (never soft)."""
    mode = (gl_mode or "egl").strip().lower() or "egl"
    if mode in ("soft", "software", "swiftshader", "vesa"):
        mode = "angle-gles"
    out = [
        a
        for a in flags
        if not (
            a.startswith("--use-gl=")
            or a.startswith("--use-angle=")
            or a == "--enable-unsafe-swiftshader"
        )
    ]
    if mode == "desktop":
        out.extend(["--use-gl=desktop"])
    elif mode in ("angle-gles", "angle_gles", "gles"):
        # ANGLE GLES → required for Dawn OpenGLES WebGPU on Linux.
        out.extend(["--use-gl=angle", "--use-angle=gles"])
    elif mode in ("angle-gl", "angle_gl", "gl"):
        # Hardware ANGLE wrapping host Mesa GL — still not SwiftShader.
        out.extend(["--use-gl=angle", "--use-angle=gl"])
    else:
        # Native Mesa EGL — fine for compositing, but Dawn OpenGLES will not attach.
        out.extend(["--use-gl=egl"])
    return out


def forced_hardware_gpu_flags() -> List[str]:
    """Hard-require GPU process / hardware compositing — never software raster."""
    return [
        "--enable-gpu",
        "--enable-gpu-rasterization",
        "--enable-zero-copy",
        "--ignore-gpu-blocklist",
        "--disable-software-rasterizer",
        "--enable-native-gpu-memory-buffers",
        "--enable-accelerated-2d-canvas",
        "--enable-accelerated-video-decode",
        "--disable-gpu-driver-bug-workarounds",
    ]


def strip_software_gpu_flags(args: List[str]) -> List[str]:
    """Remove SwiftShader / disable-gpu / software pins from a Chrome argv."""
    banned_exact = {
        "--disable-gpu",
        "--disable-gpu-compositing",
        "--disable-gpu-rasterization",
        "--disable-accelerated-2d-canvas",
        "--disable-accelerated-video-decode",
        "--disable-zero-copy",
        "--enable-unsafe-swiftshader",
        "--use-gl=swiftshader",
        "--use-gl=swiftshader-webgl",
        "--use-angle=swiftshader",
        "--use-angle=swiftshader-webgl",
        "--use-webgpu-adapter=swiftshader",
        "--use-vulkan=swiftshader",
    }
    out = []
    for a in args:
        if a in banned_exact:
            continue
        low = a.lower()
        if "swiftshader" in low:
            continue
        if a.startswith("--use-webgpu-adapter=") and "swift" in low:
            continue
        out.append(a)
    return out


def webgpu_force_flags(angle_backend: str, *, gl_mode: str = "") -> List[str]:
    """
    Enable WebGPU for the autodetected (or requested) path.

    - Desktop / Intel HD: forced hardware GPU flags + ANGLE GLES (Dawn OpenGLES).
      Never SwiftShader / software raster. WebGPU stays on a hardware adapter.
    - Capable desktop GPUs: default Dawn adapter + native Vulkan when profile allows.
    - SwiftShader: Chromebook / no-GPU only.
    """
    backend = (angle_backend or "vulkan").strip().lower() or "vulkan"
    if backend in ("soft", "software", "vesa"):
        backend = "swiftshader"
    if backend == "opengl":
        backend = "gl"

    prof: Optional[HostProfile] = None
    try:
        prof = detect_host_profile()
    except Exception:
        prof = None

    intel_hd = bool(prof and prof.name in ("intel_hd", "libreelec_intel_hd"))
    if not intel_hd:
        try:
            intel_hd = is_intel_hd_class() and backend != "swiftshader"
        except Exception:
            intel_hd = False

    # Desktop DRM hosts never accept a soft WebGPU adapter — abort soft silently.
    desktop_hw = False
    try:
        desktop_hw = is_desktop_hardware_host() and backend != "swiftshader"
    except Exception:
        desktop_hw = False
    if desktop_hw and backend == "swiftshader":
        backend = "gl"

    adapter = "default"
    enable_vk = False
    if backend == "swiftshader" and not desktop_hw and not intel_hd:
        adapter = "swiftshader"
        enable_vk = True  # SwiftShader Vulkan ICD
    elif intel_hd or (prof and not prof.enable_vulkan and backend == "gl"):
        adapter = (prof.webgpu_adapter if prof and prof.webgpu_adapter else "opengles")
        if adapter in ("", "default", "swiftshader"):
            adapter = "opengles"
        enable_vk = False
    elif backend == "gl":
        adapter = (prof.webgpu_adapter if prof and prof.webgpu_adapter else "opengles")
        if adapter == "swiftshader":
            adapter = "opengles"
        enable_vk = False
    else:
        adapter = (prof.webgpu_adapter if prof and prof.webgpu_adapter else "default")
        if desktop_hw and adapter == "swiftshader":
            adapter = "default"
        enable_vk = bool(prof.enable_vulkan) if prof else has_usable_vulkan()

    mode = (gl_mode or "").strip().lower()
    force_gl = intel_hd or backend == "gl" or not enable_vk
    if not mode:
        if intel_hd:
            # Dawn OpenGLES only probes under ANGLE (not native --use-gl=egl).
            mode = "angle-gles"
        elif force_gl and desktop_hw:
            mode = "angle-gl"
        elif backend == "gl":
            mode = "angle-gl"

    if intel_hd or desktop_hw:
        flags = [
            "--enable-unsafe-webgpu",
            "--enable-webgpu-developer-features",
            f"--use-webgpu-adapter={adapter}",
        ]
        flags.extend(forced_hardware_gpu_flags())
        if force_gl:
            flags.append("--disable-vulkan")
            flags = apply_gl_mode_flags(
                flags, mode or ("angle-gles" if intel_hd else "angle-gl")
            )
        elif enable_vk and adapter == "default":
            flags.extend(["--enable-vulkan", "--use-vulkan=native"])
        return strip_software_gpu_flags(flags)

    flags = [
        "--enable-unsafe-webgpu",
        "--enable-webgpu-developer-features",
        "--enable-dawn-features=allow_unsafe_apis",
        "--disable-dawn-features=use_dxc",
        "--ignore-gpu-blocklist",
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
                "--disable-gpu-driver-bug-workarounds",
            ]
        )
    elif backend == "gl" or not enable_vk:
        flags.extend(
            [
                f"--use-webgpu-adapter={adapter}",
                "--disable-vulkan",
                "--disable-software-rasterizer",
            ]
        )
        flags = apply_gl_mode_flags(flags, mode or "angle-gl")
    else:
        flags.extend(
            [
                "--use-webgpu-adapter=default",
                "--enable-vulkan",
                "--use-vulkan=native",
                "--disable-software-rasterizer",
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
    Prefer validated system Chrome/Chromium when the host profile says so
    (desktop Intel/AMD/NVIDIA). Explicit setting overrides.
    """
    val = ADDON.getSetting("runtime_allow_system")
    if val != "":
        return val.lower() in ("true", "1", "yes")
    try:
        return bool(detect_host_profile().prefer_system_chrome)
    except Exception:
        pass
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
    gl_mode: str = "",
) -> list:
    """
    LibreELEC cage = Wayland compositor (Vulkan/RADV).

    Desktop Dell Chromebook / weak GPU: angle='swiftshader' forces software
    Vulkan ICD bundled with Chrome for Testing (VESA-like fallback) so WebGPU
    can still start without discrete GPU.

    Desktop DRM / Intel HD: forced hardware ANGLE GLES
    (gl_mode=angle-gles|angle-gl|desktop) so Dawn OpenGLES can attach.
    Soft ANGLE / SwiftShader are never selected on those hosts.
    """
    ensure_chrome_gpu_prefs()
    # Always keep SwiftShader libs on disk (Chromebook / soft fallback).
    restore_chrome_swiftshader(os.path.dirname(os.path.abspath(binary)))

    try:
        host_prof = detect_host_profile()
        log_host_profile(host_prof)
    except Exception:
        host_prof = None

    wayland = ozone == "wayland"
    linux = host_os() == "linux"
    angle_backend = (angle or "vulkan").strip().lower() or "vulkan"
    if angle_backend in ("soft", "software", "vesa"):
        angle_backend = "swiftshader"
    # Autodetect wins for Intel HD even if a stale caller passed vulkan.
    if host_prof and host_prof.name in ("intel_hd", "libreelec_intel_hd"):
        if angle_backend == "vulkan":
            angle_backend = "gl"
    intel_hd = bool(
        host_prof and host_prof.name in ("intel_hd", "libreelec_intel_hd")
    ) or (angle_backend != "swiftshader" and is_intel_hd_class())
    desktop_hw = is_desktop_hardware_host()
    # Desktop DRM / Intel HD: never honor soft ANGLE — force GL hardware path.
    if (desktop_hw or intel_hd) and angle_backend == "swiftshader":
        angle_backend = "gl"
    use_soft = angle_backend == "swiftshader" and not desktop_hw and not intel_hd
    use_vk = angle_backend == "vulkan" and not (
        host_prof and not host_prof.enable_vulkan
    ) and not intel_hd
    use_gl = angle_backend in ("gl", "opengl") or (
        host_prof is not None and host_prof.angle == "gl" and not use_soft
    ) or intel_hd
    if use_gl:
        angle_backend = "gl"
        use_vk = False
    # Prefer Vulkan on capable GPUs; soft = SwiftShader WebGPU path only.
    # Soft/Chromebook: skip CanvasOopRasterization / RawDraw — they burn CPU.
    # IMPORTANT: do NOT fold needs_software_gpu() into soft_or_weak when the
    # caller already chose vulkan/gl — a flaky DRM probe used to disable GPU
    # rasterization on Fedora desktops.
    soft_or_weak = use_soft or (is_chromebook() and not desktop_hw)
    # Resolved GL mode for hardware GL hosts (autodetect applies egl by default).
    # Vulkan desktop keeps Chrome's native GL/Vulkan pairing — do not force EGL.
    resolved_gl = (gl_mode or "").strip().lower()
    if not resolved_gl:
        if intel_hd or use_gl or (desktop_hw and not use_vk):
            resolved_gl = hardware_gl_modes(intel_hd=intel_hd)[0]
        else:
            resolved_gl = ""
    # Hardware GL / Intel HD: do NOT enable UnsafeSwiftShader or Vulkan features.
    # WebGPUCompatibilityMode: Dawn OpenGLES adapters are Compat-only; without
    # this + featureLevel:'compatibility' requestAdapter() stays null.
    if desktop_hw or intel_hd:
        gpu_features = "WebGPU,WebGPUService"
        if intel_hd or (use_gl and not use_vk):
            gpu_features += ",WebGPUCompatibilityMode"
        if use_vk and not intel_hd and has_usable_vulkan():
            gpu_features += ",Vulkan"
    else:
        gpu_features = ",".join(
            (
                [
                    "Vulkan",
                    "DefaultANGLEVulkan",
                    "VulkanFromANGLE",
                ]
                if use_vk and not intel_hd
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
            # RawDraw only on LibreELEC cage — never desktop / Intel HD
            + (
                ["RawDraw"]
                if (
                    linux
                    and not wayland
                    and not soft_or_weak
                    and not desktop_hw
                    and not intel_hd
                )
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
        # LibreELEC has no chrome-sandbox helper. Keep AudioServiceOutOfProcess
        # enabled so audio is not mixed on the GPU thread (crackle).
        "AudioServiceSandbox",
    ]
    if intel_hd or (use_gl and not use_vk and not use_soft):
        # Single --disable-features list — never add a second flag that overrides UI disables.
        disable_ui_parts.extend(
            ["Vulkan", "DefaultANGLEVulkan", "VulkanFromANGLE"]
        )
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
        "--hide-scrollbars",
    ]
    if intel_hd or desktop_hw:
        # Forced hardware path: always require GPU process / HW compositing.
        args.append("--disable-gpu-sandbox")
        for flag in forced_hardware_gpu_flags():
            if flag not in args:
                args.append(flag)
        if resolved_gl:
            args = apply_gl_mode_flags(args, resolved_gl)
    else:
        args.extend(
            [
                "--disable-gpu-sandbox",
                "--use-gl=angle",
                f"--use-angle={'swiftshader' if use_soft else angle_backend}",
            ]
        )
    # WebGPU enable flags (Vulkan / GL OpenGLES / SwiftShader) — never omit.
    for flag in webgpu_force_flags(angle_backend, gl_mode=resolved_gl):
        key = flag.split("=", 1)[0]
        if flag in args:
            continue
        if any(a == key or a.startswith(key + "=") for a in args):
            # Prefer later HW gl_mode / adapter from force flags when keys collide.
            if key in ("--use-gl", "--use-angle", "--use-webgpu-adapter"):
                args = [a for a in args if not (a == key or a.startswith(key + "="))]
                args.append(flag)
            continue
        # Strip conflicting vulkan enables when Intel HD / GL profile wins.
        if intel_hd or not use_vk:
            if key in ("--enable-vulkan", "--use-vulkan") or flag.startswith("--use-vulkan="):
                continue
        args.append(flag)
    if intel_hd or desktop_hw or not use_vk:
        args = [
            a
            for a in args
            if a
            not in (
                "--enable-vulkan",
                "--use-vulkan=native",
                "--use-vulkan=swiftshader",
            )
            and not a.startswith("--use-vulkan=")
        ]
        # Ensure disable-vulkan present once on GL / Intel HD
        if "--disable-vulkan" not in args and not use_soft and (intel_hd or use_gl or not use_vk):
            args.append("--disable-vulkan")
    if desktop_hw or intel_hd:
        args = strip_software_gpu_flags(args)
        # Re-apply chosen hardware GL mode after strip / merges (GL path only).
        if resolved_gl:
            args = apply_gl_mode_flags(args, resolved_gl)
        for flag in forced_hardware_gpu_flags():
            if flag not in args:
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
        for flag in (
            "--enable-gpu-rasterization",
            "--enable-zero-copy",
            "--enable-accelerated-2d-canvas",
            "--enable-accelerated-video-decode",
            "--disable-software-rasterizer",
        ):
            if flag not in args:
                args.append(flag)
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
    # Stash soft / intel_hd / gl_mode for start_chrome env + launcher retry
    try:
        args._nfsu2_soft = use_soft  # type: ignore[attr-defined]
        args._nfsu2_intel_hd = bool(intel_hd)  # type: ignore[attr-defined]
        args._nfsu2_desktop_hw = bool(desktop_hw or intel_hd)  # type: ignore[attr-defined]
        args._nfsu2_gl_mode = resolved_gl or ""  # type: ignore[attr-defined]
        args._nfsu2_profile = getattr(host_prof, "name", "") if host_prof else ""  # type: ignore[attr-defined]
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
        # Intel HD: 1280×720 last-resort scale from autodetection profile.
        soft_scale = (ADDON.getSetting("soft_render_scale") or "960x540").strip().lower()
        soft_map = {
            "800x450": "800,450",
            "960x540": "960,540",
            "1024x576": "1024,576",
            "1280x720": "1280,720",
        }
        if soft_or_weak:
            win = soft_map.get(soft_scale, "960,540")
        elif intel_hd and host_prof and host_prof.window_size:
            win = host_prof.window_size
        elif host_prof and host_prof.window_size:
            win = host_prof.window_size
        else:
            win = "1920,1080"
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
        if not soft_or_weak and not intel_hd:
            args.append("--start-maximized")
        elif soft_or_weak:
            extra_dis = (
                "CalculateNativeWinOcclusion,IntensiveWakeUpThrottling,"
                "BackForwardCache,MediaRouter,"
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
    intel_hd = False
    try:
        soft = bool(getattr(args, "_nfsu2_soft", False))
        intel_hd = bool(getattr(args, "_nfsu2_intel_hd", False))
    except Exception:
        soft = False
        intel_hd = False
    # Only treat as software when we intentionally chose SwiftShader ANGLE.
    # Do NOT scan for --enable-unsafe-swiftshader — that flag used to leak onto
    # the GL path and incorrectly pinned VK_ICD to SwiftShader.
    joined = " ".join(str(a) for a in args)
    if "--use-angle=swiftshader" in joined or "--use-webgpu-adapter=swiftshader" in joined:
        soft = True
    if not intel_hd:
        try:
            intel_hd = is_intel_hd_class() and not soft
        except Exception:
            intel_hd = False
    try:
        host_prof = detect_host_profile()
    except Exception:
        host_prof = None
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
    elif intel_hd or (host_prof and not host_prof.enable_vulkan):
        # Intel HD / GL profile: host Mesa via ANGLE — never pin ANV or soft ICD.
        for key in ("VK_ICD_FILENAMES", "VK_DRIVER_FILES", "MESA_VK_DEVICE_SELECT"):
            run_env.pop(key, None)
        gl_mode = ""
        try:
            gl_mode = str(getattr(args, "_nfsu2_gl_mode", "") or "")
        except Exception:
            gl_mode = ""
        if gl_mode in ("angle-gles", "angle_gles", "gles"):
            run_env["ANGLE_DEFAULT_PLATFORM"] = "gles"
        elif gl_mode in ("angle-gl", "angle_gl", "gl"):
            run_env["ANGLE_DEFAULT_PLATFORM"] = "gl"
        else:
            # Prefer GLES so Dawn OpenGLES can attach if Chrome falls back to ANGLE.
            run_env.setdefault("ANGLE_DEFAULT_PLATFORM", "gles")
        run_env.pop("LIBGL_ALWAYS_SOFTWARE", None)
        run_env.pop("GALLIUM_DRIVER", None)
        run_env.pop("CHROME_HEADLESS", None)
        # Prefer host Mesa vendor libs over any shim.
        run_env.setdefault("__GLX_VENDOR_LIBRARY_NAME", "mesa")
        run_env.setdefault("VK_LOADER_DRIVERS_DISABLE", "libvulkan_lvp*")
        xbmc.log(
            f"[nfsu2] forced HW GPU path profile={getattr(host_prof,'name', 'intel_hd')} "
            f"gl_mode={gl_mode or 'angle-gles'}",
            xbmc.LOGINFO,
        )
    else:
        # Hardware Vulkan path: pin host ICD (Iris ANV / AMD RADV / NVIDIA).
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
        run_env.pop("CHROME_HEADLESS", None)
        if is_desktop_hardware_host():
            run_env.setdefault("__GLX_VENDOR_LIBRARY_NAME", "mesa")
            run_env.setdefault("VK_LOADER_DRIVERS_DISABLE", "libvulkan_lvp*")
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
    # Hide OS pointer before kiosk paints (page CSS alone is late on cage / Chromebook).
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
        if not intel_hd:
            # Discourage Chrome from picking lavapipe when Vulkan is intended.
            run_env.setdefault("VK_LOADER_DRIVERS_DISABLE", "libvulkan_lvp*")
        else:
            # Intel HD GL path — hide lavapipe AND avoid ANV selection pressure.
            run_env.setdefault("VK_LOADER_DRIVERS_DISABLE", "libvulkan_lvp*")
    xbmc.log(
        f"[nfsu2] start_chrome soft={soft} intel_hd={intel_hd} "
        f"profile={getattr(host_prof,'name','-')} chromebook={is_chromebook()} "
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
