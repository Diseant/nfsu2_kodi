# -*- coding: utf-8 -*-
"""UG2-style WindowXML — all editing in-plugin (never Addon.OpenSettings)."""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui

from .profile import get_profile, read_cloud_seed, write_cloud_seed
from .settings_catalog import CATALOG, label_for, resolve_options, section_keys
from .sitemap import SiteMap, build_sitemap

ADDON = xbmcaddon.Addon()
ADDON_PATH = ADDON.getAddonInfo("path")

NAV_LIST = 200
CONTENT_LIST = 300
BTN_PLAY = 400
BTN_MENU = 401
BTN_REFRESH = 402
BTN_SETTINGS = 403
LBL_TITLE = 210
LBL_HINT = 211
LBL_TOTAL = 122
LBL_ROAM = 123
LBL_ONLINE = 124
LBL_FOOTER = 130
LBL_BRAND = 110
LBL_DISC = 111

Row = Tuple[str, str, str]

ANGLE_OPTS = ["auto", "vulkan", "gl", "swiftshader"]
DEADZONE_OPTS = ["0.08", "0.10", "0.12", "0.14", "0.16", "0.20", "0.25"]
PAD_PRESETS = ["standard", "nintendo", "swap_ab"]
SOFT_RES_OPTS = ["800x450", "960x540", "1024x576", "1280x720"]
QUALITY_OPTS = ["auto", "desktop", "intel_hd", "soft", "potato"]
BOOL_OPTS = ["on", "off"]

# Plugin-only tabs (not on nfsu2.xyz nav) + icons for known site sections.
# Cropped NFS Underground 2 frontend icons (from the HUD DDS pack).
_PLUGIN_NAV = [
    ("audio", 30244, "Audio", "nfs-audio.png"),
    ("runtime", 30247, "Runtime", "nfs-runtime.png"),
]
_NAV_ICONS = {
    "play": "nfs-play.png",          # MAIN_ICON_QUICK_RACE
    "saves": "nfs-cloud.png",        # CRIB_ICON_SAVE_LOAD
    "cloud": "nfs-cloud.png",
    "online": "nfs-online.png",      # MAIN_ICON_GO_ONLINE
    "friends": "nfs-friends.png",    # ONLINE_ICON_LOBBY
    "crews": "nfs-crews.png",        # MODE_ICON_U_RACING_LEAGUE
    "music": "nfs-music.png",        # OPTIONS_ICON_EA_TRAX
    "graphics": "nfs-graphics.png",  # OPTIONS_ICON_DISPLAY
    "game": "nfs-game.png",          # OPTIONS_ICON_GAMEPLAY_SETTINGS
    "mods": "nfs-mods.png",          # CRIB_ICON_CHANGE_PARTS
    "controls": "nfs-controls.png",  # OPTIONS_ICON_CONTROLS
    "audio": "nfs-audio.png",        # OPTIONS_ICON_AUDIO
    "runtime": "nfs-runtime.png",    # PERFORMANCE_ICON_TUNE_SETTINGS
    "about": "nfs-about.png",        # OPTIONS_ICON_CREDITS
}
_NAV_ICON_FALLBACK = "nfs-main.png"  # CRIB_ICON_MAIN_MENU
# Fallback when live fetch fails (mirrors site + plugin tabs).
_NAV_FALLBACK = [
    ("play", 30240, "Play"),
    ("cloud", 30241, "Cloud"),
    ("online", 30102, "Online"),
    ("friends", 30103, "Friends"),
    ("crews", 30104, "Crews"),
    ("music", 30105, "Music"),
    ("graphics", 30242, "Graphics"),
    ("game", 30243, "Game"),
    ("audio", 30244, "Audio"),
    ("mods", 30245, "Mods"),
    ("controls", 30246, "Controller"),
    ("runtime", 30247, "Runtime"),
    ("about", 30248, "Info"),
]


def _L(string_id: int, fallback: str = "") -> str:
    try:
        text = ADDON.getLocalizedString(string_id)
        if text and not str(text).startswith("$"):
            return text
    except Exception:
        pass
    return fallback


