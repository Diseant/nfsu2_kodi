# -*- coding: utf-8 -*-
"""
Runs outside Kodi (LibreELEC wrapper).

GBM: cage (DRM) + WebGPU runtime ozone-wayland → nfsu2.xyz
X11 Legacy: runtime ozone-x11 directly
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import types


def _resolve_addon_path(addon_path: str) -> str:
    """
    Kodi can pass addon paths to us as special://home/special://profile.
    engine_worker runs outside Kodi, so we must translate to real filesystem paths
    before building sys.path/imports from addon_path/resources.
    """
    if not addon_path:
        return addon_path
    if not isinstance(addon_path, str) or not addon_path.startswith("special://"):
        return addon_path

    home = os.path.expanduser("~")
    out = addon_path
    out = out.replace("special://profile/", os.path.join(home, ".kodi", "userdata") + os.sep)
    out = out.replace("special://userdata/", os.path.join(home, ".kodi", "userdata") + os.sep)
    out = out.replace("special://home/", os.path.join(home, ".kodi") + os.sep)
    if os.path.isdir("/storage/.kodi"):
        out = out.replace("special://profile/", "/storage/.kodi/userdata/")
        out = out.replace("special://userdata/", "/storage/.kodi/userdata/")
        out = out.replace("special://home/", "/storage/.kodi/")
    return out


def _install_stubs(addon_path: str) -> None:
    """
    Minimal xbmc* stubs for LibreELEC handoff (python outside kodi.bin).

    Must expose every LOG* / API the addon uses — missing xbmc.LOGDEBUG used to
    crash the game session after the Kodi menu had already opened successfully.
    """
    if "xbmc" in sys.modules and hasattr(sys.modules["xbmc"], "LOGDEBUG"):
        return

    def _log(msg, level=0):
        try:
            print(msg, flush=True)
        except Exception:
            pass

    xbmc = types.ModuleType("xbmc")
    # Mirror Kodi log levels (values are opaque to us; only presence matters)
    xbmc.LOGDEBUG = 0
    xbmc.LOGINFO = 1
    xbmc.LOGWARNING = 2
    xbmc.LOGERROR = 3
    xbmc.LOGFATAL = 4
    xbmc.LOGNONE = 5
    xbmc.LOGNOTICE = 1  # legacy alias
    xbmc.LOGSEVERE = 3
    xbmc.log = _log
    xbmc.sleep = lambda ms: time.sleep(max(0.0, float(ms) / 1000.0))
    xbmc.executebuiltin = lambda *_a, **_k: None
    xbmc.getCondVisibility = lambda *_a, **_k: False
    xbmc.getInfoLabel = lambda *_a, **_k: ""
    def _locale_prefix() -> str:
        candidates = []
        if os.path.isdir("/storage/.kodi"):
            candidates.append(
                "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/engine/kodi_locale.txt"
            )
        candidates.append(
            os.path.join(
                os.path.expanduser("~"),
                ".kodi",
                "userdata",
                "addon_data",
                "plugin.program.nfsu2",
                "engine",
                "kodi_locale.txt",
            )
        )
        for path in candidates:
            try:
                if os.path.isfile(path):
                    raw = open(path, encoding="utf-8").read().strip().lower()
                    if raw:
                        return raw.split("_", 1)[0][:2] or "en"
            except Exception:
                continue
        return "en"

    _po_tables: dict = {}

    def _po_table(prefix: str) -> dict:
        key = "pl" if prefix == "pl" else "en"
        if key in _po_tables:
            return _po_tables[key]
        folder = "resource.language.pl_pl" if key == "pl" else "resource.language.en_gb"
        path = os.path.join(addon_path, "resources", "language", folder, "strings.po")
        table: dict = {}
        try:
            import re

            text = open(path, encoding="utf-8").read()
            pat = re.compile(
                r'msgctxt\s+"#(\d+)"\s+msgid\s+"((?:[^"\\]|\\.)*)"\s+msgstr\s+"((?:[^"\\]|\\.)*)"',
                re.S,
            )
            for match in pat.finditer(text):
                val = match.group(3).replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
                if val:
                    table[int(match.group(1))] = val
        except Exception:
            table = {}
        _po_tables[key] = table
        return table

    xbmc.getLanguage = lambda *_a, **_k: _locale_prefix()
    xbmc.translatePath = lambda p: p  # legacy alias used by some addons
    sys.modules["xbmc"] = xbmc

    _settings_cache: dict = {}

    def _load_settings_xml() -> dict:
        if _settings_cache:
            return _settings_cache
        candidates = []
        if os.path.isdir("/storage/.kodi"):
            candidates.append(
                "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/settings.xml"
            )
        candidates.append(
            os.path.join(
                os.path.expanduser("~"),
                ".kodi",
                "userdata",
                "addon_data",
                "plugin.program.nfsu2",
                "settings.xml",
            )
        )
        for path in candidates:
            if not os.path.isfile(path):
                continue
            try:
                import xml.etree.ElementTree as ET

                root = ET.parse(path).getroot()
                for el in root.iter():
                    sid = el.get("id")
                    if not sid:
                        continue
                    val = el.get("value")
                    if val is None:
                        val = el.text or ""
                    _settings_cache[sid] = val
                break
            except Exception:
                continue
        return _settings_cache

    class _Addon:
        def getAddonInfo(self, key):
            if key == "path":
                return addon_path
            if key == "id":
                return "plugin.program.nfsu2"
            if key == "version":
                # Best-effort from addon.xml when outside Kodi
                try:
                    import re

                    ax = os.path.join(addon_path, "addon.xml")
                    text = open(ax, encoding="utf-8").read()
                    m = re.search(
                        r'<addon\b[^>]*\bversion="([0-9]+(?:\.[0-9]+)+)"', text, re.S
                    )
                    if m:
                        return m.group(1)
                except Exception:
                    pass
                return "0.0.0"
            if key == "name":
                return "Underground 2 Revived"
            return ""

        def getSetting(self, key):
            return str(_load_settings_xml().get(key, "") or "")

        def setSetting(self, key, value):
            _settings_cache[str(key)] = str(value)

        def getLocalizedString(self, sid):
            try:
                num = int(sid)
            except (TypeError, ValueError):
                return ""
            prefix = _locale_prefix()
            table = _po_table(prefix)
            if table.get(num):
                return table[num]
            if prefix != "en":
                en = _po_table("en")
                if en.get(num):
                    return en[num]
            return ""

    xbmcaddon = types.ModuleType("xbmcaddon")
    xbmcaddon.Addon = lambda *a, **k: _Addon()
    sys.modules["xbmcaddon"] = xbmcaddon

    class _DialogProgress:
        def create(self, *a, **k):
            pass

        def update(self, *a, **k):
            return False

        def close(self):
            pass

        def iscanceled(self):
            return False

    class _Dialog:
        def ok(self, *a, **k):
            return True

        def yesno(self, *a, **k):
            return False

        def notification(self, *a, **k):
            return None

        def select(self, *a, **k):
            return -1

        def input(self, *a, **k):
            return ""

    xbmcgui = types.ModuleType("xbmcgui")
    xbmcgui.DialogProgress = _DialogProgress
    xbmcgui.DialogProgressBG = _DialogProgress
    xbmcgui.Dialog = _Dialog
    xbmcgui.NOTIFICATION_INFO = 0
    xbmcgui.NOTIFICATION_WARNING = 1
    xbmcgui.NOTIFICATION_ERROR = 2
    xbmcgui.WindowXML = object
    xbmcgui.ListItem = object
    xbmcgui.INPUT_ALPHANUM = 0
    xbmcgui.INPUT_NUMERIC = 1
    sys.modules["xbmcgui"] = xbmcgui

    def _translate(p: str) -> str:
        home = os.path.expanduser("~")
        out = (
            p.replace("special://profile/", os.path.join(home, ".kodi", "userdata") + os.sep)
            .replace("special://userdata/", os.path.join(home, ".kodi", "userdata") + os.sep)
            .replace("special://home/", os.path.join(home, ".kodi") + os.sep)
        )
        if os.path.isdir("/storage/.kodi"):
            out = (
                p.replace("special://profile/", "/storage/.kodi/userdata/")
                .replace("special://userdata/", "/storage/.kodi/userdata/")
                .replace("special://home/", "/storage/.kodi/")
            )
        return out

    xbmcvfs = types.ModuleType("xbmcvfs")
    xbmcvfs.translatePath = _translate
    xbmcvfs.File = open
    xbmcvfs.exists = os.path.exists
    xbmcvfs.mkdir = os.mkdir
    xbmcvfs.mkdirs = lambda path: os.makedirs(path, exist_ok=True)
    sys.modules["xbmcvfs"] = xbmcvfs

    # menu.py imports xbmcplugin at module level — keep worker imports safe
    xbmcplugin = types.ModuleType("xbmcplugin")
    xbmcplugin.endOfDirectory = lambda *_a, **_k: None
    xbmcplugin.setResolvedUrl = lambda *_a, **_k: None
    xbmcplugin.addDirectoryItem = lambda *_a, **_k: True
    xbmcplugin.addDirectoryItems = lambda *_a, **_k: True
    xbmcplugin.setContent = lambda *_a, **_k: None
    xbmcplugin.setPluginCategory = lambda *_a, **_k: None
    sys.modules["xbmcplugin"] = xbmcplugin


def _write_last_error(addon_data_hint: str, text: str) -> None:
    # Prefer LE / storage layout
    candidates = []
    if os.path.isdir("/storage/.kodi"):
        candidates.append(
            "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/engine/last_error.txt"
        )
    if addon_data_hint:
        candidates.append(os.path.join(addon_data_hint, "last_error.txt"))
    for path in candidates:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.strip() + "\n")
            return
        except OSError:
            continue


def _clear_last_error() -> None:
    for path in (
        "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/engine/last_error.txt",
    ):
        try:
            if os.path.isfile(path):
                os.unlink(path)
        except OSError:
            pass


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: engine_worker.py launch.json", file=sys.stderr)
        return 2
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        cfg = json.load(fh)

    addon_path = _resolve_addon_path(cfg.get("addon_path") or "")
    resources = os.path.join(addon_path, "resources")
    if resources not in sys.path:
        sys.path.insert(0, resources)

    _install_stubs(addon_path)

    from lib import cdp, compat, runtime  # type: ignore

    backend = cfg["backend"]
    url = cfg["url"]
    port = int(cfg.get("port") or 9222)
    kiosk = True  # always fullscreen game session
    auto_play = bool(cfg.get("auto_play", True))
    ini = cfg.get("ini") or ""
    profile_dir = cfg.get("profile_dir") or runtime.chrome_profile_dir()
    display_mode = cfg.get("display_mode") or ""
    engine_dir = os.path.dirname(os.path.abspath(sys.argv[1]))

    # Fail fast with a clear last_error when launch.json points at a missing binary
    # (avoids opaque FileNotFoundError: '/nonexistent/chrome' style crashes).
    if not backend or not os.path.isfile(backend) or not os.access(backend, os.X_OK):
        msg = (
            f"Chrome/CFT backend missing or not executable: {backend!r}\n"
            "Play again so the add-on can download Chrome for Testing into "
            "addon_data/runtime, or set a valid Game runtime path in settings."
        )
        print(f"[nfsu2-engine] {msg}", file=sys.stderr)
        _write_last_error(engine_dir, msg)
        return 3

    no_x11 = not os.environ.get("DISPLAY") and not (
        os.path.isdir("/tmp/.X11-unix")
        and any(n.startswith("X") for n in os.listdir("/tmp/.X11-unix"))
    )
    use_gbm_compat = (
        display_mode == "libreelec-gbm-compat"
        or (no_x11 and os.path.isdir("/storage/.kodi"))
        or (no_x11 and compat.available(addon_path)[0])
    )

    ozone = "wayland" if use_gbm_compat else "x11"
    # Harden profile (kill Google NTP / crash-restore) + local black boot HTML as --app=.
    # CDP navigates under blackout, then auto-Play into freeroam canvas only.
    try:
        runtime.ensure_chrome_gpu_prefs(profile_dir)
    except Exception as pref_exc:
        print(f"[nfsu2-engine] chrome prefs: {pref_exc}")
    # Autodetect host GPU/OS profile → ANGLE/WebGPU path (Intel HD = ANGLE GLES + OpenGLES).
    gl_mode = ""
    try:
        host_prof = runtime.log_host_profile()
        angle_mode = runtime.preferred_angle()
        intel_hd = bool(
            getattr(host_prof, "name", "") in ("intel_hd", "libreelec_intel_hd")
            or runtime.is_intel_hd_class()
        )
        if angle_mode in ("gl", "opengl") or intel_hd:
            modes = runtime.hardware_gl_modes(intel_hd=intel_hd)
            gl_mode = modes[0] if modes else "angle-gles"
        print(f"[nfsu2-engine] host_profile {host_prof.summary()}")
    except Exception as prof_exc:
        print(f"[nfsu2-engine] host_profile: {prof_exc}")
        try:
            angle_mode = runtime.preferred_angle()
        except Exception:
            angle_mode = "vulkan"
        try:
            if runtime.is_intel_hd_class():
                gl_mode = runtime.hardware_gl_modes(intel_hd=True)[0]
        except Exception:
            gl_mode = ""
    print(f"[nfsu2-engine] ANGLE/WebGPU path: {angle_mode} gl_mode={gl_mode or '-'}")
    chrome_args = runtime.build_launch_args(
        backend,
        runtime.boot_blank_url(),
        port=port,
        kiosk=kiosk,
        ozone=ozone,
        angle=angle_mode,
        gl_mode=gl_mode,
    )
    chrome_args = [
        (f"--user-data-dir={profile_dir}" if a.startswith("--user-data-dir=") else a)
        for a in chrome_args
    ]
    game_url = url if url and not str(url).startswith("about:") else "https://nfsu2.xyz/#play"
    inject_profile = bool(cfg.get("inject_profile", True))
    port_id = str(cfg.get("port_id") or "nfsu2")
    print(f"[nfsu2-engine] port={port_id} inject_profile={inject_profile} url={game_url}")

    env = os.environ.copy()
    cmd = chrome_args
    proc: subprocess.Popen

    from lib import bootstrap  # type: ignore

    ok_b, bmsg = bootstrap.ensure_bootstrap(addon_path)
    print(f"[nfsu2-engine] bootstrap: {bmsg}")
    if not ok_b and use_gbm_compat:
        _write_last_error(engine_dir, bmsg)
        return 3
    env = bootstrap.apply_ld_path(env, addon_path, backend)
    # Hide OS pointer on cage + desktop before first paint (CSS alone is late).
    try:
        env = runtime.apply_cursor_hide_env(env)
        runtime.hide_system_cursor_x11()
    except Exception as cur_exc:
        print(f"[nfsu2-engine] cursor hide: {cur_exc}")
    # Pulse/ALSA: take Kodi's output device after DRM handoff freed the card
    try:
        from lib import audio as audio_mod  # type: ignore

        env = audio_mod.apply_audio_env(env)
        print(f"[nfsu2-engine] audio PULSE_SINK={env.get('PULSE_SINK')} ALSA={env.get('NFSU2_ALSA_DEVICE')}")
    except Exception as aexc:
        print(f"[nfsu2-engine] audio setup: {aexc}")

    if use_gbm_compat:
        print(compat.diagnose(addon_path))
        ok, cage_or_reason = compat.ensure(addon_path)
        if not ok:
            msg = f"GBM compat unavailable: {cage_or_reason}"
            print(f"[nfsu2-engine] {msg}", file=sys.stderr)
            _write_last_error(engine_dir, msg)
            return 3
        cage = cage_or_reason
        compat.ensure_executable(cage)
        env = compat.prepare_env(addon_path, env, cage=cage, chrome_binary=backend)
        env["NFSU2_DISPLAY_MODE"] = "libreelec-gbm-compat"
        try:
            runtime.blank_drm_hw_cursor()
            print("[nfsu2-engine] DRM hardware cursor cleared", flush=True)
        except Exception as cur_exc:
            print(f"[nfsu2-engine] DRM cursor clear: {cur_exc}", flush=True)
        print(f"[nfsu2-engine] GBM session: cage={cage}")
        print(f"[nfsu2-engine] LD_LIBRARY_PATH={env.get('LD_LIBRARY_PATH')}")
        print(f"[nfsu2-engine] XDG_RUNTIME_DIR={env.get('XDG_RUNTIME_DIR')}")
        print(f"[nfsu2-engine] LIBSEAT_BACKEND={env.get('LIBSEAT_BACKEND')}")
        print(f"[nfsu2-engine] VK_ICD_FILENAMES={env.get('VK_ICD_FILENAMES')}")
        print(f"[nfsu2-engine] VK_DRIVER_FILES={env.get('VK_DRIVER_FILES')}")
        print(
            f"[nfsu2-engine] mode={display_mode} ozone={ozone} "
            f"DISPLAY={env.get('DISPLAY')} WAYLAND={env.get('WAYLAND_DISPLAY')}"
        )
        runtime.restore_chrome_swiftshader(os.path.dirname(os.path.abspath(backend)))
        proc, cmd = compat.run_cage_with_retry(
            cage, chrome_args, env, attempts=3, delay_s=2.0
        )
        print(f"[nfsu2-engine] running: {' '.join(cmd)}")
    else:
        if not env.get("DISPLAY") and os.path.isdir("/tmp/.X11-unix"):
            try:
                for name in sorted(os.listdir("/tmp/.X11-unix")):
                    if name.startswith("X"):
                        env["DISPLAY"] = f":{name[1:]}"
                        break
            except OSError:
                pass
        print(
            f"[nfsu2-engine] mode={display_mode} ozone={ozone} "
            f"DISPLAY={env.get('DISPLAY')}"
        )
        print(f"[nfsu2-engine] starting: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=env,
        )

    # Wait until CDP is up. Start on about:blank → navigate under blackout → Play.
    # GPU probe runs AFTER navigation (blank page has no useful WebGPU adapter info).
    # Flush logs so cage/running lines appear before CDP retries.
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    time.sleep(4.0)
    cloud_seed = ""
    try:
        cloud_seed = str(cfg.get("cloud_seed") or "").strip()
    except Exception:
        cloud_seed = ""
    # Fallback: engine/cloud_seed.txt or addon settings.xml (harness / older launch.json)
    if not cloud_seed:
        for path in (
            os.path.join(engine_dir, "cloud_seed.txt"),
            os.path.join(os.path.dirname(engine_dir), "engine", "cloud_seed.txt"),
            "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/engine/cloud_seed.txt",
        ):
            try:
                if os.path.isfile(path):
                    cloud_seed = open(path, "r", encoding="utf-8", errors="replace").read().strip()
                    if cloud_seed:
                        print(f"[nfsu2-engine] cloud_seed loaded from file ({len(cloud_seed)} chars)", flush=True)
                        break
            except OSError:
                pass
    if not cloud_seed:
        try:
            import xml.etree.ElementTree as ET

            sx = "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/settings.xml"
            if os.path.isfile(sx):
                root = ET.parse(sx).getroot()
                for el in root.iter():
                    if el.get("id") == "cloud_seed":
                        cloud_seed = (el.text or el.get("value") or "").strip()
                        break
                if cloud_seed:
                    # Preserve hyphens — do not rewrite passphrase format
                    print(
                        f"[nfsu2-engine] cloud_seed from settings.xml chars={len(cloud_seed)}",
                        flush=True,
                    )
        except Exception as sexc:
            print(f"[nfsu2-engine] settings.xml seed: {sexc}", flush=True)
    _seed_words = len(cloud_seed.replace("-", " ").split()) if cloud_seed else 0
    print(f"[nfsu2-engine] inject seed={'yes' if cloud_seed else 'no'} words={_seed_words}", flush=True)
    # Always merge cached cloud nick into injected ini (launch.json often omits roam_name)
    try:
        import re as _re_ini

        nick_cache = ""
        for np in (
            os.path.join(engine_dir, "cloud_nick.txt"),
            os.path.join(engine_dir, "cloud_seed_nick.txt"),
            "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/settings.ini",
        ):
            try:
                if not os.path.isfile(np):
                    continue
                raw = open(np, "r", encoding="utf-8", errors="replace").read().strip()
                if np.endswith("cloud_seed_nick.txt") and "|" in raw:
                    raw = raw.split("|", 1)[1].strip()
                elif np.endswith("settings.ini"):
                    m = _re_ini.search(r"(?im)^\s*roam_name\s*=\s*(.+)$", raw)
                    raw = m.group(1).strip() if m else ""
                if raw and raw.upper() != "EMPTY":
                    nick_cache = raw.splitlines()[0].strip()
                    break
            except OSError:
                pass
        if nick_cache:
            if _re_ini.search(r"(?im)^\s*roam_name\s*=", ini or ""):
                ini = _re_ini.sub(r"(?im)^\s*roam_name\s*=\s*.*$", f"roam_name = {nick_cache}", ini or "")
            else:
                ini = (ini or "").rstrip() + f"\nroam_name = {nick_cache}\n"
            print(f"[nfsu2-engine] inject roam_name={nick_cache}", flush=True)
        else:
            print("[nfsu2-engine] inject roam_name=(none)", flush=True)
    except Exception as nick_merge_exc:
        print(f"[nfsu2-engine] nick merge: {nick_merge_exc}", flush=True)
    cdp_ok = False
    for attempt in range(1, 9):
        if proc.poll() is not None:
            print(f"[nfsu2-engine] chrome exited before CDP (code={proc.returncode})")
            break
        try:
            if inject_profile:
                result = cdp.inject_settings_and_play(
                    port,
                    ini or "",
                    timeout=90.0 if attempt < 4 else 150.0,
                    auto_play=auto_play,
                    cloud_seed=cloud_seed,
                    navigate_url=game_url,
                )
            else:
                result = cdp.navigate_kiosk_session(
                    port,
                    navigate_url=game_url,
                    timeout=70.0 if attempt < 4 else 120.0,
                )
            print(f"[nfsu2-engine] CDP: {result}", flush=True)
            cdp_ok = True
            # Persist freeroam nick discovered after cloud unlock back into addon settings
            try:
                nick = ""
                for part in str(result).split("|"):
                    if part.startswith("nick:") and part[5:] and part[5:].upper() != "EMPTY":
                        nick = part[5:].strip()
                if nick:
                    # Write without xbmcaddon when outside Kodi
                    sn = "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/settings.xml"
                    ini_p = "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/settings.ini"
                    if os.path.isfile(ini_p):
                        import re as _re

                        txt = open(ini_p, "r", encoding="utf-8", errors="replace").read()
                        if _re.search(r"(?im)^\s*roam_name\s*=", txt):
                            txt = _re.sub(r"(?im)^\s*roam_name\s*=\s*.*$", f"roam_name = {nick}", txt)
                        else:
                            txt = txt.rstrip() + f"\nroam_name = {nick}\n"
                        open(ini_p, "w", encoding="utf-8").write(txt)
                    print(f"[nfsu2-engine] cloud nick → settings.ini: {nick}", flush=True)
                    try:
                        open(
                            os.path.join(engine_dir, "cloud_nick.txt"),
                            "w",
                            encoding="utf-8",
                        ).write(nick + "\n")
                    except OSError:
                        pass
                    # Bind nick↔seed so plugin menu can map immediately on next seed entry
                    try:
                        seed_now = (cloud_seed or "").strip()
                        if seed_now:
                            open(
                                os.path.join(engine_dir, "cloud_seed_nick.txt"),
                                "w",
                                encoding="utf-8",
                            ).write(f"{seed_now}|{nick}\n")
                    except OSError:
                        pass
                    try:
                        import re as _re2

                        if os.path.isfile(sn):
                            sx = open(sn, "r", encoding="utf-8", errors="replace").read()
                            if 'id="roam_name"' in sx:
                                # Handle both <setting … /> and <setting …>value</setting>
                                sx2 = _re2.sub(
                                    r'<setting\s+id="roam_name"[^/]*/>',
                                    f'<setting id="roam_name">{nick}</setting>',
                                    sx,
                                    count=1,
                                )
                                if sx2 == sx:
                                    sx2 = _re2.sub(
                                        r'(<setting\s+id="roam_name"[^>]*>)([^<]*)(</setting>)',
                                        rf"\g<1>{nick}\g<3>",
                                        sx,
                                        count=1,
                                    )
                                if sx2 != sx:
                                    open(sn, "w", encoding="utf-8").write(sx2)
                    except OSError:
                        pass
            except Exception as nick_exc:
                print(f"[nfsu2-engine] nick persist: {nick_exc}", flush=True)
            # Honest failure: landing preview canvas ≠ freeroam. Don't leave user on blackout.
            bad = (
                "fail-no-game-canvas" in result
                or "|no-canvas|" in f"|{result}|"
                or result.endswith("no-canvas")
                or "gpu-fail" in result
            )
            good = "in-game" in result and not bad
            if not good:
                print(
                    "[nfsu2-engine] freeroam did not start — tearing down to Kodi",
                    flush=True,
                )
                site_err = ""
                for part in str(result).split("|"):
                    if part.startswith("site-err:"):
                        site_err = part[len("site-err:") :].strip()
                        break
                try:
                    from lib import langutil as _lang

                    _pack = _lang.overlay_i18n()
                except Exception:
                    _pack = {}
                msg = site_err or _pack.get("gameFailed") or "The game did not start"
                back = _pack.get("backToKodi") or "Returning to Kodi…"
                _write_last_error(
                    engine_dir,
                    f"{msg}\n{back}\nCDP: {result[:700]}",
                )
                # HUD already shown ~3.5s inside CDP inject before return
                time.sleep(0.5)
                try:
                    os.killpg(proc.pid, 15)
                except OSError:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                time.sleep(1.0)
                try:
                    os.killpg(proc.pid, 9)
                except OSError:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                return 4
            break
        except Exception as exc:
            print(f"[nfsu2-engine] CDP attempt {attempt}/8 failed: {exc}", flush=True)
            time.sleep(2.0)
    if cdp_ok and proc.poll() is None:
        try:
            gpu = cdp.probe_gpu(port, timeout=25.0)
            print(f"[nfsu2-engine] GPU probe (post-nav): {gpu}", flush=True)
            compact = gpu.replace(" ", "").lower()
            if '"adapter":false' in compact or "'adapter':false" in compact:
                print("[nfsu2-engine] WARNING: WebGPU adapter false after in-game", flush=True)
        except Exception as gexc:
            print(f"[nfsu2-engine] GPU probe failed: {gexc}", flush=True)
        # Re-apply Kodi volume onto Pulse sink-inputs once Chrome is playing
        try:
            from lib import audio as audio_mod  # type: ignore

            vol, muted = audio_mod.read_kodi_volume()
            sink = env.get("PULSE_SINK") or ""
            if sink:
                audio_mod.apply_volume_to_sink(sink, vol, muted)
            else:
                audio_mod.apply_volume_to_sink("@DEFAULT_SINK@", vol, muted)
            if use_gbm_compat:
                audio_mod.apply_le_audio_lead(sink or None, force=True)
            print(f"[nfsu2-engine] volume re-applied {vol}% muted={muted}", flush=True)
        except Exception as vexc:
            print(f"[nfsu2-engine] volume re-apply: {vexc}", flush=True)
    elif not cdp_ok:
        print("[nfsu2-engine] CDP failed after retries", file=sys.stderr, flush=True)

    # Kodi-core remote: same /dev/input devices Kodi used → CDP key events.
    bridge = None
    try:
        from lib import input_bridge  # type: ignore

        if proc.poll() is None:
            bridge = input_bridge.start_bridge(port=port)
            print("[nfsu2-engine] Kodi remote bridge active (evdev→CDP)")
    except Exception as exc:
        print(f"[nfsu2-engine] input bridge failed: {exc}", file=sys.stderr)

    def _tear_down_game(reason: str) -> None:
        print(f"[nfsu2-engine] tear down ({reason})")
        try:
            os.killpg(proc.pid, 15)
        except OSError:
            try:
                proc.terminate()
            except Exception:
                pass
        deadline = time.time() + 3.0
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.15)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                try:
                    proc.kill()
                except Exception:
                    pass
        # Belt-and-suspenders: leave no Chrome/cage behind showing the site
        for pat in ("chrome-linux64/chrome", "gbm-compat/bin/cage"):
            try:
                subprocess.call(
                    ["pkill", "-9", "-f", pat],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass

    try:
        last_exit_poll = 0.0
        last_stray_sweep = 0.0
        while proc.poll() is None:
            if bridge is not None and bridge.exit_requested.is_set():
                _tear_down_game("remote-exit")
                break
            now = time.time()
            if now - last_stray_sweep > 2.0:
                last_stray_sweep = now
                try:
                    n = cdp.close_stray_browser_targets(port)
                    if n:
                        print(f"[nfsu2-engine] closed {n} stray Google/NTP tab(s)", flush=True)
                except Exception:
                    pass
            if now - last_exit_poll > 1.5:
                last_exit_poll = now
                try:
                    if cdp.poll_exit_requested(port, timeout=1.5):
                        _tear_down_game("site-quit")
                        break
                except Exception:
                    pass
            time.sleep(0.25)
        code = proc.wait()
    finally:
        if bridge is not None:
            bridge.stop()
        # Ensure no orphan page after session
        try:
            subprocess.call(
                ["pkill", "-9", "-f", "chrome-linux64/chrome"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.call(
                ["pkill", "-9", "-f", "gbm-compat/bin/cage"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    err = b""
    if proc.stderr:
        try:
            err = proc.stderr.read() or b""
        except Exception:
            pass
    err_txt = err.decode("utf-8", errors="replace")[-4000:] if err else ""
    if err_txt:
        print(err_txt, file=sys.stderr)
    print(f"[nfsu2-engine] backend exit {code}")

    if code:
        _write_last_error(
            engine_dir,
            f"Game session exit {code}\n{err_txt[-1500:]}"
            if err_txt
            else f"Game session exit {code}. See engine.log",
        )
    else:
        _clear_last_error()

    return int(code or 0)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        # Never die silently outside Kodi — surface into last_error for next menu open
        import traceback

        tb = traceback.format_exc()
        print(tb, file=sys.stderr, flush=True)
        hint = ""
        try:
            if len(sys.argv) >= 2:
                hint = os.path.dirname(os.path.abspath(sys.argv[1]))
        except Exception:
            hint = ""
        _write_last_error(
            hint,
            f"engine_worker crash: {type(exc).__name__}: {exc}\n{tb[-1200:]}",
        )
        raise SystemExit(1)
