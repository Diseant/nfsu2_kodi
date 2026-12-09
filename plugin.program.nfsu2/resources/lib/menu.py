# -*- coding: utf-8 -*-
"""Full Kodi management UI for nfsu2.xyz (settings.ini + live stats + Play)."""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from . import launcher, runtime, site
from .profile import get_profile
from .settings_catalog import enum_values, label_for, section_keys

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1
BASE_URL = sys.argv[0] if sys.argv else f"plugin://{ADDON_ID}/"

SECTION_STRINGS = {
    "play": 30100,
    "saves": 30101,
    "online": 30102,
    "friends": 30103,
    "crews": 30104,
    "music": 30105,
    "graphics": 30106,
    "game": 30107,
    "mods": 30108,
    "controls": 30109,
    "about": 30110,
}


def _(string_id: int, fallback: str = "") -> str:
    text = ADDON.getLocalizedString(string_id)
    return text if text else fallback


def get_params() -> Dict[str, str]:
    if len(sys.argv) > 2 and sys.argv[2]:
        qs = sys.argv[2][1:] if sys.argv[2].startswith("?") else sys.argv[2]
        raw = parse_qs(qs)
        return {k: v[0] for k, v in raw.items() if v}
    return {}


def plugin_url(**kwargs: Any) -> str:
    return f"{BASE_URL}?{urlencode({k: v for k, v in kwargs.items() if v is not None})}"


def client() -> site.SiteClient:
    base = ADDON.getSetting("site_url") or site.DEFAULT_BASE
    try:
        ttl = float(ADDON.getSetting("players_cache_ttl") or "20")
    except ValueError:
        ttl = 20.0
    return site.SiteClient(base_url=base, players_ttl=ttl)


def _media_icon(name: str) -> str:
    """NFS menu PNG if it was packed, otherwise the addon icon."""
    if not name:
        return ADDON.getAddonInfo("icon")
    path = os.path.join(
        ADDON.getAddonInfo("path"),
        "resources",
        "skins",
        "default",
        "media",
        name,
    )
    return path if os.path.isfile(path) else ADDON.getAddonInfo("icon")


def section_icon(sec: str) -> str:
    """Same NFS art the skin nav uses, keyed by site section."""
    names = {
        "play": "nfs-play.png",
        "saves": "nfs-cloud.png",
        "cloud": "nfs-cloud.png",
        "online": "nfs-online.png",
        "friends": "nfs-friends.png",
        "crews": "nfs-crews.png",
        "music": "nfs-music.png",
        "graphics": "nfs-graphics.png",
        "game": "nfs-game.png",
        "mods": "nfs-mods.png",
        "controls": "nfs-controls.png",
        "audio": "nfs-audio.png",
        "runtime": "nfs-runtime.png",
        "about": "nfs-about.png",
        "settings": "nfs-settings.png",
        "discord": "nfs-discord.png",
        "rewards": "nfs-rewards.png",
        "menu": "nfs-main.png",
        "career": "nfs-career.png",
    }
    return _media_icon(names.get(sec, "nfs-main.png"))


def add_dir(
    title: str,
    url: str,
    is_folder: bool = True,
    plot: str = "",
    icon: str = "",
) -> None:
    li = xbmcgui.ListItem(label=title)
    info = {"title": title}
    if plot:
        info["plot"] = plot
    li.setInfo("video", info)
    art = icon or ADDON.getAddonInfo("icon")
    fanart = ADDON.getAddonInfo("fanart")
    li.setArt({"icon": art, "thumb": art, "fanart": fanart})
    xbmcplugin.addDirectoryItem(ADDON_HANDLE, url, li, isFolder=is_folder)


def end_dir(update: bool = False) -> None:
    xbmcplugin.endOfDirectory(ADDON_HANDLE, succeeded=True, updateListing=update, cacheToDisc=False)


def section_label(sec: str, live_label: str = "") -> str:
    sid = SECTION_STRINGS.get(sec)
    if sid:
        return _(sid, live_label or sec.title())
    return live_label or sec.title()


