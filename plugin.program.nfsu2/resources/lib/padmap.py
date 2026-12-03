# -*- coding: utf-8 -*-
"""Gamepad detect + remap preferences for plugin and in-session JS bridge."""

from __future__ import annotations

import json
from typing import Dict

import xbmcaddon

ADDON = xbmcaddon.Addon()

# W3C standard gamepad button indices
DEFAULT_MAP = {
    "confirm": 0,  # A / Cross
    "back": 1,  # B / Circle
    "start": 9,
    "select": 8,
    "up": 12,
    "down": 13,
    "left": 14,
    "right": 15,
}

PRESETS = {
    "standard": dict(DEFAULT_MAP),
    "nintendo": {**DEFAULT_MAP, "confirm": 1, "back": 0},  # B confirm / A back
    "swap_ab": {**DEFAULT_MAP, "confirm": 1, "back": 0},
}


def pad_preset() -> str:
    raw = (ADDON.getSetting("pad_preset") or "standard").strip().lower()
    return raw if raw in PRESETS else "standard"


def pad_enabled() -> bool:
    val = ADDON.getSetting("gamepad_pref")
    if val == "":
        return True
    return val.lower() in ("true", "1", "yes", "on")


def current_map() -> Dict[str, int]:
    base = dict(PRESETS.get(pad_preset(), DEFAULT_MAP))
    # Optional per-button overrides from settings (empty = keep preset)
    for key in DEFAULT_MAP:
        raw = (ADDON.getSetting(f"pad_btn_{key}") or "").strip()
        if raw.isdigit():
            base[key] = int(raw)
    return base


def map_json() -> str:
    return json.dumps(current_map())


def status_label() -> str:
    if not pad_enabled():
        return "Kontroler: wyłączony"
    preset = pad_preset()
    return f"Kontroler: włączony · layout {preset} (auto-detect w sesji)"
