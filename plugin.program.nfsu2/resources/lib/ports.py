# -*- coding: utf-8 -*-
"""Supported browser game ports — nfsu2.xyz is primary; others reuse the launcher."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import xbmcaddon

ADDON = xbmcaddon.Addon()

DEFAULT_PORT_ID = "nfsu2"


@dataclass(frozen=True)
class GamePort:
    """Per-port launch / menu / CDP behaviour."""

    id: str
    display_name: str
    # URL Chrome ultimately loads (game client).
    play_url: str
    # Public site used for live menu / players / changelog (may equal play_url).
    site_url: str
    # Branding tag on splash / boot HTML.
    tag: str
    # ug2 = full settings.ini + lobby hide + auto-Play; generic = navigate + kiosk chrome only.
    family: str = "ug2"
    inject_profile: bool = True
    auto_play: bool = True
    # Append /#section deep links (nfsu2-style SPA).
    hash_sections: bool = True
    default_section: str = "play"
    # Fetch live #page-nav / data-sec menu from site_url.
    dynamic_menu: bool = True
    # Players JSON endpoint (relative to site_url); empty = skip.
    players_path: str = "/players"
    changelog_path: str = "/changelog.json"
    game_json_path: str = "/game.json"
    build_json_path: str = "/build.json"
    # Optional Accept-Language / locale path helpers for marketing sites.
    locale_path_prefix: bool = False
    # Extra freeroam menu selectors (comma-joined CSS); merged into CDP whitelist.
    menu_keep_extra: str = ""
    # Hide marketing lobby chrome after freeroam (ug2 only).
    lobby_hide: bool = True
    notes: str = ""


# Registry — add ports here without touching the engine core.
PORTS: Dict[str, GamePort] = {
    "nfsu2": GamePort(
        id="nfsu2",
        display_name="Underground 2 Revived",
        play_url="https://nfsu2.xyz",
        site_url="https://nfsu2.xyz",
        tag="nfsu2.xyz",
        family="ug2",
        inject_profile=True,
        auto_play=True,
        hash_sections=True,
        default_section="play",
        dynamic_menu=True,
        lobby_hide=True,
        notes="Primary port — full settings.ini inject and freeroam lobby hide.",
    ),
    "nfsmwo": GamePort(
        id="nfsmwo",
        display_name="NFS Most Wanted Online",
        # Actual browser client (marketing site is nfsmwo.com).
        play_url="https://web.nfsmwo.com",
        site_url="https://nfsmwo.com",
        tag="nfsmwo.com",
        family="generic",
        inject_profile=False,
        auto_play=False,
        hash_sections=False,
        default_section="",
        dynamic_menu=False,
        players_path="",
        changelog_path="",
        game_json_path="",
        build_json_path="",
        locale_path_prefix=True,
        lobby_hide=False,
        notes="Most Wanted Online WebAssembly client — shared CFT/DRM/kiosk path.",
    ),
}

# Stable order for UI selectors.
PORT_ORDER: List[str] = ["nfsu2", "nfsmwo"]


def list_ports() -> List[GamePort]:
    return [PORTS[pid] for pid in PORT_ORDER if pid in PORTS]


def port_choices() -> List[Tuple[str, str]]:
    """(id, display label) for dialogs."""
    return [(p.id, f"{p.display_name} ({p.tag})") for p in list_ports()]


def get_port(port_id: Optional[str] = None) -> GamePort:
    pid = (port_id or "").strip().lower()
    if not pid:
        pid = (ADDON.getSetting("game_port") or DEFAULT_PORT_ID).strip().lower()
    if pid in PORTS:
        return PORTS[pid]
    # Legacy: custom site_url pointing at a known host
    try:
        url = (ADDON.getSetting("site_url") or "").strip().lower()
    except Exception:
        url = ""
    if "nfsmwo" in url or "plakmp" in url:
        return PORTS["nfsmwo"]
    return PORTS[DEFAULT_PORT_ID]


def set_active_port(port_id: str) -> GamePort:
    port = get_port(port_id)
    try:
        ADDON.setSetting("game_port", port.id)
        ADDON.setSetting("site_url", port.site_url)
    except Exception:
        pass
    return port


def sync_site_url_from_port() -> GamePort:
    """Keep site_url aligned with game_port (nfsu2 remains default)."""
    port = get_port()
    try:
        cur = (ADDON.getSetting("site_url") or "").strip().rstrip("/")
        if not cur or cur == "https://nfsu2.xyz" or port.id != DEFAULT_PORT_ID:
            # Always refresh when switching away from default, or when empty.
            if cur != port.site_url.rstrip("/"):
                # Do not overwrite a user custom URL while still on nfsu2,
                # unless it still points at the default host.
                if port.id != DEFAULT_PORT_ID or not cur or "nfsu2.xyz" in cur:
                    ADDON.setSetting("site_url", port.site_url)
    except Exception:
        pass
    return port


def launch_url(port: Optional[GamePort] = None, section: str = "") -> str:
    """Build the Chrome navigation URL for the active port."""
    port = port or get_port()
    base = (port.play_url or port.site_url).rstrip("/")
    sec = (section or port.default_section or "").lstrip("#")
    if port.hash_sections and sec:
        return f"{base}/#{sec}"
    if port.locale_path_prefix:
        # Prefer localized marketing path only for site_url opens; play_url is the client.
        try:
            from . import langutil

            code = langutil.web_locale_code()
        except Exception:
            code = ""
        if code and port.play_url.rstrip("/") == port.site_url.rstrip("/"):
            return f"{base}/{code}"
    return base + "/"


def site_client_base(port: Optional[GamePort] = None) -> str:
    port = port or get_port()
    return (port.site_url or port.play_url).rstrip("/")
