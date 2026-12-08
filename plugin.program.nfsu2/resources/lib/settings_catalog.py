# -*- coding: utf-8 -*-
"""Web-scoped nfsu2.xyz settings.ini catalog (from site schema)."""
from __future__ import annotations
from typing import Dict, List, Optional

Setting = Dict[str, Optional[str]]

CATALOG: Dict[str, Setting] = {
    'anisotropic': {"env": 'NFSU2_ANISOTROPIC', "kind": 'bool', "vals": None},
    'astc_alpha': {"env": 'NFSU2_ASTC_ALPHA', "kind": 'bool', "vals": None},
    'audio_latency': {"env": 'NFSU2_AUDIO_LATENCY', "kind": 'enum', "vals": 'interactive|balanced|playback|#'},
    'autosave': {"env": 'NFSU2_AUTOSAVE', "kind": 'bool', "vals": None},
    'background': {"env": 'NFSU2_BACKGROUND', "kind": 'enum', "vals": 'pause|run|sound'},
    'button_chat': {"env": 'NFSU2_BUTTON_CHAT', "kind": 'enum', "vals": 'rs|ls|off'},
    'button_clutch': {"env": 'NFSU2_BUTTON_CLUTCH', "kind": 'enum', "vals": 'off|lb|rb|a|b|x|y'},
    'button_cruise': {"env": 'NFSU2_BUTTON_CRUISE', "kind": 'enum', "vals": 'dup|dleft|dright|ddown|off'},
    'button_hazards': {"env": 'NFSU2_BUTTON_HAZARDS', "kind": 'enum', "vals": 'off|dup|dleft|dright|ddown'},
    'button_hold': {"env": 'NFSU2_BUTTON_HOLD', "kind": 'enum', "vals": 'ddown|dup|dleft|dright|off'},
    'button_horn': {"env": 'NFSU2_BUTTON_HORN', "kind": 'enum', "vals": 'ls|rs|off'},
    'button_look': {"env": 'NFSU2_BUTTON_LOOK', "kind": 'enum', "vals": 'auto|off'},
    'button_signal_left': {"env": 'NFSU2_BUTTON_SIGNAL_LEFT', "kind": 'enum', "vals": 'off|dleft|dright|dup|ddown'},
    'button_signal_right': {"env": 'NFSU2_BUTTON_SIGNAL_RIGHT', "kind": 'enum', "vals": 'off|dright|dleft|dup|ddown'},
    'catchup': {"env": 'NFSU2_CATCHUP', "kind": 'enum', "vals": 'original|noboost|off'},
    'cockpit': {"env": 'NFSU2_COCKPIT', "kind": 'bool', "vals": None},
    'coop': {"env": 'NFSU2_COOP', "kind": 'bool', "vals": None},
    'crash_damage': {"env": 'NFSU2_DAMAGE', "kind": 'bool', "vals": None},
    'cutscene_borders': {"env": 'NFSU2_CUTSCENE_BORDERS', "kind": 'enum', "vals": 'full|off'},
    'daytime': {"env": 'NFSU2_DAY', "kind": 'enum', "vals": 'auto|off|cycle|day|sunset'},
    'demo_fog': {"env": 'NFSU2_DEMO_FOG', "kind": 'bool', "vals": None},
    'drift_help': {"env": 'NFSU2_DRIFT_HELP', "kind": 'enum', "vals": 'off|on|easy'},
    'drone_rates': {"env": 'NFSU2_DRONE_RATES', "kind": 'raw', "vals": None},
    'engine_keep_sound': {"env": 'NFSU2_ENGINE_KEEP_SOUND', "kind": 'bool', "vals": None},
    'engine_pack': {"env": 'NFSU2_ENGINE_PACK', "kind": 'bool', "vals": None},
    'fov_scale': {"env": 'NFSU2_FOV_SCALE', "kind": 'enum', "vals": 'original|correct'},
    'fps': {"env": 'NFSU2_FPS', "kind": 'enum', "vals": 'auto|30|60|120|240|uncapped|off|native|vanilla|game|max'},
    'fps_counter': {"env": 'NFSU2_FPS_COUNTER', "kind": 'enum', "vals": 'off|on|detailed|debug'},
    'fsaa': {"env": 'NFSU2_FSAA', "kind": 'bool', "vals": None},
    'fullscreen': {"env": 'NFSFULL', "kind": 'bool', "vals": None},
    'gamepad': {"env": 'NFSU2_PAD', "kind": 'enum', "vals": 'on|off|hotplug'},
    'gamepad_deadzone': {"env": 'NFSU2_PAD_DEADZONE', "kind": 'num', "vals": None},
    'gamepad_menu_keys': {"env": 'NFSU2_PAD_FE_KEYS', "kind": 'bool', "vals": None},
    'gamepad_trigger_click': {"env": 'NFSU2_PAD_TRIGGER_CLICK', "kind": 'num', "vals": None},
    'gamepad_trigger_deadzone': {"env": 'NFSU2_PAD_TRIGGER_DEADZONE', "kind": 'num', "vals": None},
    'gearbox_whine': {"env": 'NFSU2_GEARBOX_WHINE', "kind": 'bool', "vals": None},
    'gps_distance': {"env": 'NFSU2_GPS_DISTANCE', "kind": 'bool', "vals": None},
    'gps_signals': {"env": 'NFSU2_GPS_SIGNALS', "kind": 'bool', "vals": None},
    'hfr_fixes': {"env": 'NFSU2_HFR_FIX', "kind": 'fixes', "vals": None},
    'horn': {"env": 'NFSU2_HORN', "kind": 'enum', "vals": None},
    'hq_vinyls': {"env": 'NFSU2_HQ_VINYLS', "kind": 'bool', "vals": None},
    'hud': {"env": 'NFSU2_HUD', "kind": 'enum', "vals": 'wide|43|4:3'},
    'intro': {"env": 'NFSU2_INTRO', "kind": 'enum', "vals": 'skippable|original|off'},
    'key_clutch': {"env": 'NFSU2_KEY_CLUTCH', "kind": 'key', "vals": None},
    'key_cruise': {"env": 'NFSU2_KEY_CRUISE', "kind": 'key', "vals": None},
    'key_cruise_down': {"env": 'NFSU2_KEY_CRUISE_DOWN', "kind": 'key', "vals": None},
    'key_cruise_up': {"env": 'NFSU2_KEY_CRUISE_UP', "kind": 'key', "vals": None},
    'key_drift': {"env": 'NFSU2_KEY_DRIFT', "kind": 'key', "vals": None},
    'key_drone': {"env": 'NFSU2_KEY_DRONE', "kind": 'key', "vals": None},
    'key_fps': {"env": 'NFSU2_KEY_FPS', "kind": 'key', "vals": None},
    'key_friend': {"env": 'NFSU2_KEY_FRIEND', "kind": 'key', "vals": None},
    'key_hazards': {"env": 'NFSU2_KEY_HAZARDS', "kind": 'key', "vals": None},
    'key_horn': {"env": 'NFSU2_KEY_HORN', "kind": 'key', "vals": None},
    'key_hud': {"env": 'NFSU2_KEY_HUD', "kind": 'key', "vals": None},
    'key_lights': {"env": 'NFSU2_KEY_LIGHTS', "kind": 'key', "vals": None},
    'key_lobby': {"env": 'NFSU2_KEY_LOBBY', "kind": 'key', "vals": None},
    'key_lobby_invite': {"env": 'NFSU2_KEY_LOBBY_INVITE', "kind": 'key', "vals": None},
    'key_lobby_new': {"env": 'NFSU2_KEY_LOBBY_NEW', "kind": 'key', "vals": None},
    'key_lobby_private': {"env": 'NFSU2_KEY_LOBBY_PRIVATE', "kind": 'key', "vals": None},
    'key_menu': {"env": 'NFSU2_KEY_MENU', "kind": 'key', "vals": None},
    'key_message': {"env": 'NFSU2_KEY_MESSAGE', "kind": 'key', "vals": None},
    'key_neon': {"env": 'NFSU2_KEY_NEON', "kind": 'key', "vals": None},
    'key_photo': {"env": 'NFSU2_KEY_PHOTO', "kind": 'key', "vals": None},
    'key_showoff': {"env": 'NFSU2_KEY_SHOWOFF', "kind": 'key', "vals": None},
    'key_signal_left': {"env": 'NFSU2_KEY_SIGNAL_LEFT', "kind": 'key', "vals": None},
    'key_signal_right': {"env": 'NFSU2_KEY_SIGNAL_RIGHT', "kind": 'key', "vals": None},
    'key_skate': {"env": 'NFSU2_KEY_SKATE', "kind": 'key', "vals": None},
    'key_song': {"env": 'NFSU2_KEY_SONG', "kind": 'key', "vals": None},
    'key_vr_recenter': {"env": 'NFSU2_KEY_VR_RECENTER', "kind": 'key', "vals": None},
    'lan_adapter_id': {"env": 'NFSU2_NET_MAC', "kind": 'mac', "vals": None},
    'lan_host_name': {"env": 'NFSU2_NET_NAME', "kind": 'host', "vals": None},
    'lan_timing': {"env": 'NFSU2_LAN_TIMING', "kind": 'enum', "vals": 'pc|exact'},
    'language': {
        "env": 'NFSU2_LANGUAGE',
        "kind": 'enum',
        # Keep in sync with live nfsu2.xyz language map (see langutil.GAME_LANGUAGE_KEYS).
        "vals": (
            "English|French|German|Italian|Spanish|Dutch|Swedish|Danish|Finnish|"
            "Korean|Chinese|Japanese|Russian|Thai|Portuguese|Polish|Turkish|"
            "Hungarian|Ukrainian|Czech|Slovak|Greek"
        ),
    },
    'license_plate': {"env": 'NFSU2_LICENSE_PLATE', "kind": 'plate', "vals": None},
    'max_pixels': {"env": 'NFSMAXPIX', "kind": 'num', "vals": None},
    'movie_framing': {"env": 'NFSU2_MOVIE', "kind": 'enum', "vals": 'fit|fill|stretch'},
    'movies': {"env": 'NOMOVIES', "kind": 'boolInv', "vals": None},
    'native_resolution': {"env": 'NFSNATIVE', "kind": 'bool', "vals": None},
    'network': {"env": 'NFSU2_NET', "kind": 'enum', "vals": 'lan|on|off'},
    'new_cars': {"env": 'NFSU2_NEW_CARS', "kind": 'bool', "vals": None},
    'nos_trail_length': {"env": 'NFSU2_NOS_TRAIL_LEN', "kind": 'num', "vals": None},
    'online': {"env": 'NFSU2_ONLINE', "kind": 'bool', "vals": None},
    'open_parkade': {"env": 'NFSU2_OPEN_PARKADE', "kind": 'bool', "vals": None},
    'open_tunnel': {"env": 'NFSU2_OPEN_TUNNEL', "kind": 'bool', "vals": None},
    'other_headlights': {"env": 'NFSU2_HEADLIGHTS', "kind": 'enum', "vals": 'players|all|off'},
    'others_mod_parts': {"env": 'NFSU2_OTHERS_MOD_PARTS', "kind": 'enum', "vals": 'shown|original'},
    'palmont': {"env": 'NFSU2_PALMONT', "kind": 'bool', "vals": None},
    'pixelated_textures': {"env": 'NFSU2_PIXELATED_TEXTURES', "kind": 'bool', "vals": None},
    'quick_chat': {"env": 'NFSU2_ROAM_SAY', "kind": 'bool', "vals": None},
    'quick_chat_groups': {"env": 'NFSU2_ROAM_SAY_GROUPS', "kind": 'sayGroups', "vals": None},
    'quick_chat_phrases': {"env": 'NFSU2_ROAM_SAY_PHRASES', "kind": 'phrases', "vals": None},
    'quit_grace': {"env": 'NFSU2_QUIT_GRACE', "kind": 'num', "vals": None},
    'race_again': {"env": 'NFSU2_RACE_AGAIN', "kind": 'bool', "vals": None},
    'race_music': {"env": 'NFSU2_RACE_MUSIC', "kind": 'bool', "vals": None},
    'render': {"env": 'NFSU2_RENDER', "kind": 'enum', "vals": 'backing|panel|scale:#|#'},
    'resolution': {"env": 'NFSRES', "kind": 'wxh', "vals": None},
    'road_textures': {"env": 'NFSU2_ROAD_TEXTURES', "kind": 'bool', "vals": None},
    'roam': {"env": 'NFSU2_ROAM', "kind": 'bool', "vals": None},
    'roam_block': {"env": 'NFSU2_ROAM_BLOCK', "kind": 'names', "vals": None},
    'roam_collide': {"env": 'NFSU2_ROAM_COLLIDE', "kind": 'ghosts', "vals": None},
    'roam_crew': {"env": 'NFSU2_ROAM_CREW', "kind": 'crews', "vals": None},
    'roam_crew_colours': {"env": 'NFSU2_ROAM_CREW_RGB', "kind": 'rgbs', "vals": None},
    'roam_delay': {"env": 'NFSU2_ROAM_DELAY', "kind": 'int', "vals": '0..1000'},
    'roam_discovery': {"env": 'NFSU2_ROAM_DISCOVERY', "kind": 'bool', "vals": None},
    'roam_extrap': {"env": 'NFSU2_ROAM_EXTRAP', "kind": 'int', "vals": '0..1000'},
    'roam_flag': {"env": 'NFSU2_ROAM_FLAG', "kind": 'flag', "vals": None},
    'roam_map_max': {"env": 'NFSU2_ROAM_MAP_MAX', "kind": 'int', "vals": '0..4096'},
    'roam_max_cars': {"env": 'NFSU2_ROAM_MAX_CARS', "kind": 'int', "vals": 'auto|0..96'},
    'roam_max_players': {"env": 'NFSU2_ROAM_MAX_PLAYERS', "kind": 'int', "vals": '2..65'},
    'roam_name': {"env": 'NFSU2_ROAM_NAME', "kind": 'name', "vals": None},
    'roam_rate': {"env": 'NFSU2_ROAM_RATE', "kind": 'int', "vals": '10..30'},
    'roam_room': {"env": 'NFSU2_ROAM_ROOM', "kind": 'room', "vals": None},
    'roam_tuning': {"env": 'NFSU2_ROAM_TUNING', "kind": 'enum', "vals": 'circuit|drag|drift|streetx|url'},
    'rockport': {"env": 'NFSU2_ROCKPORT', "kind": 'bool', "vals": None},
    'rockport_cops': {"env": 'NFSU2_ROCKPORT_COPS', "kind": 'bool', "vals": None},
    'rumble': {"env": 'NFSU2_FF', "kind": 'bool', "vals": None},
    'seed_registry': {"env": 'NFSU2_SEED_REGISTRY', "kind": 'bool', "vals": None},
    'show_hidden_races': {"env": 'NFSU2_SHOW_HIDDEN_RACES', "kind": 'bool', "vals": None},
    'show_offcar': {"env": 'NFSU2_SHOW_OFFCAR', "kind": 'bool', "vals": None},
    'skate_tune': {"env": 'NFSU2_SKATE_TUNE', "kind": 'raw', "vals": None},
    'skateboard': {"env": 'NFSU2_SKATEBOARD', "kind": 'bool', "vals": None},
    'songs': {"env": 'NFSU2_SONGS', "kind": 'enum', "vals": 'uncensored|original'},
    'sound': {"env": 'NOSOUND', "kind": 'boolInv', "vals": None},
    'split_layout': {"env": 'NFSU2_SPLIT_LAYOUT', "kind": 'enum', "vals": 'auto|top_bottom|side_by_side'},
    'stance': {"env": 'NFSU2_STANCE', "kind": 'bool', "vals": None},
    'subtitles': {"env": 'NFSU2_SUBTITLES', "kind": 'bool', "vals": None},
    'sun_shadows': {"env": 'NFSU2_SUN_SHADOWS', "kind": 'bool', "vals": None},
    'ug1_tracks': {"env": 'NFSU2_UG1_TRACKS', "kind": 'bool', "vals": None},
    'ug1_vinyls': {"env": 'NFSU2_UG1_VINYLS', "kind": 'bool', "vals": None},
    'ui_textures': {"env": 'NFSU2_UI_TEXTURES', "kind": 'enum', "vals": 'original|map|uhud'},
    'visual_rep_remover': {"env": 'NFSU2_VISUAL_REP_REMOVER', "kind": 'bool', "vals": None},
    'vr': {"env": 'NFSU2_VR', "kind": 'bool', "vals": None},
    'watchdog': {"env": 'NFSU2_WATCHDOG', "kind": 'num', "vals": None},
    'wheel_steering': {"env": 'NFSU2_WHEEL_STEERING', "kind": 'enum', "vals": 'game|straight|any_speed'},
    'world_hfr': {"env": 'NFSMW_WORLD_HFR', "kind": 'bool', "vals": None},
    'snow': {"env": 'NFSU2_SNOW', "kind": 'bool', "vals": None},
}

