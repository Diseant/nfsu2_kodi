# -*- coding: utf-8 -*-
"""Map Underground 2 Revived into Kodi Games / Favourites as a game session."""

from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from typing import Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .profile import addon_data_dir

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
GAME_FILENAME = "Underground 2 Revived.nfsu2"
FAV_NAME = "Underground 2 Revived"


def games_dir() -> str:
    path = os.path.join(addon_data_dir(), "games")
    os.makedirs(path, exist_ok=True)
    return path


def game_stub_path() -> str:
    return os.path.join(games_dir(), GAME_FILENAME)


def plugin_play_url() -> str:
    return f"plugin://{ADDON_ID}/?mode=play_game"


def ensure_game_stub(addon_path: str = "") -> str:
    """Write .nfsu2 stub + sidecar so Games sources / Favourites show a title."""
    import shutil

    path = game_stub_path()
    # Prefer bundled stub from the add-on zip
    if addon_path:
        bundled = os.path.join(addon_path, "resources", "games", GAME_FILENAME)
        if os.path.isfile(bundled):
            try:
                shutil.copy2(bundled, path)
            except OSError:
                pass
    if not os.path.isfile(path):
        payload = {
            "id": "nfsu2",
            "title": "Underground 2 Revived",
            "site": ADDON.getSetting("site_url") or "https://nfsu2.xyz",
            "launch": plugin_play_url(),
            "note": "Launch via plugin.program.nfsu2 game session (not libretro).",
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")

    readme = os.path.join(games_dir(), "README.txt")
    with open(readme, "w", encoding="utf-8") as fh:
        fh.write(
            "Underground 2 Revived — Kodi game session stub\n"
            "Add this folder as a Games source, or use Favourites from the add-on.\n"
            "Play uses nfsu2-engine (official nfsu2.xyz client) — not libretro.\n"
            f"Launch URL: {plugin_play_url()}\n"
        )

    if addon_path:
        icon = os.path.join(addon_path, "resources", "media", "icon.png")
        dest_icon = os.path.join(games_dir(), "folder.jpg")
        if os.path.isfile(icon):
            try:
                shutil.copy2(icon, dest_icon)
            except OSError:
                pass
    return path


def _favourites_path() -> str:
    return xbmcvfs.translatePath("special://profile/favourites.xml")


def install_favourite() -> Tuple[bool, str]:
    """Add / refresh a Favourites entry that starts the game session."""
    ensure_game_stub(ADDON.getAddonInfo("path"))
    fav_path = _favourites_path()
    thumb = os.path.join(ADDON.getAddonInfo("path"), "resources", "media", "icon.png")
    action = f"RunPlugin({plugin_play_url()})"

    if os.path.isfile(fav_path):
        try:
            tree = ET.parse(fav_path)
            root = tree.getroot()
        except ET.ParseError:
            root = ET.Element("favourites")
            tree = ET.ElementTree(root)
    else:
        root = ET.Element("favourites")
        tree = ET.ElementTree(root)

    if root.tag != "favourites":
        root = ET.Element("favourites")
        tree = ET.ElementTree(root)

    existing = None
    for el in list(root):
        if el.tag == "favourite" and (el.get("name") or "") == FAV_NAME:
            existing = el
            break
    if existing is None:
        existing = ET.SubElement(root, "favourite")
        existing.set("name", FAV_NAME)
    existing.set("thumb", thumb)
    existing.text = action

    try:
        tree.write(fav_path, encoding="utf-8", xml_declaration=True)
    except OSError as exc:
        return False, str(exc)
    return True, fav_path


def install_games_library_entry() -> Tuple[bool, str]:
    """
    Prepare games/ stub and favourite. Games window sources are user-added;
    we point them at addon_data/games and pin a Favourite for one-click Play.
    """
    stub = ensure_game_stub(ADDON.getAddonInfo("path"))
    ok, fav = install_favourite()
    msg = f"Game stub:\n{stub}\n\n"
    if ok:
        msg += f"Favourite installed:\n{FAV_NAME}\n\n"
    msg += (
        "Games → Files → Add games…\n"
        f"select folder:\n{games_dir()}\n\n"
        "Or open Favourites / this add-on → Play."
    )
    return True, msg


def warm() -> None:
    try:
        ensure_game_stub(ADDON.getAddonInfo("path"))
    except Exception as exc:
        xbmc.log(f"[nfsu2] gamespace warm: {exc}", xbmc.LOGWARNING)