def show_root() -> None:
    sc = client()
    try:
        nav = sc.fetch_nav()
    except Exception as exc:
        xbmc.log(f"[nfsu2] nav fetch failed: {exc}", xbmc.LOGERROR)
        nav = list(site.FALLBACK_NAV)
        xbmcgui.Dialog().notification(
            ADDON.getAddonInfo("name"), _(30130), xbmcgui.NOTIFICATION_WARNING, 4000
        )

    prof = get_profile()
    roam = prof.get("roam", "on")
    online = prof.get("online", "on")

    # Graj first — mirrors site Play CTA; starts freeroam immediately (not landing page).
    add_dir(
        _(30124, "Play"),
        plugin_url(mode="play_game", section="play", action="play"),
        False,
        _(30133, "Start game session") + f"\nroam={roam}, online={online}",
        section_icon("play"),
    )

    for sec, live_label in nav:
        if sec == "play":
            # Already have top-level Graj; keep section for players/toggles
            add_dir(
                section_label(sec, live_label) + " · status",
                plugin_url(mode="section", section=sec),
                True,
                f"roam={roam}, online={online}",
                section_icon(sec),
            )
            continue
        plot = _(30135) if sec == "saves" else ""
        add_dir(
            section_label(sec, live_label),
            plugin_url(mode="section", section=sec),
            True,
            plot,
            section_icon(sec),
        )

    add_dir(
        _(30140, "Install / update game runtime"),
        plugin_url(mode="runtime_install"),
        False,
        "",
        section_icon("runtime"),
    )
    add_dir(
        _(30150, "Add to Games / Favourites"),
        plugin_url(mode="install_games"),
        False,
        "",
        section_icon("rewards"),
    )
    add_dir(_(30137, "Settings"), plugin_url(mode="settings"), False, "", section_icon("settings"))
    add_dir(_(30138, "Discord"), plugin_url(mode="discord"), False, "", section_icon("discord"))
    end_dir()


def _players_lines(players: Optional[Dict[str, Any]]) -> List[str]:
    if not players:
        return [_(30130)]
    lines = [
        f"{players.get('players', '–')} {_(30121)}",
        f"{players.get('roam', '–')} {_(30122)}",
        f"{players.get('online', '–')} {_(30123)}",
    ]
    if players.get("full") or players.get("queue"):
        lines.append(f"{_(30136)}: queue={players.get('queue', 0)}")
    return lines


def show_play() -> None:
    sc = client()
    players = sc.fetch_players()
    lines = _players_lines(players)
    prof = get_profile()

    add_dir(
        _(30124, "Play"),
        plugin_url(mode="launch", section="play", action="play"),
        False,
        _(30133) + "\n" + "\n".join(lines),
        section_icon("play"),
    )
    add_dir(
        _(30125, "Main menu"),
        plugin_url(mode="launch", section="play", action="menu"),
        False,
        "Open site without auto-clicking Play",
        section_icon("menu"),
    )
    add_dir(
        f"Free roam: {prof.get('roam')}",
        plugin_url(mode="edit", key="roam", section="play"),
        False,
    )
    add_dir(
        f"Online races: {prof.get('online')}",
        plugin_url(mode="edit", key="online", section="play"),
        False,
    )
    add_dir(_(30120), plugin_url(mode="noop"), False, "\n".join(lines))
    for line in lines:
        add_dir(line, plugin_url(mode="noop"), False)
    add_dir(_(30126, "Refresh"), plugin_url(mode="section", section="play", refresh="1"), True)
    end_dir(update=True)