def _nav_items(sitemap: Optional[SiteMap] = None):
    """
    Build top nav from the live site menu (always current), then insert
    plugin-only Audio/Runtime tabs. Site «saves» maps to Cloud settings.
    """
    items: List[Tuple[str, str, str]] = []
    seen = set()

    def _add(sid: str, title: str) -> None:
        key = "cloud" if sid == "saves" else sid
        if key in seen:
            return
        seen.add(key)
        items.append((key, title, _NAV_ICONS.get(key, _NAV_ICON_FALLBACK)))

    live = []
    if sitemap and sitemap.nav:
        live = list(sitemap.nav)
    if not live:
        try:
            from . import site as site_mod

            live = site_mod.SiteClient().fetch_nav(localize=True)
        except Exception:
            live = []
    if live:
        for sid, title in live:
            _add(sid, title)
        # Insert plugin-only tabs before About (or at end)
        insert_at = len(items)
        for i, (sid, _t, _ic) in enumerate(items):
            if sid == "about":
                insert_at = i
                break
        for sid, num, fb, icon in reversed(_PLUGIN_NAV):
            if sid in seen:
                continue
            items.insert(insert_at, (sid, _L(num, fb), icon))
            seen.add(sid)
        return items

    for sid, num, fb in _NAV_FALLBACK:
        _add(sid, _L(num, fb))
    return items


