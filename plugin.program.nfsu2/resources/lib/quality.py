# -*- coding: utf-8 -*-
"""
Auto quality profiler — pick playable baseline for Chromebook / SwiftShader / weak GPU.

Persists chosen profile in addon settings. Never enables snow or other cosmetics
unless the user explicitly set them in the plugin menu.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import xbmc
import xbmcaddon

ADDON = xbmcaddon.Addon()

# User-facing profile ids (Runtime menu cycle)
PROFILE_IDS = ["auto", "desktop", "intel_hd", "soft", "potato"]

# Baseline graphics / A-V keys applied for soft devices (plugin overlay → site ini).
# snow is ALWAYS off here — user must opt in via Grafika.
_SOFT_BASE: Dict[str, str] = {
    "fps": "24",
    "resolution": "960x540",
    "native_resolution": "off",
    "fullscreen": "on",
    "sun_shadows": "off",
    "fsaa": "off",
    "anisotropic": "off",
    "hq_vinyls": "off",
    "snow": "off",
    "max_pixels": "0.6",
    "road_textures": "off",
    "ui_textures": "original",
    "fov_scale": "1",
}

_POTATO_BASE: Dict[str, str] = {
    **_SOFT_BASE,
    "fps": "20",
    "resolution": "800x450",
    "max_pixels": "0.45",
    "pixelated_textures": "on",
    "other_headlights": "off",
}

# Intel HD Gen7–9 — last-resort 720p scale; ANGLE GLES + Dawn OpenGLES (not SwiftShader).
_INTEL_HD_BASE: Dict[str, str] = {
    "fps": "30",
    "resolution": "1280x720",
    "native_resolution": "off",
    "fullscreen": "on",
    "sun_shadows": "off",
    "fsaa": "off",
    "anisotropic": "off",
    "hq_vinyls": "off",
    "snow": "off",
    "max_pixels": "0.75",
    "road_textures": "off",
    "ui_textures": "original",
    "fov_scale": "1",
}

_DESKTOP_SAFE: Dict[str, str] = {
    "snow": "off",  # never auto-enable cosmetics
}

# Window size for Chrome --window-size (matches soft_render_scale)
SCALE_TO_WINDOW = {
    "800x450": "800,450",
    "960x540": "960,540",
    "1024x576": "1024,576",
    "1280x720": "1280,720",
}


def _safe_set(key: str, value: str) -> None:
    try:
        ADDON.setSetting(key, value)
    except Exception:
        pass


def profile_setting() -> str:
    raw = (ADDON.getSetting("quality_profile") or "auto").strip().lower()
    if raw not in PROFILE_IDS:
        return "auto"
    return raw


def detect_device_class() -> str:
    """Return soft | potato | intel_hd | desktop based on host autodetection."""
    try:
        from . import runtime as runtime_mod

        try:
            prof = runtime_mod.detect_host_profile()
            q = (prof.quality_class or "").strip().lower()
            if q in ("potato", "soft", "intel_hd", "desktop"):
                return q
            if prof.name in ("intel_hd", "libreelec_intel_hd"):
                return "intel_hd"
            if prof.name in ("chromebook", "soft"):
                return "potato" if prof.name == "chromebook" else "soft"
        except Exception:
            pass
        chromebook = runtime_mod.is_chromebook()
        soft = chromebook or runtime_mod.needs_software_gpu()
        if chromebook:
            return "potato"
        if soft:
            return "soft"
        if runtime_mod.is_intel_hd_class():
            return "intel_hd"
    except Exception as exc:
        xbmc.log(f"[nfsu2] quality detect: {exc}", xbmc.LOGDEBUG)
    return "desktop"


def resolve_profile(force: Optional[str] = None) -> str:
    """auto → detected class; otherwise explicit profile id."""
    pref = (force or profile_setting()).strip().lower()
    if pref in ("", "auto"):
        return detect_device_class()
    if pref in PROFILE_IDS:
        return pref
    return detect_device_class()


def profile_label(pid: str) -> str:
    labels = {
        "auto": "Auto",
        "desktop": "Desktop",
        "intel_hd": "Intel HD (1280×720 / 30fps)",
        "soft": "Soft (960×540 / 24fps)",
        "potato": "Potato (800×450 / 20fps)",
    }
    return labels.get(pid, pid)


def baseline_for(profile: str) -> Dict[str, str]:
    if profile == "potato":
        return dict(_POTATO_BASE)
    if profile == "soft":
        return dict(_SOFT_BASE)
    if profile == "intel_hd":
        return dict(_INTEL_HD_BASE)
    if profile == "desktop":
        return dict(_DESKTOP_SAFE)
    return dict(_SOFT_BASE)


def soft_render_scale_for(profile: str) -> str:
    if profile == "potato":
        return "800x450"
    if profile == "soft":
        return "960x540"
    if profile == "intel_hd":
        return "1280x720"
    return (ADDON.getSetting("soft_render_scale") or "1280x720").strip() or "1280x720"


def user_locked_keys() -> set:
    """
    Keys the user explicitly set in the plugin menu / settings.ini.
    Auto profile must not overwrite these (except snow stays off unless on).
    """
    locked: set = set()
    try:
        from .profile import get_profile

        prof = get_profile()
        for k, v in (prof.values or {}).items():
            if v is not None and str(v).strip() != "":
                locked.add(k)
    except Exception:
        pass
    # Addon prefs count as user intent
    if (ADDON.getSetting("fps_pref") or "").strip():
        locked.add("fps")
    if (ADDON.getSetting("soft_render_scale") or "").strip() and profile_setting() not in (
        "auto",
        "",
    ):
        locked.add("resolution")
    return locked


def apply_quality_profile(
    *,
    force_profile: Optional[str] = None,
    persist_addon: bool = True,
) -> Tuple[str, Dict[str, str]]:
    """
    Apply baseline to settings.ini + addon soft/fps prefs.
    Returns (resolved_profile, applied_key_values).
    """
    resolved = resolve_profile(force_profile)
    base = baseline_for(resolved)
    locked = user_locked_keys()
    applied: Dict[str, str] = {}

    # snow: always off unless user explicitly set on in profile
    snow_user = ""
    try:
        from .profile import get_profile

        snow_user = (get_profile().values.get("snow") or "").strip().lower()
    except Exception:
        snow_user = ""
    if snow_user not in ("on", "1", "true", "yes"):
        base["snow"] = "off"
    else:
        base.pop("snow", None)  # keep user on

    try:
        from .profile import get_profile

        prof = get_profile()
        for key, val in base.items():
            if key == "snow":
                prof.set(key, val, persist=False)
                applied[key] = val
                continue
            if key in locked and key not in ("snow",):
                # Still clamp dangerous fps on soft/potato if locked value is insane
                if key == "fps" and resolved in ("soft", "potato"):
                    cur = (prof.get("fps") or "").strip().lower()
                    if cur in ("", "auto", "60", "120", "240", "uncapped", "native", "max", "game", "off"):
                        prof.set("fps", val, persist=False)
                        applied[key] = val
                continue
            prof.set(key, val, persist=False)
            applied[key] = val
        prof.save()
    except Exception as exc:
        xbmc.log(f"[nfsu2] quality profile apply: {exc}", xbmc.LOGWARNING)

    scale = soft_render_scale_for(resolved)
    fps = base.get("fps") or ("24" if resolved != "desktop" else "")
    if persist_addon:
        if resolved in ("soft", "potato", "intel_hd") or profile_setting() == "auto":
            if not (ADDON.getSetting("fps_pref") or "").strip() or profile_setting() == "auto":
                if fps:
                    _safe_set("fps_pref", fps)
            # Drive window scale from profile when soft/potato/intel_hd/auto
            if resolved in ("soft", "potato", "intel_hd") or profile_setting() == "auto":
                _safe_set("soft_render_scale", scale)
        if profile_setting() == "auto":
            # Remember last resolved for UI (keep setting as auto)
            _safe_set("quality_auto_last", resolved)
        xbmc.log(
            f"[nfsu2] quality profile={resolved} scale={scale} applied={applied}",
            xbmc.LOGINFO,
        )
    return resolved, applied


def ensure_before_launch() -> Tuple[str, Dict[str, str]]:
    """Call on Play — apply auto/soft baselines once per launch."""
    return apply_quality_profile()


def overlay_keys_for_cdp() -> List[str]:
    """Extra ini keys the CDP overlay must merge (soft graphics + snow policy)."""
    return [
        "language",
        "movies",
        "sound",
        "fps",
        "roam",
        "online",
        "gamepad",
        "autosave",
        "snow",
        "fullscreen",
        "gamepad_deadzone",
        "resolution",
        "native_resolution",
        "sun_shadows",
        "fsaa",
        "anisotropic",
        "hq_vinyls",
        "max_pixels",
        "road_textures",
        "ui_textures",
        "pixelated_textures",
        "other_headlights",
        "fov_scale",
    ]