def show_settings_section(section: str) -> None:
    """Editable settings list for online/graphics/game/mods/controls."""
    keys = section_keys(section)
    if not keys:
        add_dir(
            _(30127, "Open in game"),
            plugin_url(mode="launch", section=section, action="open"),
            False,
            "",
            section_icon(section),
        )
        end_dir()
        return

    prof = get_profile()
    if section == "online":
        add_dir(
            _(30141, "Play with current Online settings"),
            plugin_url(mode="launch", section="play", action="play"),
            False,
            f"roam={prof.get('roam')} online={prof.get('online')}",
            section_icon("play"),
        )

    for key, label, value in prof.items_for(keys):
        shown = value if value else "—"
        add_dir(
            f"{label}: {shown}",
            plugin_url(mode="edit", key=key, section=section),
            False,
            "",
            section_icon(section),
        )

    add_dir(
        _(30142, "Edit settings.ini as text"),
        plugin_url(mode="edit_raw"),
        False,
        "",
        section_icon("settings"),
    )
    end_dir()


def show_saves() -> None:
    seed = (ADDON.getSetting("cloud_seed") or "").strip()
    seed_disp = ("•••• " + seed[-12:]) if len(seed) > 16 else (seed or "—")
    add_dir(
        _(30210, "Cloud seed / passphrase") + f": {seed_disp}",
        plugin_url(mode="edit_cloud_seed"),
        False,
        _(30211, "8-word passphrase from nfsu2.xyz Saves — only way back to cloud data"),
        section_icon("cloud"),
    )
    add_dir(
        f"{label_for('seed_registry')}: {get_profile().get('seed_registry') or '—'}",
        plugin_url(mode="edit", key="seed_registry", section="saves"),
        False,
        "",
        section_icon("cloud"),
    )
    add_dir(
        f"{label_for('autosave')}: {get_profile().get('autosave') or '—'}",
        plugin_url(mode="edit", key="autosave", section="saves"),
        False,
        "",
        section_icon("cloud"),
    )
    add_dir(
        _(30143, "Open Cloud saves / vault on site"),
        plugin_url(mode="launch", section="saves", action="open"),
        False,
        _(30135),
        section_icon("cloud"),
    )
    add_dir(_(30137, "Settings"), plugin_url(mode="settings"), False, "", section_icon("settings"))
    end_dir()


def edit_cloud_seed() -> None:
    from .profile import read_cloud_seed, seed_word_tokens, validate_cloud_seed, write_cloud_seed

    dialog = xbmcgui.Dialog()
    current = read_cloud_seed()
    value = dialog.input(
        _(30210, "Cloud seed / passphrase"),
        current,
        type=xbmcgui.INPUT_ALPHANUM,
    )
    if value is None:
        return
    canon, err = validate_cloud_seed(value)
    norm = write_cloud_seed(value)
    words = len(seed_word_tokens(norm))
    if err:
        dialog.notification(
            ADDON.getAddonInfo("name"),
            err,
            xbmcgui.NOTIFICATION_WARNING,
            4000,
        )
    else:
        nick = (ADDON.getSetting("roam_name") or "").strip()
        msg = (
            f"Seed zmapowany ({words}) — nick: {nick}"
            if nick
            else f"Seed zmapowany ({words} słów) — profil przy Graj"
        )
        dialog.notification(
            ADDON.getAddonInfo("name"),
            msg,
            xbmcgui.NOTIFICATION_INFO,
            3500,
        )
    xbmc.executebuiltin(f"Container.Update({plugin_url(mode='section', section='saves')},replace)")


def show_friends_crews(section: str) -> None:
    plots = {
        "friends": "Add friends, messages and blocks — opens official UI with your profile applied.",
        "crews": "Crew membership — opens official UI with your profile applied.",
    }
    add_dir(plots.get(section, ""), plugin_url(mode="noop"), False, "", section_icon(section))
    add_dir(
        _(30127, "Open in game"),
        plugin_url(mode="launch", section=section, action="open"),
        False,
        "",
        section_icon(section),
    )
    end_dir()