def _bi(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    if t.startswith("[B]") or t.startswith("[I]"):
        return t
    # Trailing spaces sit inside the label so the italic shear is not clipped.
    return f"[B][I]{t}  [/I][/B]"


def _italic(text: str) -> str:
    """Italic label with room for the slant inside the control, not a layout gutter."""
    t = (text or "").strip()
    if not t:
        return ""
    if t.startswith("[I]") and t.endswith("[/I]"):
        t = t[3:-4].strip()
    return f"[I]{t}  [/I]"


def _seed_status_label() -> str:
    from .profile import seed_word_tokens, validate_cloud_seed

    seed = read_cloud_seed()
    if not seed:
        return _L(30273, "NOT SET — set before Play")
    tokens = seed_word_tokens(seed)
    _canon, err = validate_cloud_seed(seed)
    tail = tokens[-1] if tokens else ""
    if err:
        return err
    return _L(30274, "OK ({0} words, …{1})").replace("{0}", str(len(tokens))).replace(
        "{1}", tail
    )


def _safe_set(setting_id: str, value: str) -> None:
    try:
        ADDON.setSetting(setting_id, value)
    except Exception as exc:
        xbmc.log(f"[nfsu2] setSetting {setting_id}: {exc}", xbmc.LOGWARNING)


class MainWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args)
        self.sitemap: Optional[SiteMap] = None
        self.section = "play"
        self._content_actions: List[str] = []
        self._filling = False

    def onInit(self) -> None:  # noqa: N802
        try:
            from . import langutil
            from . import ports

            ports.sync_site_url_from_port()
            langutil.ensure_game_language()
        except Exception as exc:
            xbmc.log(f"[nfsu2] init lang/port: {exc}", xbmc.LOGDEBUG)
        self._set_brand()
        self.reload(force_players=True)
        self.setFocusId(NAV_LIST)

    def _set_brand(self) -> None:
        try:
            from . import ports

            port = ports.get_port()
            brand = port.display_name if port.id != "nfsu2" else "Underground 2 Revived"
        except Exception:
            brand = "Underground 2 Revived"
        try:
            self.getControl(LBL_BRAND).setLabel(_bi(brand))
        except Exception:
            pass
        try:
            self.getControl(BTN_PLAY).setLabel(f"[B][I]{_L(30240, 'Play')}  [/I][/B]")
            self.getControl(BTN_MENU).setLabel(f"[B][I]{_L(30241, 'Cloud')}  [/I][/B]")
            self.getControl(BTN_REFRESH).setLabel(f"[I]{_L(30136, 'Refresh')}  [/I]")
            self.getControl(BTN_SETTINGS).setLabel(f"[I]{_L(30247, 'Runtime')}  [/I]")
        except Exception:
            pass

    def reload(self, force_players: bool = False) -> None:
        focus = None
        try:
            focus = self.getFocusId()
        except Exception:
            pass
        try:
            from . import site as site_mod

            site_mod.clear_cache()
        except Exception:
            pass
        self.sitemap = build_sitemap(force_players=force_players)
        if self.sitemap.error:
            xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"),
                self.sitemap.error,
                xbmcgui.NOTIFICATION_WARNING,
                3500,
            )
        try:
            self.getControl(LBL_DISC).setLabel(
                "[I]" + (self.sitemap.disclaimer or "") + "[/I]"
            )
        except Exception:
            pass
        self._set_brand()
        self._fill_nav()
        self._fill_players()
        self._fill_section(self.section, preserve_focus=True)
        try:
            footer = _L(30317, "Seed") + ": " + _seed_status_label()
            if self.sitemap.game and self.sitemap.game.get("rev"):
                footer += f"  ·  rev {self.sitemap.game['rev']}"
            try:
                from . import ports

                footer += f"  ·  {ports.get_port().tag}"
            except Exception:
                pass
            self.getControl(LBL_FOOTER).setLabel(f"[I]{footer}  [/I]")
        except Exception:
            pass
        if focus in (NAV_LIST, CONTENT_LIST, BTN_PLAY, BTN_MENU, BTN_REFRESH, BTN_SETTINGS):
            try:
                self.setFocusId(focus)
            except Exception:
                pass

    def _nav_icon(self, filename: str) -> str:
        media = os.path.join(ADDON_PATH, "resources", "skins", "default", "media")
        cand = os.path.join(media, filename)
        if os.path.isfile(cand):
            return cand
        ph = os.path.join(media, "icon-placeholder.png")
        return ph if os.path.isfile(ph) else ""

    def _fill_nav(self) -> None:
        ctrl = self.getControl(NAV_LIST)
        ctrl.reset()
        selected = 0
        for i, (sid, title, icon_name) in enumerate(_nav_items(self.sitemap)):
            li = xbmcgui.ListItem(label=title)
            li.setProperty("section", sid)
            icon = self._nav_icon(icon_name)
            if icon:
                li.setArt({"icon": icon, "thumb": icon})
            ctrl.addItem(li)
            if sid == self.section:
                selected = i
        try:
            ctrl.selectItem(selected)
        except Exception:
            pass

    def _fill_players(self) -> None:
        p = (self.sitemap.players if self.sitemap else None) or {}
        try:
            self.getControl(LBL_TOTAL).setLabel(
                f"{p.get('players', '–')} {_L(30275, 'total')}"
            )
            self.getControl(LBL_ROAM).setLabel(
                f"{p.get('roam', '–')} {_L(30315, 'free roam')}"
            )
            self.getControl(LBL_ONLINE).setLabel(
                f"{p.get('online', '–')} {_L(30316, 'Online')}"
            )
        except Exception:
            pass

    def _rows_for(self, section: str) -> List[Row]:
        """Full site catalog rows for the active tab (+ plugin-only actions)."""
        prof = get_profile()
        rows: List[Row] = []

        try:
            from . import ports

            port = ports.get_port()
        except Exception:
            port = None

        if section == "play":
            rows.append(
                (
                    _L(30276, "Start freeroam"),
                    f"OK = {_L(30240, 'Play')}",
                    "launch_play",
                )
            )
            rows.append(
                (
                    _L(30280, "Game port"),
                    (port.display_name if port else "Underground 2 Revived"),
                    "select_port",
                )
            )
            if port is None or getattr(port, "family", "ug2") == "ug2":
                rows.append(("Seed Cloud", _seed_status_label(), "edit_cloud_seed"))
        elif section == "cloud":
            rows.append(("Seed Cloud", _seed_status_label(), "edit_cloud_seed"))
        elif section in ("friends", "crews", "music", "online"):
            hint = ""
            if self.sitemap and section in self.sitemap.sections:
                hint = self.sitemap.sections[section].hint or ""
            if hint:
                rows.append((hint, port.tag if port else "nfsu2.xyz", ""))
            rows.append(
                (
                    _L(30277, "Open on site"),
                    f"#{section}",
                    f"open:#{section}",
                )
            )
            if section == "music":
                for key in ("songs", "race_music", "sound"):
                    if key in CATALOG:
                        rows.append(
                            (label_for(key), (prof.get(key) or "—"), key)
                        )
            return rows
        elif section == "controls":
            from . import padmap

            rows.append((_L(30246, "Controller") + " preset", padmap.pad_preset(), "pad_preset"))
        elif section == "audio":
            backend = (ADDON.getSetting("chrome_audio_backend") or "auto").strip() or "auto"
            force_unmute = (ADDON.getSetting("chrome_force_unmute") or "true").lower()
            device = (ADDON.getSetting("chrome_audio_device") or "").strip()
            try:
                from . import audio as audio_mod

                vol, muted = audio_mod.read_kodi_volume()
                if not device:
                    device, _lab = audio_mod.resolve_output_device()
            except Exception:
                vol, muted = 100, False
            rows.extend(
                [
                    (_L(30160, "Chrome audio backend"), backend, "chrome_audio_backend"),
                    (
                        _L(30161, "Force unmute / autoplay"),
                        "on" if force_unmute in ("true", "1", "yes", "on") else "off",
                        "chrome_force_unmute",
                    ),
                    (
                        _L(30162, "Audio device override (empty = Kodi)"),
                        device or _L(30252, "Kodi default"),
                        "chrome_audio_device",
                    ),
                    (_L(30253, "Kodi volume"), f"{vol}%", "chrome_volume"),
                    (_L(30254, "Mute"), "on" if muted else "off", "chrome_mute"),
                ]
            )
        elif section == "runtime":
            from . import quality as quality_mod

            angle = (ADDON.getSetting("desktop_angle") or "auto").strip() or "auto"
            auto_dl = (ADDON.getSetting("runtime_auto_download") or "true").lower()
            soft_res = (ADDON.getSetting("soft_render_scale") or "960x540").strip() or "960x540"
            qpref = quality_mod.profile_setting()
            qlast = (ADDON.getSetting("quality_auto_last") or "").strip()
            qdisp = qpref
            if qpref == "auto" and qlast:
                qdisp = f"auto → {qlast}"
            rows.extend(
                [
                    (_L(30195, "Quality profile"), qdisp, "quality_profile"),
                    (_L(30196, "Desktop ANGLE"), angle, "desktop_angle"),
                    (_L(30197, "Soft GPU resolution"), soft_res, "soft_render_scale"),
                    (
                        _L(30198, "Auto-download runtime"),
                        "on" if auto_dl in ("true", "1", "yes", "on") else "off",
                        "runtime_auto_download",
                    ),
                    (
                        _L(30140, "Install / update game runtime"),
                        _L(30199, "OK = download CFT"),
                        "install_runtime",
                    ),
                    (
                        _L(30270, "Show last game error"),
                        _L(30271, "engine.log / last_error"),
                        "show_last_error",
                    ),
                    (_L(30145, "CDP port"), ADDON.getSetting("cdp_port") or "9222", "cdp_port"),
                ]
            )
        elif section == "about":
            rev = ""
            if self.sitemap and self.sitemap.game and self.sitemap.game.get("rev"):
                rev = str(self.sitemap.game.get("rev"))
            tag = port.tag if port else "nfsu2.xyz"
            return [
                (_L(30280, "Game port"), port.display_name if port else tag, "select_port"),
                (_L(30243, "Game"), tag, ""),
                (_L(30250, "Add-on"), f"rev {rev or '—'}", ""),
                (_L(30137, "Settings"), f"{len(CATALOG)} keys", ""),
                (_L(30138, "Discord"), _L(30251, "community help"), ""),
            ]

        # Generic non-ug2 port: keep Play/Runtime/About lean
        if port is not None and getattr(port, "family", "ug2") != "ug2":
            if section not in ("play", "runtime", "about", "audio"):
                rows.append(
                    (
                        _L(30277, "Open on site"),
                        port.site_url,
                        f"open:#{section}" if getattr(port, "hash_sections", False) else "launch_play",
                    )
                )
                return rows

        for key in section_keys(section):
            if key not in CATALOG:
                continue
            val = prof.get(key)
            if key == "language" and not val:
                val = ADDON.getSetting("language_pref") or ""
            if key == "fps" and not val:
                val = ADDON.getSetting("fps_pref") or ""
            if key == "gamepad_deadzone" and not val:
                val = ADDON.getSetting("gamepad_deadzone") or ""
            if key == "roam_name" and not val:
                val = ADDON.getSetting("roam_name") or ""
            display = (val or "—").strip() or "—"
            if len(display) > 36:
                display = display[:33] + "…"
            rows.append((label_for(key), display, key))
        return rows

    def _fill_section(self, section: str, *, preserve_focus: bool = False) -> None:
        if section == "saves":
            section = "cloud"
        prev_pos = 0
        if preserve_focus:
            try:
                prev_pos = self.getControl(CONTENT_LIST).getSelectedPosition()
            except Exception:
                prev_pos = 0
        self.section = section or "play"
        titles = {
            "play": _L(30240, "Play"),
            "cloud": _L(30241, "Cloud"),
            "online": _L(30102, "Online"),
            "friends": _L(30103, "Friends"),
            "crews": _L(30104, "Crews"),
            "music": _L(30105, "Music"),
            "graphics": _L(30242, "Graphics"),
            "game": _L(30243, "Game"),
            "audio": _L(30244, "Audio"),
            "mods": _L(30245, "Mods"),
            "controls": _L(30246, "Controller"),
            "runtime": _L(30247, "Runtime"),
            "about": _L(30248, "Info"),
        }
        # Prefer live localized site titles when present
        if self.sitemap and self.section in (self.sitemap.sections or {}):
            live_title = self.sitemap.sections[self.section].title
            if live_title:
                titles[self.section] = live_title
        hints = {
            "play": _L(30260, "Start + roam/online. OK = edit / cycle values."),
            "cloud": _L(30261, "Cloud seed + online/roam options from nfsu2.xyz."),
            "online": _L(30281, "Online options from the live site menu."),
            "friends": _L(30282, "Friends — managed on the live site."),
            "crews": _L(30283, "Crews — managed on the live site."),
            "music": _L(30284, "Music / playlist options from the site."),
            "graphics": _L(30262, "Full graphics (fps, resolution, HUD, snow…)."),
            "game": _L(30263, "Game / intro options from nfsu2.xyz."),
            "audio": _L(30264, "Game audio + Chrome backend (Pulse/ALSA) for Chromebook."),
            "mods": _L(30265, "All mod flags from the site."),
            "controls": _L(30266, "Controller, deadzone, key and button mapping."),
            "runtime": _L(30267, "Quality profile, ANGLE, soft resolution, CFT."),
            "about": _L(30268, "Fan client · full settings catalog."),
        }
        if self.sitemap and self.section in (self.sitemap.sections or {}):
            live_hint = self.sitemap.sections[self.section].hint
            if live_hint:
                hints[self.section] = live_hint
        try:
            self.getControl(LBL_TITLE).setLabel(_bi(titles.get(self.section, self.section)))
        except Exception:
            pass
        try:
            # Fixed-height label (not textbox) — avoids shoving the frost panel
            self.getControl(LBL_HINT).setLabel(hints.get(self.section, ""))
        except Exception:
            try:
                self.getControl(LBL_HINT).setText(hints.get(self.section, ""))
            except Exception:
                pass

        rows = self._rows_for(self.section)
        self._filling = True
        try:
            ctrl = self.getControl(CONTENT_LIST)
            ctrl.reset()
            self._content_actions = []
            for label, label2, action in rows:
                li = xbmcgui.ListItem(
                    label=_italic(label),
                    label2=_italic(label2) if label2 else "",
                )
                ctrl.addItem(li)
                self._content_actions.append(action)
            if preserve_focus and rows:
                try:
                    ctrl.selectItem(min(max(prev_pos, 0), len(rows) - 1))
                except Exception:
                    pass
        finally:
            self._filling = False

    def onAction(self, action) -> None:  # noqa: N802
        aid = action.getId()
        if aid in (10, 92, 13):
            self.close()
            return
        # Do NOT rebuild content on every left/right — that made the menu "gonić".
        # Content follows the focused tab only when selection settles (ACTION_SELECT / onClick).
        if aid in (1, 2) and not self._filling:  # left / right
            try:
                if self.getFocusId() == NAV_LIST:
                    li = self.getControl(NAV_LIST).getSelectedItem()
                    if li:
                        sec = li.getProperty("section") or "play"
                        if sec != self.section:
                            # Update header immediately; rebuild list once without stealing focus
                            self._fill_section(sec, preserve_focus=False)
                            self.setFocusId(NAV_LIST)
            except Exception:
                pass

    def onClick(self, control_id: int) -> None:  # noqa: N802
        if control_id == NAV_LIST:
            li = self.getControl(NAV_LIST).getSelectedItem()
            if li:
                self._fill_section(li.getProperty("section") or "play")
                try:
                    self.setFocusId(CONTENT_LIST)
                except Exception:
                    pass
            return
        if control_id == CONTENT_LIST:
            self._activate_content()
            return
        if control_id == BTN_PLAY:
            self._launch(auto_play=True)
            return
        if control_id == BTN_MENU:
            self._select_nav("cloud")
            return
        if control_id == BTN_REFRESH:
            self.reload(force_players=True)
            xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"),
                _L(30278, "Menu refreshed from site"),
                xbmcgui.NOTIFICATION_INFO,
                2000,
            )
            return
        if control_id == BTN_SETTINGS:
            # Never open Kodi Addon Settings — jump to Runtime section
            self._select_nav("runtime")
            return

    def _select_nav(self, section: str) -> None:
        self._fill_section(section)
        try:
            nav = self.getControl(NAV_LIST)
            for i in range(nav.size()):
                it = nav.getListItem(i)
                if it and (it.getProperty("section") or "") == section:
                    nav.selectItem(i)
                    break
            self.setFocusId(CONTENT_LIST)
        except Exception:
            pass

    def _activate_content(self) -> None:
        idx = self.getControl(CONTENT_LIST).getSelectedPosition()
        if idx < 0 or idx >= len(self._content_actions):
            return
        action = self._content_actions[idx]
        if not action:
            return
        if action == "launch_play":
            self._launch(auto_play=True)
            return
        if action == "select_port":
            self._select_port()
            return
        if action.startswith("open:#"):
            sec = action.split(":", 1)[1].lstrip("#") or "play"
            self._launch(auto_play=False, section=sec)
            return
        if action == "edit_cloud_seed":
            self._edit_cloud_seed()
            return
        if action == "install_runtime":
            self._install_runtime()
            return
        if action == "show_last_error":
            self._show_last_error()
            return
        if action == "desktop_angle":
            self._cycle_addon("desktop_angle", ANGLE_OPTS)
            return
        if action == "soft_render_scale":
            self._cycle_addon("soft_render_scale", SOFT_RES_OPTS)
            return
        if action == "quality_profile":
            self._cycle_addon("quality_profile", QUALITY_OPTS)
            try:
                from . import quality as quality_mod

                quality_mod.apply_quality_profile(
                    force_profile=ADDON.getSetting("quality_profile") or "auto"
                )
            except Exception:
                pass
            self._fill_section(self.section, preserve_focus=True)
            return
        if action == "chrome_audio_backend":
            self._cycle_addon("chrome_audio_backend", ["auto", "pulse", "alsa"])
            return
        if action == "chrome_force_unmute":
            self._toggle_addon_bool("chrome_force_unmute")
            return
        if action == "chrome_audio_device":
            self._edit_audio_device()
            return
        if action == "chrome_volume":
            self._cycle_volume()
            return
        if action == "chrome_mute":
            self._toggle_mute()
            return
        if action == "pad_preset":
            self._cycle_addon("pad_preset", PAD_PRESETS)
            return
        if action == "gamepad_deadzone":
            self._cycle_addon("gamepad_deadzone", DEADZONE_OPTS, also_profile="gamepad_deadzone")
            return
        if action == "runtime_auto_download":
            self._toggle_addon_bool("runtime_auto_download")
            return
        if action == "cdp_port":
            self._edit_cdp_port()
            return
        if action == "roam_name":
            self._edit_roam_name()
            return
        # Full catalog key — in-menu cycle / select / text
        self._edit_key(action)

    def _select_port(self) -> None:
        from . import ports

        choices = ports.port_choices()
        labels = [lab for _pid, lab in choices]
        cur = ports.get_port().id
        pre = 0
        for i, (pid, _lab) in enumerate(choices):
            if pid == cur:
                pre = i
                break
        idx = xbmcgui.Dialog().select(_L(30280, "Game port"), labels, preselect=pre)
        if idx < 0:
            return
        port = ports.set_active_port(choices[idx][0])
        try:
            from . import site as site_mod

            site_mod.clear_cache()
        except Exception:
            pass
        self.section = "play"
        self.reload(force_players=True)
        xbmcgui.Dialog().notification(
            ADDON.getAddonInfo("name"),
            port.display_name,
            xbmcgui.NOTIFICATION_INFO,
            2000,
        )

    def _cycle_addon(
        self, setting_id: str, options: List[str], *, also_profile: Optional[str] = None
    ) -> None:
        cur = (ADDON.getSetting(setting_id) or options[0]).strip().lower()
        try:
            idx = options.index(cur)
        except ValueError:
            idx = 0
        nxt = options[(idx + 1) % len(options)]
        _safe_set(setting_id, nxt)
        if also_profile:
            get_profile().set(also_profile, nxt)
        self._fill_section(self.section, preserve_focus=True)
        xbmcgui.Dialog().notification(
            ADDON.getAddonInfo("name"), f"{setting_id} = {nxt}", xbmcgui.NOTIFICATION_INFO, 1500
        )

    def _toggle_addon_bool(self, setting_id: str) -> None:
        raw = (ADDON.getSetting(setting_id) or "true").lower()
        on = raw not in ("true", "1", "yes", "on")
        _safe_set(setting_id, "true" if on else "false")
        self._fill_section(self.section, preserve_focus=True)

    def _edit_audio_device(self) -> None:
        dialog = xbmcgui.Dialog()
        cur = (ADDON.getSetting("chrome_audio_device") or "").strip()
        value = dialog.input(
            _L(30162, "Audio device override (empty = Kodi)"),
            cur,
            type=xbmcgui.INPUT_ALPHANUM,
        )
        if value is None:
            return
        _safe_set("chrome_audio_device", value.strip())
        self._fill_section(self.section, preserve_focus=True)

    def _cycle_volume(self) -> None:
        steps = [0, 20, 40, 50, 60, 70, 80, 90, 100]
        try:
            from . import audio as audio_mod

            vol, muted = audio_mod.read_kodi_volume()
            # nearest step then +1
            nearest = min(range(len(steps)), key=lambda i: abs(steps[i] - int(vol)))
            nxt = steps[(nearest + 1) % len(steps)]
            audio_mod.apply_volume_to_sink("@DEFAULT_SINK@", nxt, muted)
            try:
                xbmc.executebuiltin(f"SetVolume({nxt})")
            except Exception:
                pass
            self._fill_section(self.section, preserve_focus=True)
            xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"),
                f"{_L(30253, 'Kodi volume')} {nxt}%",
                xbmcgui.NOTIFICATION_INFO,
                1200,
            )
        except Exception as exc:
            xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"), str(exc), xbmcgui.NOTIFICATION_WARNING, 2500
            )

    def _toggle_mute(self) -> None:
        try:
            from . import audio as audio_mod

            vol, muted = audio_mod.adjust_volume(0, toggle_mute=True)
            self._fill_section(self.section, preserve_focus=True)
            xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"),
                f"{_L(30254, 'Mute') if muted else _L(30253, 'Kodi volume')} ({vol}%)",
                xbmcgui.NOTIFICATION_INFO,
                1200,
            )
        except Exception as exc:
            xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"), str(exc), xbmcgui.NOTIFICATION_WARNING, 2500
            )

    def _toggle_gamepad(self) -> None:
        from . import padmap

        on = not padmap.pad_enabled()
        _safe_set("gamepad_pref", "true" if on else "false")
        get_profile().set("gamepad", "on" if on else "off")
        self._fill_section(self.section, preserve_focus=True)

    def _edit_cdp_port(self) -> None:
        dialog = xbmcgui.Dialog()
        cur = ADDON.getSetting("cdp_port") or "9222"
        value = dialog.input(_L(30145, "CDP port"), cur, type=xbmcgui.INPUT_NUMERIC)
        if value is None or value == "":
            return
        _safe_set("cdp_port", str(int(value)))
        self._fill_section(self.section, preserve_focus=True)

    def _edit_roam_name(self) -> None:
        dialog = xbmcgui.Dialog()
        cur = ADDON.getSetting("roam_name") or get_profile().get("roam_name") or ""
        value = dialog.input(_L(30200, "Freeroam name"), cur, type=xbmcgui.INPUT_ALPHANUM)
        if value is None:
            return
        _safe_set("roam_name", value.strip())
        get_profile().set("roam_name", value.strip())
        self._fill_section(self.section, preserve_focus=True)

    def _show_last_error(self) -> None:
        """Surface engine/last_error + path to engine.log (no SSH needed)."""
        from . import engine as engine_mod

        dialog = xbmcgui.Dialog()
        err = (engine_mod.read_last_error(1800) or "").strip()
        log_path = engine_mod.engine_log_path()
        if not err:
            dialog.ok(
                _L(30270, "Show last game error"),
                _L(
                    30272,
                    "No saved error yet.\nAfter a failed Play, open this again.\n\nLog:\n{0}",
                ).replace("{0}", log_path),
            )
            return
        dialog.ok(
            _L(30270, "Show last game error"),
            err[:900] + (f"\n\nLog: {log_path}" if log_path else ""),
        )

    def _install_runtime(self) -> None:
        dialog = xbmcgui.Dialog()
        dialog.notification(
            ADDON.getAddonInfo("name"),
            _L(30190, "Repairing Chrome for Testing…"),
            xbmcgui.NOTIFICATION_INFO,
            2000,
        )
        try:
            from . import runtime as runtime_mod

            path = runtime_mod.ensure_runtime(force_download=True)
            dialog.ok(
                _L(30247, "Runtime"),
                f"OK\n{path}" if path else _L(30132, "Could not start the game session."),
            )
        except Exception as exc:
            dialog.ok(_L(30247, "Runtime"), str(exc))
        self._fill_section(self.section, preserve_focus=True)

    def _edit_cloud_seed(self) -> None:
        from .profile import seed_word_tokens, validate_cloud_seed

        dialog = xbmcgui.Dialog()
        current = read_cloud_seed()
        value = dialog.input(
            _L(30211, "8-word passphrase from nfsu2.xyz Saves — only way back to cloud data"),
            current,
            type=xbmcgui.INPUT_ALPHANUM,
        )
        if value is None:
            return
        _canon, err = validate_cloud_seed(value)
        write_cloud_seed(value)
        words = len(seed_word_tokens(value))
        if err:
            dialog.notification(ADDON.getAddonInfo("name"), err, xbmcgui.NOTIFICATION_WARNING, 4500)
        else:
            dialog.notification(
                ADDON.getAddonInfo("name"),
                _L(30274, "OK ({0} words, …{1})")
                .replace("{0}", str(words))
                .replace("{1}", ""),
                xbmcgui.NOTIFICATION_INFO,
                3000,
            )
        self._fill_section(self.section, preserve_focus=True)
        try:
            self.getControl(LBL_FOOTER).setLabel(f"[I]Seed: {_seed_status_label()}[/I]")
        except Exception:
            pass

    def _edit_key(self, key: str) -> None:
        """In-menu edit for any catalog key — never Addon Settings."""
        prof = get_profile()
        current = prof.get(key)
        if key == "language":
            current = current or (ADDON.getSetting("language_pref") or "english")
            try:
                from . import langutil

                options = langutil.language_options()
            except Exception:
                options = resolve_options(key)
        else:
            options = resolve_options(key)
        if key == "fps":
            current = current or (ADDON.getSetting("fps_pref") or "24")

        dialog = xbmcgui.Dialog()
        if options:
            if len(options) <= 8:
                cur = (current or options[0]).strip().lower()
                try:
                    idx = [o.lower() for o in options].index(cur)
                except ValueError:
                    idx = 0
                value = options[(idx + 1) % len(options)]
            else:
                labels = [
                    f"› {o}" if o.lower() == (current or "").lower() else o for o in options
                ]
                idx = dialog.select(label_for(key), labels)
                if idx < 0:
                    return
                value = options[idx]
            prof.set(key, value)
            if key == "language":
                _safe_set("language_pref", value)
                try:
                    # User override — stop auto-follow until they re-enable it
                    _safe_set("language_follow_kodi", "false")
                except Exception:
                    pass
            if key == "fps":
                _safe_set("fps_pref", value)
            if key == "gamepad":
                _safe_set("gamepad_pref", "true" if value in ("on", "hotplug") else "false")
            if key == "gamepad_deadzone":
                _safe_set("gamepad_deadzone", value)
            if key == "roam":
                _safe_set("roam_default", "true" if value == "on" else "false")
            if key == "online":
                _safe_set("online_default", "true" if value == "on" else "false")
            if key == "fullscreen":
                _safe_set("fullscreen_pref", "true" if value == "on" else "false")
            if key == "movies":
                _safe_set("movies_pref", "true" if value == "on" else "false")
            if key == "sound":
                _safe_set("sound_pref", "true" if value == "on" else "false")
            if key == "autosave":
                _safe_set("autosave_pref", "true" if value == "on" else "false")
            if key == "seed_registry":
                _safe_set("seed_registry", "true" if value == "on" else "false")
        else:
            value = dialog.input(label_for(key), current or "", type=xbmcgui.INPUT_ALPHANUM)
            if value is None:
                return
            prof.set(key, value)
            if key == "roam_name":
                _safe_set("roam_name", value.strip())

        self._fill_section(self.section, preserve_focus=True)
        dialog.notification(
            ADDON.getAddonInfo("name"),
            f"{label_for(key)} = {prof.get(key)}",
            xbmcgui.NOTIFICATION_INFO,
            1500,
        )

    def _launch(self, auto_play: bool = True, section: Optional[str] = None) -> None:
        from . import session
        from .profile import sync_addon_settings_into_profile

        try:
            from . import langutil

            langutil.ensure_game_language()
        except Exception:
            pass
        sync_addon_settings_into_profile(get_profile())
        try:
            from . import quality as quality_mod

            quality_mod.ensure_before_launch()
        except Exception:
            pass
        seed = read_cloud_seed()
        if seed:
            write_cloud_seed(seed)

        sec = section or ("play" if auto_play else self.section)
        if sec in ("cloud", "runtime", "about", "audio"):
            sec = "play"
        ok, msg = session.play_game(
            section=sec,
            auto_play=auto_play and sec in ("play", "game", "controls", ""),
        )
        if not ok:
            xbmcgui.Dialog().ok(
                _L(30240, "Play"),
                msg or _L(30132, "Could not start the game session."),
            )
        else:
            self.reload(force_players=True)


def open_main() -> None:
    try:
        from . import compat as compat_mod
        from . import gamespace
        from . import runtime as runtime_mod
        from . import session as session_mod

        gamespace.warm()
        session_mod.consume_previous_session_error()
        if runtime_mod.is_gbm_only() or os.path.isdir("/storage/.kodi"):
            compat_mod.ensure(ADDON_PATH)
    except Exception as exc:
        xbmc.log(f"[nfsu2] warm-up: {exc}", xbmc.LOGWARNING)

    xml = os.path.join(ADDON_PATH, "resources", "skins", "default", "1080i", "nfsu2-main.xml")
    if not os.path.isfile(xml):
        xbmcgui.Dialog().ok(ADDON.getAddonInfo("name"), f"Missing UI skin:\n{xml}")
        return
    try:
        win = MainWindow("nfsu2-main.xml", ADDON_PATH, "default", "1080i")
        win.doModal()
        del win
    except Exception as exc:
        xbmc.log(f"[nfsu2] WindowXML failed: {exc}", xbmc.LOGERROR)
        xbmcgui.Dialog().ok(
            ADDON.getAddonInfo("name"),
            f"Custom UI failed to open:\n{exc}\n\nReinstall the add-on zip.",
        )
