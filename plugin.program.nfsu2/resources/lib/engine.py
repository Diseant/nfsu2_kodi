# -*- coding: utf-8 -*-
"""
nfsu2-engine — LibreELEC-first game host for official nfsu2.xyz.

Generic GBM: stop Kodi → cage → WebGPU runtime kiosk → start Kodi.
Not a browser window beside Kodi — full display handoff.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import textwrap
import time
from typing import Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from . import compat, runtime
from .profile import addon_data_dir, get_profile

ADDON = xbmcaddon.Addon()
ENGINE_NAME = "nfsu2-engine"


def _addon_fs_path() -> str:
    """Real filesystem path for this add-on (never leave special:// unresolved)."""
    path = ADDON.getAddonInfo("path") or ""
    if str(path).startswith("special://"):
        return xbmcvfs.translatePath(path)
    return path


def _log(msg: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log(f"[{ENGINE_NAME}] {msg}", level)


def is_libreelec() -> bool:
    """True for LibreELEC, CoreELEC, and other /storage/.kodi appliances."""
    if os.path.isfile("/etc/os-release"):
        try:
            with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read().lower()
                if "libreelec" in data or "coreelec" in data:
                    return True
        except OSError:
            pass
    return os.path.isdir("/storage/.kodi")


def engine_dir() -> str:
    path = os.path.join(addon_data_dir(), "engine")
    os.makedirs(path, exist_ok=True)
    return path


def config_path() -> str:
    return os.path.join(engine_dir(), "launch.json")


def wrapper_path() -> str:
    return os.path.join(engine_dir(), "nfsu2-engine.sh")


def session_path() -> str:
    return os.path.join(engine_dir(), "nfsu2-compat-session.sh")


def last_error_path() -> str:
    return os.path.join(engine_dir(), "last_error.txt")


def engine_log_path() -> str:
    return os.path.join(engine_dir(), "engine.log")


def read_last_error(max_chars: int = 1200) -> str:
    for path in (last_error_path(), engine_log_path()):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
            if path.endswith("engine.log"):
                data = data[-max_chars:]
            if data.strip():
                return data.strip()[-max_chars:]
        except OSError:
            continue
    return ""


def clear_last_error() -> None:
    try:
        if os.path.isfile(last_error_path()):
            os.unlink(last_error_path())
    except OSError:
        pass


def write_last_error(text: str) -> str:
    """Persist a loud failure for Runtime → Show last game error."""
    path = last_error_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write((text or "").strip() + "\n")
        return path
    except OSError:
        return ""


def append_engine_log(line: str) -> None:
    """Append one line to engine/engine.log (GPU verification, profile, …)."""
    path = engine_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write((line or "").rstrip() + "\n")
    except OSError:
        pass


def ensure_backend() -> str:
    return runtime.ensure_runtime()


def write_launch_config(
    *,
    url: str,
    ini_text: str,
    auto_play: bool,
    kiosk: bool,
    port: int,
    backend: str,
    display_mode: str,
    cloud_seed: str = "",
    inject_profile: bool = True,
    port_id: str = "nfsu2",
) -> str:
    cfg = {
        "url": url,
        "ini": ini_text,
        "auto_play": auto_play,
        "kiosk": True,
        "port": port,
        "backend": backend,
        "profile_dir": runtime.chrome_profile_dir(),
        # Kodi can return special:// paths for addon "path" depending on platform/build.
        # engine_worker must get a real filesystem path to build sys.path and imports.
        "addon_path": _addon_fs_path(),
        "display_mode": display_mode,
        "cloud_seed": cloud_seed or "",
        "inject_profile": bool(inject_profile),
        "port_id": port_id or "nfsu2",
    }
    path = config_path()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)
    with open(os.path.join(engine_dir(), "settings.ini"), "w", encoding="utf-8") as fh:
        fh.write(ini_text)
    return path


def _start_outside_kodi_cgroup(wrapper: str, unit: str) -> Tuple[bool, str]:
    """
    Run the game session outside kodi.service cgroup.
    Plain Popen from Kodi is killed when systemd stops kodi (LE TimeoutStop).
    """
    # Drop a previous failed/leftover unit name
    subprocess.call(
        ["systemctl", "reset-failed", unit],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.call(
        ["systemctl", "stop", unit],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    if shutil.which("systemd-run"):
        cmd = [
            "systemd-run",
            "--no-block",
            f"--unit={unit}",
            "--collect",
            "--property=Type=oneshot",
            "--property=TimeoutStartSec=infinity",
            f"--working-directory={engine_dir()}",
            "/bin/sh",
            wrapper,
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"systemd-run failed: {exc}"
        if proc.returncode != 0:
            err = (proc.stderr or b"").decode("utf-8", errors="replace")
            out = (proc.stdout or b"").decode("utf-8", errors="replace")
            return False, f"systemd-run exit {proc.returncode}: {err or out}"
        _log(f"started {unit} via systemd-run")
        return True, unit

    # Fallback: double-fork detached (may still stay in cgroup on some LE builds)
    try:
        subprocess.Popen(
            ["/bin/sh", wrapper],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        return True, "popen-fallback"
    except OSError as exc:
        return False, str(exc)


def write_wrapper_script() -> str:
    """
    LibreELEC game session shell:
    stop kodi → wait for DRM → python worker (cage/runtime) → start kodi
    """
    py = os.path.join(ADDON.getAddonInfo("path"), "resources", "lib", "engine_worker.py")
    python = "/usr/bin/python3"
    if not os.path.isfile(python):
        python = "python3"
    log = engine_log_path()
    err = last_error_path()
    script = textwrap.dedent(
        f"""\
        #!/bin/sh
        # {ENGINE_NAME} — LibreELEC DRM handoff session
        set +e
        CONFIG="{config_path()}"
        PYTHON="{python}"
        WORKER="{py}"
        LOG="{log}"
        ERR="{err}"

        export HOME="${{HOME:-/storage}}"
        export TERM=linux
        if [ -z "$XDG_RUNTIME_DIR" ] || [ ! -d "$XDG_RUNTIME_DIR" ]; then
          if [ -d /run/user/0 ]; then
            export XDG_RUNTIME_DIR=/run/user/0
          else
            mkdir -p /tmp/nfsu2-runtime
            chmod 700 /tmp/nfsu2-runtime
            export XDG_RUNTIME_DIR=/tmp/nfsu2-runtime
          fi
        fi

        mkdir -p "$(dirname "$LOG")"
        echo "[wrapper] start $(date -Iseconds 2>/dev/null || date)" >>"$LOG"

        # ALWAYS bring Kodi back, even if we are killed mid-session
        restore_kodi() {{
          echo "[wrapper] restore_kodi" >>"$LOG"
          # Never leave the site page behind
          pkill -9 -f 'chrome-linux64/chrome' >/dev/null 2>&1 || true
          pkill -9 -f 'gbm-compat/bin/cage' >/dev/null 2>&1 || true
          if command -v systemctl >/dev/null 2>&1; then
            systemctl unmask --runtime kodi.service >/dev/null 2>&1 || true
            systemctl reset-failed kodi >/dev/null 2>&1 || true
            systemctl start kodi >/dev/null 2>&1 || true
          fi
        }}
        trap restore_kodi EXIT INT TERM HUP

        if command -v systemctl >/dev/null 2>&1; then
          # Fast DRM release: do NOT systemctl stop (30s hang + kills cgroup children).
          # This script must run OUTSIDE kodi.service (systemd-run).
          # Mask runtime so Restart=always cannot steal /dev/dri from cage.
          echo "[wrapper] masking kodi (runtime) + SIGTERM/SIGKILL" >>"$LOG"
          systemctl mask --runtime kodi.service >/dev/null 2>&1 || true
          systemctl kill -s SIGTERM kodi >/dev/null 2>&1 || true
          sleep 2
          systemctl kill -s SIGKILL kodi >/dev/null 2>&1 || true
          sleep 2
          systemctl reset-failed kodi >/dev/null 2>&1 || true
          # Free ALSA → Pulse sink; volume/mute from Kodi snapshot (never force 100%)
          echo "[wrapper] preparing Pulse ALSA sink" >>"$LOG"
          VOL_FILE="{engine_dir()}/kodi_volume.json"
          VOL_PCT=100
          VOL_MUTE=0
          if [ -f "$VOL_FILE" ]; then
            VOL_PCT=$(sed -n 's/.*"volume"[[:space:]]*:[[:space:]]*\\([0-9][0-9]*\\).*/\\1/p' "$VOL_FILE" | head -1)
            VOL_MUTE=$(grep -q '"muted"[[:space:]]*:[[:space:]]*true' "$VOL_FILE" && echo 1 || echo 0)
            [ -n "$VOL_PCT" ] || VOL_PCT=100
          fi
          pactl load-module module-alsa-sink device=default tsched=1 tsched_buffer_size=11520 tsched_buffer_watermark=5760 rate=48000 channels=2 format=s16le >/dev/null 2>&1 \\
            || pactl load-module module-alsa-sink device=default >/dev/null 2>&1 || true
          sleep 0.3
          export PULSE_LATENCY_MSEC=60
          export PIPEWIRE_LATENCY=2880/48000
          SINK=$(pactl list short sinks 2>/dev/null | awk '!/auto_null/{{print $2; exit}}')
          if [ -n "$SINK" ]; then
            pactl set-default-sink "$SINK" >/dev/null 2>&1 || true
            pactl suspend-sink "$SINK" 0 >/dev/null 2>&1 || true
            pactl set-sink-volume "$SINK" "${{VOL_PCT}}%" >/dev/null 2>&1 || true
            pactl set-sink-mute "$SINK" "$VOL_MUTE" >/dev/null 2>&1 || true
            export PULSE_SINK="$SINK"
            export NFSU2_KODI_VOLUME="$VOL_PCT"
            export NFSU2_KODI_MUTED="$VOL_MUTE"
            echo "[wrapper] PULSE_SINK=$SINK volume=${{VOL_PCT}}% mute=$VOL_MUTE (from Kodi)" >>"$LOG"
            # DRM/HDMI on this box plays the picture ~1s ahead of the sound.
            # Negative port offset makes Pulse report less latency so clients
            # queue less and the sound comes out sooner. Pulse clamps at 0.
            pactl list sinks 2>/dev/null | awk -v sink="$SINK" '
              $1=="Name:" {{cur=$2}}
              cur==sink && /latency offset/ {{
                name=$1; sub(/:$/, "", name); print name
              }}
              cur==sink && $1=="Active" && $2=="Port:" {{print $3}}
            ' | while read -r port; do
              [ -n "$port" ] || continue
              pactl set-port-latency-offset "$SINK" "$port" -1000000 >/dev/null 2>&1 || true
            done
            echo "[wrapper] audio lead -1000000 usec on $SINK" >>"$LOG"
          fi
          export PULSE_SERVER="${{PULSE_SERVER:-unix:/var/run/pulse/native}}"
          export SDL_AUDIODRIVER=pulse
        fi

        if [ -z "$DISPLAY" ] && [ -d /tmp/.X11-unix ]; then
          for s in /tmp/.X11-unix/X*; do
            [ -e "$s" ] || continue
            n=$(basename "$s" | sed 's/^X//')
            export DISPLAY=":$n"
            break
          done
        fi

        "$PYTHON" "$WORKER" "$CONFIG" >>"$LOG" 2>&1
        CODE=$?
        echo "[wrapper] worker exit $CODE" >>"$LOG"

        if [ "$CODE" -ne 0 ] && [ ! -s "$ERR" ]; then
          echo "Game session failed (exit $CODE). See engine.log" >"$ERR"
        fi

        # trap EXIT starts kodi
        exit $CODE
        """
    )
    path = wrapper_path()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(script)
    os.chmod(path, os.stat(path).st_mode | 0o111)
    return path


def can_take_display() -> Tuple[bool, str]:
    system = runtime.host_os()
    if system == "windows":
        return True, "windows"
    if system == "darwin":
        return True, "macos"
    if runtime.has_x11():
        return True, "libreelec-x11" if is_libreelec() else "x11"
    if runtime.has_wayland() and not is_libreelec():
        return True, "wayland"
    if is_libreelec() and os.path.isdir("/tmp/.X11-unix"):
        try:
            if any(n.startswith("X") for n in os.listdir("/tmp/.X11-unix")):
                return True, "libreelec-x11"
        except OSError:
            pass
    # LibreELEC / CoreELEC Generic → DRM compat (cage)
    if is_libreelec() or runtime.is_gbm_only() or os.path.isdir("/storage/.kodi"):
        return True, "libreelec-gbm-compat"
    return True, "compat-fallback"


def launch(
    url: str,
    *,
    auto_play: bool = True,
    kiosk: bool = True,
    mute_kodi: bool = True,
) -> Tuple[bool, str]:
    kiosk = True
    clear_last_error()
    _ok, mode = can_take_display()
    addon_path = _addon_fs_path()

    # Auto-bootstrap deps; cage/GBM only on appliance GBM — never on desktop / Win / mac
    from . import bootstrap

    desktop_display = runtime.is_desktop_host() or mode in ("windows", "macos", "x11", "wayland")
    if is_libreelec() and mode in ("libreelec-gbm-compat",) and not runtime.has_display():
        desktop_display = False
    needs_gbm = (not desktop_display) and (
        mode == "libreelec-gbm-compat"
        or runtime.is_gbm_only()
        or (is_libreelec() and mode not in ("libreelec-x11", "x11", "wayland"))
    )
    cage = None

    def _splash(msg: str) -> None:
        try:
            from . import session as session_mod

            session_mod.update_splash_status(msg)
        except Exception:
            pass

    _splash(
        "Bootstrapping desktop runtime…"
        if desktop_display
        else "Bootstrapping game dependencies…"
    )
    ok_b, bmsg = bootstrap.ensure_bootstrap(addon_path)
    _log(bmsg)
    if needs_gbm:
        mode = "libreelec-gbm-compat"
        _splash("Preparing LibreELEC display handoff…")
        ok_c, cage_or = compat.ensure(addon_path)
        if not ok_b:
            return False, f"Bootstrap failed:\n{bmsg}"
        if not ok_c:
            if str(cage_or).startswith("arch-unsupported:"):
                return False, (
                    "This device CPU arch cannot use the LibreELEC GBM cage "
                    f"({cage_or}).\n"
                    "Underground 2 Revived's fullscreen DRM path is for x86_64 "
                    "LibreELEC/CoreELEC Generic.\n"
                    "On ARM / other SoCs use a desktop display (X11/Wayland) build "
                    "or a box with WebGPU + cage support."
                )
            return False, (
                f"Display handoff (cage) failed:\n{cage_or}\n\n"
                f"{compat.diagnose(addon_path)}"
            )
        cage = cage_or
    elif not ok_b and not desktop_display:
        return False, f"Bootstrap failed:\n{bmsg}"

    try:
        backend = ensure_backend()
    except Exception as exc:
        return False, f"Game runtime missing: {exc}"

    try:
        port = int(ADDON.getSetting("cdp_port") or "9222")
    except ValueError:
        port = 9222

    from .profile import (
        ensure_ini_has_roam_name,
        read_cached_cloud_nick,
        read_cloud_seed,
        sync_addon_settings_into_profile,
        write_cloud_seed,
    )

    prof = sync_addon_settings_into_profile(get_profile())
    cached_nick = read_cached_cloud_nick()
    if cached_nick and not (prof.get("roam_name") or "").strip():
        prof.set("roam_name", cached_nick, persist=True)
        try:
            ADDON.setSetting("roam_name", cached_nick)
        except Exception:
            pass
        _log(f"restored roam_name from cloud cache: {cached_nick}")
    ini = ensure_ini_has_roam_name(prof.to_ini(), cached_nick or prof.get("roam_name") or "")
    cloud_seed = read_cloud_seed()
    if cloud_seed:
        try:
            write_cloud_seed(cloud_seed)  # normalize + engine/cloud_seed.txt backup
        except Exception:
            pass
    _log(f"cloud_seed ready={bool(cloud_seed)} chars={len(cloud_seed)} words={len(cloud_seed.split())}")
    # Snapshot Kodi volume/mute BEFORE any mute-for-handoff (JSON-RPC while Kodi lives)
    try:
        from . import audio as audio_mod

        vol, muted = audio_mod.snapshot_kodi_volume()
        _log(f"Kodi volume snapshot {vol}% muted={muted}")
    except Exception as vol_exc:
        _log(f"volume snapshot: {vol_exc}")
    try:
        from . import langutil

        langutil.write_kodi_locale_marker()
    except Exception as loc_exc:
        _log(f"locale marker: {loc_exc}")
    try:
        from . import ports as ports_mod

        active_port = ports_mod.get_port()
        inject_profile = bool(active_port.inject_profile)
        port_id = active_port.id
    except Exception:
        inject_profile = True
        port_id = "nfsu2"
    write_launch_config(
        url=url,
        ini_text=ini,
        auto_play=auto_play,
        kiosk=True,
        port=port,
        backend=backend,
        display_mode=mode,
        cloud_seed=cloud_seed,
        inject_profile=inject_profile,
        port_id=port_id,
    )

    _log(f"mode={mode} backend={backend} url={url}")

    # Desktop / MX is first-class: never force LE DRM handoff when a real display exists
    if desktop_display:
        use_wrapper = False
        _log("desktop display detected — inplace WebGPU host (no cage/systemd handoff)")
    else:
        # LibreELEC: never inplace window — always DRM/X handoff wrapper
        le_release = (ADDON.getSetting("le_release_display") or "true").lower()
        use_wrapper = is_libreelec() and le_release not in ("false", "0", "no")
        if mode == "libreelec-gbm-compat":
            use_wrapper = True

    if use_wrapper:
        if mode == "libreelec-gbm-compat" and cage:
            # Session script fallback must also start on black boot HTML — never landing URL.
            try:
                runtime.ensure_chrome_gpu_prefs()
            except Exception:
                pass
            chrome_args = runtime.build_launch_args(
                backend, runtime.boot_blank_url(), port=port, kiosk=True, ozone="wayland"
            )
            chrome_args = [
                (
                    f"--user-data-dir={runtime.chrome_profile_dir()}"
                    if a.startswith("--user-data-dir=")
                    else a
                )
                for a in chrome_args
            ]
            compat.write_session_script(
                dest=session_path(),
                cage=cage,
                chrome_args=chrome_args,
                addon_path=addon_path,
            )
        wrapper = write_wrapper_script()
        _log(f"launching handoff outside kodi cgroup: {wrapper}")

        _splash(f"Starting {port_id} — releasing display…")
        try:
            if mute_kodi:
                try:
                    if not xbmc.getCondVisibility("Player.Muted"):
                        xbmc.executebuiltin("Action(Mute)")
                except Exception:
                    pass
            marker = os.path.join(engine_dir(), "session_pending")
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("1\n")

            # CRITICAL on LibreELEC: child of kodi.bin dies with kodi.service cgroup.
            # systemd-run starts an independent oneshot outside that cgroup.
            unit = "nfsu2-engine-session.service"
            ok_run, run_msg = _start_outside_kodi_cgroup(wrapper, unit)
            if not ok_run:
                return False, run_msg

            time.sleep(0.5)
            # Optional soft quit — session unit already kills kodi for DRM
            try:
                xbmc.executebuiltin("Quit")
            except Exception:
                pass
            return True, ""
        except OSError as exc:
            return False, str(exc)

    from . import launcher as launcher_mod

    _log(f"inplace launch mode={mode} backend={backend}")
    return launcher_mod.launch_site_inplace(
        url,
        backend=backend,
        inject_profile=inject_profile,
        auto_play=auto_play,
        kiosk=kiosk,
        mute_kodi=mute_kodi,
        port=port,
    )
