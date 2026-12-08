# -*- coding: utf-8 -*-
"""Map Kodi UI language → nfsu2.xyz / site language enums and plugin strings."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import xbmc
import xbmcaddon

ADDON = xbmcaddon.Addon()

# Live nfsu2.xyz language keys (from site main.js HEe map), lowercase.
GAME_LANGUAGE_KEYS: List[str] = [
    "english",
    "french",
    "german",
    "italian",
    "spanish",
    "dutch",
    "swedish",
    "danish",
    "finnish",
    "korean",
    "chinese",
    "japanese",
    "russian",
    "thai",
    "portuguese",
    "polish",
    "turkish",
    "hungarian",
    "ukrainian",
    "czech",
    "slovak",
    "greek",
]

# Title-case labels for in-menu pickers (match catalog style).
GAME_LANGUAGE_LABELS: Dict[str, str] = {
    "english": "English",
    "french": "French",
    "german": "German",
    "italian": "Italian",
    "spanish": "Spanish",
    "dutch": "Dutch",
    "swedish": "Swedish",
    "danish": "Danish",
    "finnish": "Finnish",
    "korean": "Korean",
    "chinese": "Chinese",
    "japanese": "Japanese",
    "russian": "Russian",
    "thai": "Thai",
    "portuguese": "Portuguese",
    "polish": "Polish",
    "turkish": "Turkish",
    "hungarian": "Hungarian",
    "ukrainian": "Ukrainian",
    "czech": "Czech",
    "slovak": "Slovak",
    "greek": "Greek",
}

# ISO / Kodi locale prefix → game language key.
_LOCALE_TO_GAME: List[Tuple[str, str]] = [
    ("pl", "polish"),
    ("de", "german"),
    ("fr", "french"),
    ("es", "spanish"),
    ("it", "italian"),
    ("pt", "portuguese"),
    ("nl", "dutch"),
    ("ru", "russian"),
    ("cs", "czech"),
    ("sk", "slovak"),
    ("hu", "hungarian"),
    ("sv", "swedish"),
    ("da", "danish"),
    ("fi", "finnish"),
    ("no", "english"),  # no dedicated Norwegian on site
    ("nb", "english"),
    ("nn", "english"),
    ("ja", "japanese"),
    ("ko", "korean"),
    ("zh", "chinese"),
    ("th", "thai"),
    ("tr", "turkish"),
    ("uk", "ukrainian"),
    ("el", "greek"),
    ("en", "english"),
]

# BCP47 / path codes for marketing sites (nfsmwo.com/pl, …).
_WEB_LOCALE: Dict[str, str] = {
    "polish": "pl",
    "german": "de",
    "french": "fr",
    "spanish": "es",
    "italian": "it",
    "portuguese": "pt",
    "dutch": "nl",
    "russian": "ru",
    "czech": "cs",
    "hungarian": "hu",
    "swedish": "sv",
    "danish": "da",
    "finnish": "fi",
    "japanese": "ja",
    "korean": "ko",
    "chinese": "zh",
    "thai": "th",
    "turkish": "tr",
    "ukrainian": "uk",
    "greek": "el",
    "english": "en-us",
}


def _L(string_id: int, fallback: str = "") -> str:
    try:
        text = ADDON.getLocalizedString(string_id)
        if text and not str(text).startswith("$"):
            return text
    except Exception:
        pass
    return fallback


def kodi_locale_raw() -> str:
    """Best-effort Kodi language tag (e.g. polish, pl_PL, en_GB)."""
    raw = ""
    try:
        # ISO_639_1 = 2-letter when available
        raw = xbmc.getLanguage(xbmc.ISO_639_1) or ""
    except Exception:
        raw = ""
    if not raw:
        try:
            raw = xbmc.getLanguage(0) or ""
        except Exception:
            raw = ""
    if not raw:
        try:
            raw = xbmc.getLanguage() or ""
        except Exception:
            raw = ""
    return (raw or "en").strip()


def kodi_lang_prefix() -> str:
    raw = kodi_locale_raw().lower().replace("-", "_")
    if "_" in raw:
        return raw.split("_", 1)[0]
    # Kodi sometimes returns English names
    named = {
        "polish": "pl",
        "german": "de",
        "french": "fr",
        "spanish": "es",
        "italian": "it",
        "portuguese": "pt",
        "dutch": "nl",
        "russian": "ru",
        "czech": "cs",
        "slovak": "sk",
        "hungarian": "hu",
        "swedish": "sv",
        "danish": "da",
        "finnish": "fi",
        "norwegian": "no",
        "japanese": "ja",
        "korean": "ko",
        "chinese": "zh",
        "thai": "th",
        "turkish": "tr",
        "ukrainian": "uk",
        "greek": "el",
        "english": "en",
    }
    if raw in named:
        return named[raw]
    return raw[:2] if len(raw) >= 2 else "en"


def game_language_from_kodi() -> str:
    prefix = kodi_lang_prefix()
    for code, game in _LOCALE_TO_GAME:
        if prefix == code:
            return game
    return "english"


def normalize_game_language(value: str) -> str:
    v = (value or "").strip().lower()
    if not v:
        return ""
    # Title-case catalog values
    if v in GAME_LANGUAGE_KEYS:
        return v
    for key, label in GAME_LANGUAGE_LABELS.items():
        if v == label.lower():
            return key
    return v


def language_options() -> List[str]:
    """Title-case options for dialogs / catalog."""
    return [GAME_LANGUAGE_LABELS[k] for k in GAME_LANGUAGE_KEYS]


def web_locale_code(game_lang: Optional[str] = None) -> str:
    lang = normalize_game_language(game_lang or current_game_language() or game_language_from_kodi())
    return _WEB_LOCALE.get(lang, "en-us")


def current_game_language() -> str:
    try:
        pref = (ADDON.getSetting("language_pref") or "").strip()
    except Exception:
        pref = ""
    return normalize_game_language(pref)


def follow_kodi_language() -> bool:
    try:
        raw = (ADDON.getSetting("language_follow_kodi") or "true").strip().lower()
    except Exception:
        raw = "true"
    return raw in ("", "true", "1", "yes", "on")


def ensure_game_language(*, force: bool = False) -> str:
    """
    Keep settings.ini / language_pref aligned with Kodi when follow is on
    (or when language_pref is empty).
    """
    mapped = game_language_from_kodi()
    label = GAME_LANGUAGE_LABELS.get(mapped, mapped.title())
    cur = current_game_language()
    if force or follow_kodi_language() or not cur:
        try:
            ADDON.setSetting("language_pref", label)
        except Exception:
            pass
        try:
            from .profile import get_profile

            get_profile().set("language", mapped, persist=True)
        except Exception:
            pass
        xbmc.log(f"[nfsu2] language ← Kodi ({kodi_locale_raw()}) → {mapped}", xbmc.LOGINFO)
        return mapped
    return cur or mapped


def plugin_is_polish() -> bool:
    """True when Kodi / addon UI should prefer Polish fallbacks."""
    return kodi_lang_prefix() == "pl"