def show_about() -> None:
    sc = client()
    add_dir(_(30134), plugin_url(mode="noop"), False, "", section_icon("about"))
    game = sc.fetch_game_json() or {}
    build = sc.fetch_build_json() or {}
    bits = []
    if game.get("rev"):
        bits.append(f"rev {game['rev']}")
    if build.get("page"):
        bits.append(f"page {build['page']}")
    if bits:
        add_dir(f"{_(30129)}: {', '.join(bits)}", plugin_url(mode="noop"), False, "", section_icon("about"))

    runtime_bin, runtime_src = runtime.resolve_game_runtime()
    add_dir(
        f"Runtime ({runtime_src}): {runtime_bin or 'missing'}",
        plugin_url(mode="runtime_install"),
        False,
        "",
        section_icon("runtime"),
    )

    changelog = sc.fetch_changelog()
    add_dir(_(30128), plugin_url(mode="noop"), False, "", section_icon("about"))
    for entry in changelog[:12]:
        date = entry.get("date", "")
        commit = entry.get("commit", "")
        title = f"{date} ({commit})" if commit else date
        plot_parts: List[str] = []
        for item in entry.get("changes") or []:
            if isinstance(item, list) and len(item) >= 2:
                plot_parts.append(f"• {item[0]}: {item[1]}")
        for item in entry.get("fixes") or []:
            if isinstance(item, list) and len(item) >= 2:
                plot_parts.append(f"fix {item[0]}: {item[1]}")
        add_dir(title or "entry", plugin_url(mode="noop"), False, "\n".join(plot_parts), section_icon("about"))
    end_dir()


def show_section(section: str, refresh: bool = False) -> None:
    section = (section or "play").lower()
    if refresh:
        site.clear_cache()

    if section == "play":
        if refresh:
            client().fetch_players(force=True)
        show_play()
        return
    if section == "about":
        show_about()
        return
    if section == "saves":
        show_saves()
        return
    if section in ("friends", "crews"):
        show_friends_crews(section)
        return
    if section == "music":
        # Song toggles live in game catalog; keep music open for site playlist picker
        prof = get_profile()
        for key in ("songs", "race_music", "sound"):
            add_dir(
                f"{label_for(key)}: {prof.get(key) or '—'}",
                plugin_url(mode="edit", key=key, section="music"),
                False,
                "",
                section_icon("music"),
            )
        add_dir(
            _(30144, "Open music / playlist picker on site"),
            plugin_url(mode="launch", section="music", action="open"),
            False,
            "",
            section_icon("music"),
        )
        end_dir()
        return
    if section in ("online", "graphics", "game", "mods", "controls"):
        show_settings_section(section)
        return

    add_dir(
        section_label(section),
        plugin_url(mode="launch", section=section, action="open"),
        False,
        "",
        section_icon(section),
    )
    end_dir()


def edit_setting(key: str, return_section: str = "play") -> None:
    prof = get_profile()
    current = prof.get(key)
    options = enum_values(key)
    dialog = xbmcgui.Dialog()

    if options:
        labels = list(options)
        try:
            pre = labels.index(current) if current in labels else 0
        except ValueError:
            pre = 0
        idx = dialog.select(f"{label_for(key)} ({current or '—'})", labels)
        if idx < 0:
            return
        prof.set(key, labels[idx])
    else:
        # bool without vals already handled via enum_values -> on/off
        value = dialog.input(label_for(key), current or "", type=xbmcgui.INPUT_ALPHANUM)
        if value is None:
            return
        # empty input canceled on some skins returns ""
        if value == "" and current:
            # treat as clear only if confirmed
            if not dialog.yesno(label_for(key), "Clear this setting?"):
                return
        prof.set(key, value)

    xbmcgui.Dialog().notification(
        ADDON.getAddonInfo("name"),
        f"{label_for(key)} = {prof.get(key)}",
        xbmcgui.NOTIFICATION_INFO,
        2500,
    )
    xbmc.executebuiltin(f"Container.Update({plugin_url(mode='section', section=return_section)},replace)")


