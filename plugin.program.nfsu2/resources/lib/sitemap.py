# -*- coding: utf-8 -*-
"""Dynamic sitemap: parse live nfsu2.xyz HTML into Kodi-facing sections."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

from . import site as site_mod
from .settings_catalog import SECTIONS, label_for


@dataclass
class SectionInfo:
    id: str
    title: str
    hint: str = ""
    aria: str = ""


@dataclass
class SiteMap:
    nav: List[Tuple[str, str]] = field(default_factory=list)
    sections: Dict[str, SectionInfo] = field(default_factory=dict)
    players: Optional[dict] = None
    changelog: List[dict] = field(default_factory=list)
    game: Optional[dict] = None
    build: Optional[dict] = None
    page_title: str = "Underground 2 Revived"
    disclaimer: str = "Fan project. Not affiliated with or endorsed by Electronic Arts."
    fetched_ok: bool = False
    error: str = ""


class _SectionParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.sections: Dict[str, SectionInfo] = {}
        self._sec: Optional[str] = None
        self._capture_h2 = False
        self._capture_hint = False
        self._buf: List[str] = []
        self._in_hint_p = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        if tag in ("section", "div") and attr.get("data-sec"):
            self._sec = attr["data-sec"].lower()
            if self._sec not in self.sections:
                self.sections[self._sec] = SectionInfo(
                    id=self._sec,
                    title=self._sec.title(),
                    aria=attr.get("aria-label", ""),
                )
            return
        if not self._sec:
            return
        if tag == "h2":
            self._capture_h2 = True
            self._buf = []
        if tag == "p" and "hint" in (attr.get("class") or "").split():
            # first hint in section
            if not self.sections[self._sec].hint:
                self._in_hint_p = True
                self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2" and self._capture_h2 and self._sec:
            title = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if title:
                self.sections[self._sec].title = title
            self._capture_h2 = False
            self._buf = []
        if tag == "p" and self._in_hint_p and self._sec:
            hint = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if hint:
                self.sections[self._sec].hint = hint
            self._in_hint_p = False
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._capture_h2 or self._in_hint_p:
            self._buf.append(data)


def build_sitemap(client: Optional[site_mod.SiteClient] = None, *, force_players: bool = False) -> SiteMap:
    sm = SiteMap()
    sc = client or site_mod.SiteClient()
    try:
        from . import ports

        port = ports.get_port()
    except Exception:
        port = None
    try:
        if port is not None and not getattr(port, "dynamic_menu", True):
            # Generic ports (e.g. nfsmwo): no SPA nav — still mark ok for launch UI.
            sm.nav = [
                ("play", site_mod.localize_nav_label("play", "Play")),
                ("runtime", site_mod.localize_nav_label("runtime", "Runtime")),
                ("about", site_mod.localize_nav_label("about", "About")),
            ]
            for sid, title in sm.nav:
                sm.sections[sid] = SectionInfo(id=sid, title=title)
            sm.fetched_ok = True
            sm.page_title = getattr(port, "display_name", sm.page_title)
            return sm

        html = sc.fetch_html()
        raw_nav = site_mod.parse_nav(html)
        sm.nav = [(sid, site_mod.localize_nav_label(sid, lab)) for sid, lab in raw_nav]
        parser = _SectionParser()
        parser.feed(html)
        sm.sections = parser.sections
        # Ensure nav entries exist as sections
        for sid, title in sm.nav:
            if sid not in sm.sections:
                sm.sections[sid] = SectionInfo(id=sid, title=title)
            else:
                # Prefer localized title for Kodi UI
                sm.sections[sid].title = title
        sm.players = sc.fetch_players(force=force_players)
        sm.changelog = sc.fetch_changelog()
        sm.game = sc.fetch_game_json()
        sm.build = sc.fetch_build_json()
        sm.fetched_ok = True
    except Exception as exc:
        sm.error = str(exc)
        sm.nav = [
            (sid, site_mod.localize_nav_label(sid, lab)) for sid, lab in site_mod.FALLBACK_NAV
        ]
        for sid, title in sm.nav:
            sm.sections[sid] = SectionInfo(id=sid, title=title)
    return sm


def content_rows_for(section: str, sm: SiteMap, profile_values: Dict[str, str]) -> List[Tuple[str, str, str]]:
    """
    Rows for content list: (label, label2, action_key)
    action_key is setting key or special token.
    """
    rows: List[Tuple[str, str, str]] = []
    info = sm.sections.get(section)
    if info and info.hint:
        rows.append((info.hint, "from nfsu2.xyz", ""))

    if section == "play":
        p = sm.players or {}
        lang = profile_values.get("language") or "English"
        rows.append((f"▶  Graj — freeroam", "Startuje grę (bez lobby strony)", "open:#play"))
        rows.append((f"Język: {lang}", "Wybierz język gry · OK", "language"))
        rows.append((f"{p.get('players', '–')} graczy łącznie", "na żywo", ""))
        rows.append((f"{p.get('roam', '–')} w free roam", "na żywo", ""))
        rows.append((f"{p.get('online', '–')} w Online", "na żywo", ""))
        rows.append((f"Free roam: {profile_values.get('roam', 'on')}", "włącz / wyłącz", "roam"))
        rows.append((f"Online: {profile_values.get('online', 'on')}", "włącz / wyłącz", "online"))
        rows.append((f"Nick: {profile_values.get('roam_name') or '—'}", "widoczny w free roam", "roam_name"))
        if sm.game:
            rows.append((f"Build gry: {sm.game.get('rev', '?')}", "game.json", ""))
        return rows

    if section == "about":
        rows.append((sm.disclaimer, "", ""))
        if sm.build:
            rows.append((f"Page build {sm.build.get('page')}", "build.json", ""))
        for entry in (sm.changelog or [])[:8]:
            date = entry.get("date", "")
            commit = entry.get("commit", "")
            changes = entry.get("changes") or []
            summary = ""
            if changes and isinstance(changes[0], list) and changes[0]:
                summary = str(changes[0][0])
            rows.append((f"{date} {commit}".strip(), summary or "changelog", ""))
        return rows

    if section == "saves":
        rows.append(
            (
                "Zapisy w chmurze — 8-słowna fraza",
                "Mapowana do gry przy każdym Graj",
                "edit_cloud_seed",
            )
        )
        rows.append(
            (
                f"Autosave: {profile_values.get('autosave') or '—'}",
                "ustawienia gry",
                "autosave",
            )
        )
        rows.append(
            (
                f"Seed registry: {profile_values.get('seed_registry') or '—'}",
                "settings.ini",
                "seed_registry",
            )
        )
        return rows

    if section in ("friends", "crews"):
        hint = (info.hint if info else "") or "Managed with your live session on nfsu2.xyz"
        rows.append((hint, "", ""))
        rows.append((f"Open {section} on site", "applies settings.ini then opens section", f"open:#{section}"))
        return rows

    if section == "music":
        for key in ("songs", "race_music", "sound"):
            rows.append((f"{label_for(key)}: {profile_values.get(key) or '—'}", "settings.ini", key))
        rows.append(("Open playlist picker on site", "", "open:#music"))
        return rows

    keys = SECTIONS.get(section, [])
    if keys:
        # Language first in Game section — large, obvious picker on TV
        ordered = list(keys)
        if section == "game" and "language" in ordered:
            ordered.remove("language")
            ordered.insert(0, "language")
            rows.append(
                (
                    f"Język gry: {profile_values.get('language') or 'English'}",
                    "OK = wybór z listy",
                    "language",
                )
            )
            ordered = [k for k in ordered if k != "language"]
        for key in ordered:
            val = profile_values.get(key) or "—"
            nice = "Język" if key == "language" else label_for(key)
            rows.append((f"{nice}: {val}", "OK = zmień", key))
        return rows

    rows.append((f"Open #{section}", "site section", f"open:#{section}"))
    return rows
