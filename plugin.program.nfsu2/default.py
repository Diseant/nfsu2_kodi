# -*- coding: utf-8 -*-
"""Underground 2 Revived – Kodi game session entry point."""

from __future__ import annotations

import os
import sys
from urllib.parse import parse_qs

import xbmcaddon
import xbmcplugin

_ADDON = xbmcaddon.Addon()
_ADDON_PATH = _ADDON.getAddonInfo("path")
if os.path.join(_ADDON_PATH, "resources") not in sys.path:
    sys.path.insert(0, os.path.join(_ADDON_PATH, "resources"))


def _params() -> dict:
    if len(sys.argv) > 2 and sys.argv[2]:
        qs = sys.argv[2][1:] if sys.argv[2].startswith("?") else sys.argv[2]
        raw = parse_qs(qs)
        return {k: v[0] for k, v in raw.items() if v}
    return {}


def main() -> None:
    handle = int(sys.argv[1]) if len(sys.argv) > 1 else -1
    params = _params()
    mode = params.get("mode", "")

    # Direct game session (Favourites / Games / .nfsu2 helper)
    if mode == "play_game":
        if handle >= 0:
            xbmcplugin.endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=False)
        from lib import session

        ok, msg = session.play_game(
            section=params.get("section") or "play",
            auto_play=params.get("action", "play") != "menu",
        )
        if not ok and msg:
            import xbmcgui

            xbmcgui.Dialog().ok("Underground 2 Revived", msg)
        return

    if mode == "install_games":
        if handle >= 0:
            xbmcplugin.endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=False)
        from lib import gamespace
        import xbmcgui

        _ok, msg = gamespace.install_games_library_entry()
        xbmcgui.Dialog().ok("Games", msg)
        return

    if mode and mode not in ("root", "gui"):
        from lib import menu

        menu.router()
        return

    if handle >= 0:
        xbmcplugin.endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=False)

    from lib import gui

    gui.open_main()


if __name__ == "__main__":
    main()