# Complete nfsu2.xyz settings.ini surface — every CATALOG key appears in exactly one UI section.
SECTIONS: Dict[str, List[str]] = {
    'play': [
        'roam', 'online', 'roam_name', 'license_plate', 'roam_flag', 'roam_room',
        'network', 'quit_grace', 'watchdog',
    ],
    'cloud': [
        'seed_registry', 'autosave', 'roam_crew', 'roam_crew_colours', 'roam_collide',
        'roam_discovery', 'roam_tuning', 'roam_max_players', 'roam_max_cars',
        'roam_delay', 'roam_extrap', 'roam_rate', 'roam_map_max', 'roam_block',
        'quick_chat', 'quick_chat_groups', 'quick_chat_phrases',
        'lan_adapter_id', 'lan_host_name', 'lan_timing',
    ],
    'graphics': [
        'fullscreen', 'fps', 'fps_counter', 'hud', 'native_resolution', 'resolution',
        'render', 'fsaa', 'anisotropic', 'fov_scale', 'movie_framing', 'cutscene_borders',
        'other_headlights', 'pixelated_textures', 'hq_vinyls', 'max_pixels', 'daytime',
        'sun_shadows', 'road_textures', 'ui_textures', 'snow',
    ],
    'game': [
        'language', 'movies', 'intro', 'subtitles',
        'drift_help', 'crash_damage', 'catchup', 'cockpit',
        'gps_distance', 'gps_signals',
        'race_again', 'background', 'stance', 'show_hidden_races', 'show_offcar',
        'skateboard', 'skate_tune', 'ug1_tracks', 'ug1_vinyls', 'visual_rep_remover',
        'rockport', 'rockport_cops', 'vr', 'drone_rates',
    ],
    # Audio / dźwięk — site + desktop backend (Chromebook often silent without Pulse/ALSA)
    'audio': [
        'sound', 'audio_latency', 'songs', 'race_music', 'engine_keep_sound',
        'gearbox_whine', 'horn',
    ],
    'mods': [
        'new_cars', 'palmont', 'open_parkade', 'open_tunnel', 'others_mod_parts',
        'engine_pack', 'demo_fog', 'astc_alpha', 'world_hfr', 'hfr_fixes', 'nos_trail_length',
    ],
    'controls': [
        'gamepad', 'rumble', 'wheel_steering', 'gamepad_deadzone', 'gamepad_trigger_deadzone',
        'gamepad_trigger_click', 'gamepad_menu_keys', 'coop', 'split_layout',
        'button_horn', 'button_chat', 'button_clutch', 'button_cruise', 'button_hazards',
        'button_hold', 'button_look', 'button_signal_left', 'button_signal_right',
        'key_horn', 'key_lights', 'key_drift', 'key_message', 'key_menu', 'key_neon',
        'key_photo', 'key_showoff', 'key_signal_left', 'key_signal_right', 'key_hazards',
        'key_clutch', 'key_cruise', 'key_cruise_down', 'key_cruise_up', 'key_drone',
        'key_fps', 'key_friend', 'key_hud', 'key_lobby', 'key_lobby_invite',
        'key_lobby_new', 'key_lobby_private', 'key_skate', 'key_song', 'key_vr_recenter',
    ],
}

