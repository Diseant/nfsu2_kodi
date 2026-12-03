# -*- coding: utf-8 -*-
"""Live client for public nfsu2.xyz pages and JSON endpoints."""

from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

USER_AGENT = "plugin.program.nfsu2/1.0 (Kodi; Underground 2 Revived bridge)"
DEFAULT_BASE = "https://nfsu2.xyz"
REQUEST_TIMEOUT = 20

# Fallback nav if HTML parse fails (mirrors current site structure).
FALLBACK_NAV: List[Tuple[str, str]] = [
    ("play", "Play"),
    ("saves", "Saves"),
    ("online", "Online"),
    ("friends", "Friends"),
    ("crews", "Crews"),
    ("music", "Music"),
    ("graphics", "Graphics"),
    ("game", "Game"),
    ("mods", "Mods"),
    ("controls", "Controls"),
    ("about", "About"),
]

_cache: Dict[str, Tuple[float, Any]] = {}


def _normalize_base(url: str) -> str:
    url = (url or DEFAULT_BASE).strip().rstrip("/")
    if not url.startswith("http"):
        url = "https://" + url
    return url


def _get_cached(key: str, ttl: float) -> Optional[Any]:
    item = _cache.get(key)
    if not item:
        return None
    ts, value = item
    if time.time() - ts > ttl:
        return None
    return value


def _set_cached(key: str, value: Any) -> Any:
    _cache[key] = (time.time(), value)
    return value


def clear_cache() -> None:
    _cache.clear()


def http_get(url: str, timeout: int = REQUEST_TIMEOUT) -> bytes:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_get_text(url: str, timeout: int = REQUEST_TIMEOUT) -> str:
    return http_get(url, timeout=timeout).decode("utf-8", errors="replace")


def http_get_json(url: str, timeout: int = REQUEST_TIMEOUT) -> Any:
    return json.loads(http_get_text(url, timeout=timeout))


class _NavParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_nav = False
        self.nav_depth = 0
        self.current_href: Optional[str] = None
        self._buf: List[str] = []
        self.items: List[Tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        if tag == "nav" and attr.get("id") == "page-nav":
            self.in_nav = True
            self.nav_depth = 1
            return
        if not self.in_nav:
            return
        if tag == "nav":
            self.nav_depth += 1
        if tag == "a":
            href = attr.get("href", "")
            m = re.match(r"^#([a-z0-9_-]+)$", href, re.I)
            if m:
                self.current_href = m.group(1).lower()
                self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self.in_nav:
            return
        if tag == "a" and self.current_href:
            label = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            # Drop "New" badges etc.
            label = re.sub(r"\bNew\b", "", label, flags=re.I).strip()
            if label:
                self.items.append((self.current_href, label))
            self.current_href = None
            self._buf = []
        if tag == "nav":
            self.nav_depth -= 1
            if self.nav_depth <= 0:
                self.in_nav = False

    def handle_data(self, data: str) -> None:
        if self.in_nav and self.current_href is not None:
            self._buf.append(data)


def parse_nav(html: str) -> List[Tuple[str, str]]:
    parser = _NavParser()
    parser.feed(html)
    # Deduplicate preserving order
    seen = set()
    out: List[Tuple[str, str]] = []
    for sec, label in parser.items:
        if sec in seen:
            continue
        seen.add(sec)
        out.append((sec, label))
    return out or list(FALLBACK_NAV)


class SiteClient:
    def __init__(self, base_url: str = DEFAULT_BASE, players_ttl: float = 20.0) -> None:
        self.base = _normalize_base(base_url)
        self.players_ttl = max(5.0, float(players_ttl))

    def url(self, path: str = "") -> str:
        path = path or ""
        if path.startswith("http"):
            return path
        if not path.startswith("/"):
            path = "/" + path if path else ""
        return self.base + path

    def deep_link(self, section: str = "play") -> str:
        section = (section or "play").lstrip("#")
        return f"{self.base}/#{section}"

    def fetch_html(self) -> str:
        return http_get_text(self.url("/"))

    def fetch_nav(self) -> List[Tuple[str, str]]:
        key = f"nav:{self.base}"
        cached = _get_cached(key, 60.0)
        if cached is not None:
            return cached
        try:
            items = parse_nav(self.fetch_html())
        except (URLError, HTTPError, TimeoutError, OSError, ValueError):
            items = list(FALLBACK_NAV)
        return _set_cached(key, items)

    def fetch_players(self, force: bool = False) -> Optional[Dict[str, Any]]:
        key = f"players:{self.base}"
        if not force:
            cached = _get_cached(key, self.players_ttl)
            if cached is not None:
                return cached
        try:
            data = http_get_json(self.url("/players"))
            if isinstance(data, dict):
                return _set_cached(key, data)
        except (URLError, HTTPError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return _get_cached(key, 3600.0)
        return None

    def fetch_changelog(self) -> List[Dict[str, Any]]:
        key = f"changelog:{self.base}"
        cached = _get_cached(key, 300.0)
        if cached is not None:
            return cached
        try:
            data = http_get_json(self.url("/changelog.json"))
            if isinstance(data, list):
                return _set_cached(key, data)
        except (URLError, HTTPError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return []
        return []

    def fetch_game_json(self) -> Optional[Dict[str, Any]]:
        key = f"game:{self.base}"
        cached = _get_cached(key, 120.0)
        if cached is not None:
            return cached
        try:
            data = http_get_json(self.url("/game.json"))
            if isinstance(data, dict):
                return _set_cached(key, data)
        except (URLError, HTTPError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return None
        return None

    def fetch_build_json(self) -> Optional[Dict[str, Any]]:
        key = f"build:{self.base}"
        cached = _get_cached(key, 120.0)
        if cached is not None:
            return cached
        try:
            data = http_get_json(self.url("/build.json"))
            if isinstance(data, dict):
                return _set_cached(key, data)
        except (URLError, HTTPError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return None
        return None