def edit_raw_ini() -> None:
    prof = get_profile()
    dialog = xbmcgui.Dialog()
    # Kodi input is single-line; open path hint and use a simple line editor for one key,
    # or let user paste full ini via multiple confirmations — use file path notice + text dialog if available.
    text = prof.to_ini()
    # Prefer xbmcvfs file edit guidance
    path = prof.path
    if dialog.yesno(
        _(30142, "Edit settings.ini as text"),
        f"Current file:\n{path}\n\nOpen keyboard to replace entire settings.ini?",
    ):
        new = dialog.input("settings.ini", text[:500] if len(text) > 500 else text, type=xbmcgui.INPUT_ALPHANUM)
        if new is None:
            return
        # If truncated warning
        if len(text) > 500 and not dialog.yesno(
            "Warning",
            "Only a short buffer was shown in the keyboard. Paste the FULL settings.ini content now, or cancel.",
        ):
            return
        full = dialog.input("Paste full settings.ini", new or "", type=xbmcgui.INPUT_ALPHANUM)
        if full is None:
            return
        from .profile import parse_ini

        prof.values = parse_ini(full)
        # re-apply defaults for missing critical keys
        if "roam" not in prof.values:
            prof.values["roam"] = "on"
        prof.save()
        dialog.notification(ADDON.getAddonInfo("name"), "settings.ini saved", xbmcgui.NOTIFICATION_INFO, 2000)


def do_launch(section: str = "play", action: str = "play") -> None:
    from . import session

    try:
        ok, msg = session.play_game(
            section=section or "play",
            auto_play=action == "play",
        )
    except Exception as exc:
        xbmc.log(f"[nfsu2] launch crashed: {exc}", xbmc.LOGERROR)
        xbmcgui.Dialog().ok(
            _(30131, "Game launch failed"),
            f"{type(exc).__name__}: {exc}",
        )
        return
    if not ok:
        xbmcgui.Dialog().ok(
            _(30131, "Game launch failed"),
            msg or _(30132, "Could not start the game session."),
        )


def install_runtime() -> None:
    ok, msg = launcher.ensure_runtime_only()
    if ok:
        xbmcgui.Dialog().ok(_(30140, "Install / update game runtime"), f"Ready:\n{msg}")
    else:
        xbmcgui.Dialog().ok(_(30131), msg)


def install_games_entry() -> None:
    from . import gamespace

    _ok, msg = gamespace.install_games_library_entry()
    xbmcgui.Dialog().ok(_(30150, "Add to Games / Favourites"), msg)


def open_settings() -> None:
    # Never open Kodi Addon Settings — full edit lives in the plugin UG2 menu.
    from . import gui as gui_mod

    gui_mod.open_main()


def open_discord() -> None:
    url = "https://discord.gg/25zXmQ2Ua9"
    ok, msg = launcher.launch_site(url, inject_profile=False, auto_play=False, kiosk=False, mute_kodi=False)
    if not ok:
        xbmcgui.Dialog().ok(_(30138, "Discord"), msg or url)


def router() -> None:
    params = get_params()
    mode = params.get("mode", "root")
    section = params.get("section", "play")
    action = params.get("action", "play")
    refresh = params.get("refresh") == "1"
    key = params.get("key", "")

    if mode in ("", "root"):
        show_root()
    elif mode == "section":
        show_section(section, refresh=refresh)
    elif mode == "edit":
        edit_setting(key, return_section=section or "play")
    elif mode == "edit_raw":
        edit_raw_ini()
    elif mode == "edit_cloud_seed":
        edit_cloud_seed()
    elif mode == "launch":
        do_launch(section=section, action=action)
    elif mode == "runtime_install":
        install_runtime()
    elif mode == "settings":
        open_settings()
    elif mode == "discord":
        open_discord()
    elif mode == "play_game":
        do_launch(section=section, action=action)
    elif mode == "install_games":
        install_games_entry()
    elif mode == "noop":
        xbmcplugin.endOfDirectory(ADDON_HANDLE, succeeded=True)
    else:
        show_root()