# Minimal seeds for a brand-new profile only. Launch must NOT force these over Cloud /
# user choices — overlay only keys the user set in the plugin menu.
DEFAULTS = {
    "fps": "30",
    "sound": "on",
    "gamepad": "on",
    "gamepad_deadzone": "0.14",
}


def enum_values(key: str) -> List[str]:
    meta = CATALOG.get(key) or {}
    vals = meta.get("vals") or ""
    if not vals:
        kind = meta.get("kind")
        if kind in ("bool", "boolInv"):
            return ["on", "off"]
        return []
    # int ranges like 10..30 keep as free text; enum lists use |
    if "|" in vals and ".." not in vals.split("|")[0]:
        return [p for p in vals.split("|") if p]
    return []


def label_for(key: str) -> str:
    return key.replace("_", " ").title()


def section_keys(section: str) -> List[str]:
    return list(SECTIONS.get(section, []))


def catalog_completeness() -> List[str]:
    """Keys in CATALOG missing from SECTIONS (should be empty)."""
    seen = set()
    for keys in SECTIONS.values():
        seen.update(keys)
    return sorted(k for k in CATALOG if k not in seen)


def resolve_options(key: str) -> List[str]:
    """Options for in-menu cycle/select — bools, enums, and common numeric presets."""
    opts = enum_values(key)
    if opts:
        # Drop placeholder '#' tokens from site schema
        return [o for o in opts if o and o != "#"]
    meta = CATALOG.get(key) or {}
    kind = meta.get("kind") or ""
    if kind in ("bool", "boolInv"):
        return ["on", "off"]
    if key == "gamepad_deadzone":
        return ["0.08", "0.10", "0.12", "0.14", "0.16", "0.20", "0.25"]
    if key == "gamepad_trigger_deadzone":
        return ["0.05", "0.08", "0.10", "0.12", "0.15", "0.20"]
    if key == "gamepad_trigger_click":
        return ["0.5", "0.6", "0.7", "0.8", "0.9", "1.0"]
    if key == "resolution":
        return [
            "960x540",
            "1024x576",
            "1280x720",
            "1366x768",
            "1600x900",
            "1920x1080",
            "auto",
        ]
    if key == "max_pixels":
        return ["auto", "720", "900", "1080", "1440", "2160"]
    if key == "roam_max_players":
        return ["2", "4", "8", "16", "32", "65"]
    if key == "roam_max_cars":
        return ["auto", "8", "16", "24", "32", "48", "96"]
    if key == "roam_rate":
        return ["10", "15", "20", "25", "30"]
    if key == "nos_trail_length":
        return ["0", "50", "100", "150", "200"]
    return []

