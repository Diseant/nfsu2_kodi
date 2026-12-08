# -*- coding: utf-8 -*-
"""Local settings.ini profile for the Kodi plugin (injected into nfsu2.xyz on Play)."""

from __future__ import annotations

import os
import re
from typing import Dict, Iterable, List, Optional, Tuple

import xbmcaddon
import xbmcvfs

from .settings_catalog import CATALOG, DEFAULTS, label_for

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")

_HEADER = (
    "# Managed by plugin.program.nfsu2 — Underground 2 Revived\n"
    "# Synced into nfsu2.xyz on Play. Freeroam uses roam = on.\n"
)


def addon_data_dir() -> str:
    path = xbmcvfs.translatePath(f"special://profile/addon_data/{ADDON_ID}/")
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def settings_ini_path() -> str:
    return os.path.join(addon_data_dir(), "settings.ini")


def _normalize_bool(kind: str, value: str) -> str:
    """Normalize to settings.ini on/off. boolInv is env-only (NOSOUND); file stays user-facing."""
    v = (value or "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return "on"
    if v in ("0", "false", "no", "off"):
        return "off"
    return value.strip()


def parse_ini(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;[":
            continue
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().lower()
        val = val.strip()
        if key:
            out[key] = val
    return out


def format_ini(values: Dict[str, str], *, include_defaults: bool = True) -> str:
    data = dict(DEFAULTS) if include_defaults else {}
    data.update({k: v for k, v in values.items() if v is not None and str(v) != ""})
    lines = [_HEADER.rstrip(), ""]
    # Stable order: defaults first, then catalog order, then extras
    ordered: List[str] = []
    for k in DEFAULTS:
        if k in data and k not in ordered:
            ordered.append(k)
    for k in CATALOG:
        if k in data and k not in ordered:
            ordered.append(k)
    for k in sorted(data):
        if k not in ordered:
            ordered.append(k)
    for key in ordered:
        lines.append(f"{key} = {data[key]}")
    lines.append("")
    return "\n".join(lines)


class Profile:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or settings_ini_path()
        self.values: Dict[str, str] = {}
        self.load()

    def load(self) -> None:
        # Do not seed gameplay toggles — only keys the user (or first-run seed) wrote
        self.values = {}
        if os.path.isfile(self.path):
            try:
                with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                    self.values.update(parse_ini(fh.read()))
            except OSError:
                pass
        else:
            # First run: minimal playable seed only (sound + fps), no roam/online/snow
            self.values = {"sound": "on", "fps": "30", "gamepad": "on"}
            self.save()

    def save(self) -> None:
        parent = os.path.dirname(self.path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(self.to_ini())

    def to_ini(self) -> str:
        # Never expand DEFAULTS into the injected ini (that auto-toggled site options)
        return format_ini(self.values, include_defaults=False)

    def get(self, key: str, default: str = "") -> str:
        if key in self.values:
            return self.values[key]
        if key in DEFAULTS:
            return DEFAULTS[key]
        return default

    def set(self, key: str, value: str, *, persist: bool = True) -> None:
        key = key.strip().lower()
        meta = CATALOG.get(key) or {}
        kind = meta.get("kind") or ""
        if kind in ("bool", "boolInv"):
            value = _normalize_bool(kind, value)
        else:
            value = (value or "").strip()
        if value == "":
            self.values.pop(key, None)
        else:
            self.values[key] = value
        if persist:
            self.save()

    def display(self, key: str) -> str:
        return f"{label_for(key)}: {self.get(key) or '—'}"

    def items_for(self, keys: Iterable[str]) -> List[Tuple[str, str, str]]:
        """Return (key, label, value) triples."""
        out = []
        for key in keys:
            out.append((key, label_for(key), self.get(key)))
        return out


def normalize_cloud_seed(raw: str) -> str:
    """
    Preserve user passphrase exactly (hyphens kept).
    Only trim outer whitespace — never destroy '-' or word separators.
    """
    return (raw or "").strip()


def seed_word_tokens(raw: str) -> List[str]:
    """Tokenize like nfsu2.xyz Si(): lowercase, split non-alnum, strip nfsu2-xyz prefix."""
    parts = [p for p in re.split(r"[^a-z0-9]+", (raw or "").lower()) if p]
    if len(parts) >= 2 and parts[0] == "nfsu2" and parts[1] == "xyz":
        return parts[2:]
    return parts


def format_cloud_seed(raw: str) -> str:
    """Canonical nfsu2-xyz-<8 words> form when input is valid; else trimmed original."""
    words = seed_word_tokens(raw)
    if len(words) == 8:
        return "nfsu2-xyz-" + "-".join(words)
    return normalize_cloud_seed(raw)


def validate_cloud_seed(raw: str) -> Tuple[str, str]:
    """
    Return (canonical_seed, error_message).
    Site expects: nfsu2-xyz + exactly 8 dictionary words.
    """
    text = normalize_cloud_seed(raw)
    if not text:
        return "", "Wpisz hasło cloud (8 słów)"
    words = seed_word_tokens(text)
    if len(words) != 8:
        return "", f"Hasło cloud: 8 słów po nfsu2-xyz (jest {len(words)})"
    return "nfsu2-xyz-" + "-".join(words), ""


def seed_inject_variants(raw: str) -> List[str]:
    """Exact seed first; optional space/hyphen twin for site compatibility (non-destructive)."""
    s = format_cloud_seed(raw) or normalize_cloud_seed(raw)
    if not s:
        return []
    out = [s]
    if "-" in s and " " not in s:
        twin = " ".join(p for p in s.split("-") if p)
        if twin and twin != s:
            out.append(twin)
    elif " " in s and "-" not in s:
        twin = "-".join(s.split())
        if twin and twin != s:
            out.append(twin)
    return out


def read_cloud_seed() -> str:
    """Cloud seed from addon setting — exact user string."""
    return normalize_cloud_seed(ADDON.getSetting("cloud_seed") or "")


def write_cloud_seed(value: str) -> str:
    """Persist cloud seed in canonical nfsu2-xyz-… form when valid.

    On valid seed: mark mapped for next Play, restore cached nick into addon UI if known.
    Full cloud vault unlock still happens in the engine CDP path (needs Chrome).
    """
    canon, err = validate_cloud_seed(value)
    norm = canon if canon else normalize_cloud_seed(value)
    ADDON.setSetting("cloud_seed", norm)
    eng = os.path.join(addon_data_dir(), "engine")
    try:
        os.makedirs(eng, exist_ok=True)
        with open(os.path.join(eng, "cloud_seed.txt"), "w", encoding="utf-8") as fh:
            fh.write(norm)
        status = os.path.join(eng, "cloud_seed_status.txt")
        if err:
            with open(status, "w", encoding="utf-8") as fh:
                fh.write(err + "\n")
        else:
            if os.path.isfile(status):
                try:
                    os.unlink(status)
                except OSError:
                    pass
            # Seed validated → ready for vault unlock on Play
            try:
                with open(os.path.join(eng, "cloud_seed_mapped.txt"), "w", encoding="utf-8") as fh:
                    fh.write(norm + "\n")
            except OSError:
                pass
            # Restore nick from previous unlock of this seed (if any)
            try:
                nick_path = os.path.join(eng, "cloud_nick.txt")
                seed_nick = os.path.join(eng, "cloud_seed_nick.txt")
                nick = ""
                if os.path.isfile(seed_nick):
                    line = open(seed_nick, "r", encoding="utf-8", errors="replace").readline().strip()
                    if "|" in line:
                        s, n = line.split("|", 1)
                        if s.strip() == norm and n.strip():
                            nick = n.strip()
                if not nick and os.path.isfile(nick_path):
                    nick = open(nick_path, "r", encoding="utf-8", errors="replace").readline().strip()
                if nick and nick.upper() != "EMPTY":
                    write_roam_name(nick)
            except OSError:
                pass
            # Push seed + known nick into settings.ini immediately (site reads on Play)
            try:
                sync_addon_settings_into_profile()
            except Exception:
                pass
    except OSError:
        pass
    return norm


def bind_cloud_nick_to_seed(nick: str, seed: Optional[str] = None) -> None:
    """Remember which nick belongs to which seed for instant UI map on re-entry."""
    n = (nick or "").strip()
    if not n or n.upper() == "EMPTY":
        return
    s = (seed or read_cloud_seed() or "").strip()
    write_roam_name(n)
    try:
        eng = os.path.join(addon_data_dir(), "engine")
        os.makedirs(eng, exist_ok=True)
        with open(os.path.join(eng, "cloud_nick.txt"), "w", encoding="utf-8") as fh:
            fh.write(n + "\n")
        if s:
            with open(os.path.join(eng, "cloud_seed_nick.txt"), "w", encoding="utf-8") as fh:
                fh.write(f"{s}|{n}\n")
    except OSError:
        pass


def write_roam_name(name: str) -> None:
    """Persist freeroam nick into addon setting + settings.ini after cloud profile loads."""
    nick = (name or "").strip()
    if not nick or nick.upper() == "EMPTY":
        return
    try:
        ADDON.setSetting("roam_name", nick)
    except Exception:
        pass
    try:
        prof = get_profile()
        prof.set("roam_name", nick, persist=True)
    except Exception:
        pass


def sync_addon_settings_into_profile(prof: Optional[Profile] = None) -> Profile:
    """
    Mirror Kodi addon settings (Play / Cloud / Graphics / Game) into settings.ini
    so the site + freeroam see the same values as the plugin UI.
    """
    import xbmc

    prof = prof or get_profile()
    mapping = {
        "roam_name": "roam_name",
        "license_plate": "license_plate",
        "language_pref": "language",
        "fps_pref": "fps",
    }
    bool_map = {
        "roam_default": ("roam", True),
        "online_default": ("online", True),
        "fullscreen_pref": ("fullscreen", True),
        "movies_pref": ("movies", True),
        "sound_pref": ("sound", True),
        "autosave_pref": ("autosave", True),
        "seed_registry": ("seed_registry", True),
    }
    written: List[str] = []
    for setting_id, ini_key in mapping.items():
        val = (ADDON.getSetting(setting_id) or "").strip()
        if val:
            # nfsu2.xyz language enum is lowercase (polish, english, …)
            if ini_key == "language":
                try:
                    from . import langutil

                    val = langutil.normalize_game_language(val) or val.lower()
                except Exception:
                    val = val.lower()
            prof.set(ini_key, val, persist=False)
            written.append(f"{ini_key}={prof.get(ini_key)}")
    for setting_id, (ini_key, _default_on) in bool_map.items():
        raw = (ADDON.getSetting(setting_id) or "").strip().lower()
        if raw == "":
            # Empty = leave prior / cloud value alone — never auto-toggle
            continue
        on = raw in ("true", "1", "yes", "on")
        prof.set(ini_key, "on" if on else "off", persist=False)
        written.append(f"{ini_key}={prof.get(ini_key)}")
    # Gamepad only when user set the plugin toggle
    gp_raw = (ADDON.getSetting("gamepad_pref") or "").strip().lower()
    if gp_raw in ("false", "0", "no", "off"):
        prof.set("gamepad", "off", persist=False)
        written.append("gamepad=off")
    elif gp_raw in ("true", "1", "yes", "on"):
        prof.set("gamepad", "on", persist=False)
        written.append("gamepad=on")
    dz = (ADDON.getSetting("gamepad_deadzone") or "").strip()
    if dz:
        prof.set("gamepad_deadzone", dz, persist=False)
        written.append(f"gamepad_deadzone={dz}")
    # Soft Chromebook: quality profiler baseline (never invent snow/on)
    try:
        from . import quality as quality_mod

        qprof, applied = quality_mod.apply_quality_profile(persist_addon=True)
        for k, v in applied.items():
            written.append(f"{k}={v}({qprof})")
    except Exception:
        try:
            from . import runtime as runtime_mod

            soft = runtime_mod.is_chromebook() or runtime_mod.needs_software_gpu()
        except Exception:
            soft = False
        if soft and not (ADDON.getSetting("fps_pref") or "").strip():
            if (prof.get("fps") or "").strip().lower() in ("", "auto", "120", "240", "uncapped"):
                prof.set("fps", "24", persist=False)
                written.append("fps=24(soft-default)")
    # Explicit snow off unless user opted in
    snow = (prof.values.get("snow") or "").strip().lower()
    if snow not in ("on", "1", "true", "yes"):
        prof.set("snow", "off", persist=False)
        written.append("snow=off(policy)")
    # Always persist language lowercase even if already set from older ini
    lang = (prof.get("language") or "").strip()
    if lang and lang != lang.lower():
        prof.set("language", lang.lower(), persist=False)
        written.append(f"language={prof.get('language')}")
    # If addon roam_name empty, restore from previous cloud unlock cache
    if not (prof.get("roam_name") or "").strip():
        nick = read_cached_cloud_nick()
        if nick:
            prof.set("roam_name", nick, persist=False)
            written.append(f"roam_name={nick}")
            try:
                ADDON.setSetting("roam_name", nick)
            except Exception:
                pass
    prof.save()
    xbmc.log(
        f"[nfsu2] settings sync → settings.ini: {', '.join(written) or '(defaults only)'}",
        xbmc.LOGINFO,
    )
    return prof


def read_cached_cloud_nick() -> str:
    """Nick from last successful vault unlock (engine/cloud_nick.txt or seed binding)."""
    eng = os.path.join(addon_data_dir(), "engine")
    seed = read_cloud_seed()
    try:
        bind = os.path.join(eng, "cloud_seed_nick.txt")
        if seed and os.path.isfile(bind):
            line = open(bind, "r", encoding="utf-8", errors="replace").readline().strip()
            if "|" in line:
                s, n = line.split("|", 1)
                if s.strip() == seed and n.strip():
                    return n.strip()
    except OSError:
        pass
    try:
        path = os.path.join(eng, "cloud_nick.txt")
        if os.path.isfile(path):
            n = open(path, "r", encoding="utf-8", errors="replace").readline().strip()
            if n and n.upper() != "EMPTY":
                return n
    except OSError:
        pass
    return ""


def ensure_ini_has_roam_name(ini_text: str, nick: str = "") -> str:
    """Guarantee roam_name= is present in injected settings.ini text."""
    text = ini_text or ""
    n = (nick or "").strip() or read_cached_cloud_nick()
    if not n or n.upper() == "EMPTY":
        # Fall back to value already in text / addon setting
        m = re.search(r"(?im)^\s*roam_name\s*=\s*(.+)$", text)
        if m and m.group(1).strip():
            return text
        try:
            n = (ADDON.getSetting("roam_name") or "").strip()
        except Exception:
            n = ""
    if not n or n.upper() == "EMPTY":
        return text
    if re.search(r"(?im)^\s*roam_name\s*=", text):
        return re.sub(r"(?im)^\s*roam_name\s*=\s*.*$", f"roam_name = {n}", text)
    return text.rstrip() + f"\nroam_name = {n}\n"


def get_profile() -> Profile:
    return Profile()
