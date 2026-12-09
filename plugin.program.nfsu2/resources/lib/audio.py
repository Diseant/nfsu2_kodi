# -*- coding: utf-8 -*-
"""
LibreELEC audio handoff: free ALSA from Kodi, open Pulse sink Chrome can use.

Volume/mute follow Kodi exactly (JSON-RPC Application.GetProperties while Kodi
is up, else guisettings <audio><fvolumelevel>/<mute>). Never force 100%.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Optional, Tuple
from urllib.error import URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET


def _log(msg: str) -> None:
    print(f"[audio] {msg}", flush=True)


def kodi_guisettings_path() -> str:
    for path in (
        "/storage/.kodi/userdata/guisettings.xml",
        os.path.expanduser("~/.kodi/userdata/guisettings.xml"),
    ):
        if os.path.isfile(path):
            return path
    return "/storage/.kodi/userdata/guisettings.xml"


def volume_snapshot_path() -> str:
    for base in (
        "/storage/.kodi/userdata/addon_data/plugin.program.nfsu2/engine",
        os.path.expanduser("~/.kodi/userdata/addon_data/plugin.program.nfsu2/engine"),
    ):
        if os.path.isdir(os.path.dirname(base)) or os.path.isdir("/storage/.kodi"):
            os.makedirs(base, exist_ok=True)
            return os.path.join(base, "kodi_volume.json")
    return "/tmp/nfsu2-kodi-volume.json"


def read_kodi_alsa_device() -> Tuple[str, str]:
    """
    Returns (alsa_device, human_label) from Kodi guisettings.
    Example: ('default', 'Default (HD-Audio Generic …)')
    """
    path = kodi_guisettings_path()
    raw = ""
    label = "Default"
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        for node in root.iter("setting"):
            if node.get("id") == "audiooutput.audiodevice":
                raw = (node.text or "").strip()
                break
    except Exception as exc:
        _log(f"guisettings read failed: {exc}")

    # Formats: ALSA:default|Label   or  PULSE:sink_name|Label  or  ALSA:hdmi:CARD=Generic,DEV=0|…
    if raw.startswith("ALSA:"):
        rest = raw[5:]
        device, _, lab = rest.partition("|")
        return (device.strip() or "default"), (lab.strip() or device)
    if raw.startswith("PULSE:"):
        rest = raw[6:]
        sink, _, lab = rest.partition("|")
        return ("default", lab.strip() or sink.strip() or "Pulse")
    return "default", label


def _jsonrpc_volume() -> Optional[Tuple[int, bool]]:
    """Live Kodi volume 0–100 + muted via JSON-RPC (best while Kodi still runs)."""
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "method": "Application.GetProperties",
            "params": {"properties": ["volume", "muted"]},
            "id": 1,
        }
    ).encode("utf-8")
    for url in (
        "http://127.0.0.1:8080/jsonrpc",
        "http://127.0.0.1:80/jsonrpc",
        "http://localhost:8080/jsonrpc",
    ):
        try:
            req = Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            result = data.get("result") or {}
            if "volume" in result:
                vol = int(result.get("volume") or 0)
                muted = bool(result.get("muted"))
                return max(0, min(100, vol)), muted
        except (URLError, OSError, ValueError, TypeError, KeyError):
            continue
    # xbmc Python API when running inside Kodi
    try:
        import xbmc  # type: ignore

        vol = int(xbmc.getInfoLabel("Player.Volume") or "")  # often empty
    except Exception:
        pass
    try:
        import xbmc  # type: ignore

        # Kodi 19+: JSON via executeJSONRPC
        raw = xbmc.executeJSONRPC(
            '{"jsonrpc":"2.0","method":"Application.GetProperties",'
            '"params":{"properties":["volume","muted"]},"id":1}'
        )
        data = json.loads(raw)
        result = data.get("result") or {}
        if "volume" in result:
            return max(0, min(100, int(result["volume"]))), bool(result.get("muted"))
    except Exception:
        pass
    return None


def _guisettings_volume() -> Tuple[int, bool]:
    """Fallback: <audio><fvolumelevel>0..1</fvolumelevel><mute>…"""
    path = kodi_guisettings_path()
    vol_f = 1.0
    muted = False
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        audio = root.find("audio")
        if audio is not None:
            mute_el = audio.find("mute")
            if mute_el is not None and (mute_el.text or "").strip().lower() in (
                "true",
                "1",
                "yes",
            ):
                muted = True
            fv = audio.find("fvolumelevel")
            if fv is not None and fv.text:
                vol_f = float(fv.text.strip())
    except Exception as exc:
        _log(f"volume from guisettings failed: {exc}")
    pct = int(round(max(0.0, min(1.0, vol_f)) * 100.0))
    return pct, muted


def read_kodi_volume() -> Tuple[int, bool]:
    """
    Returns (volume_percent 0–100, muted) matching Kodi UI.
    Prefer live JSON-RPC, then snapshot file, then guisettings.
    """
    live = _jsonrpc_volume()
    if live is not None:
        return live
    snap = volume_snapshot_path()
    if os.path.isfile(snap):
        try:
            with open(snap, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return max(0, min(100, int(data.get("volume", 100)))), bool(data.get("muted"))
        except Exception:
            pass
    return _guisettings_volume()


def write_volume_snapshot(vol: int, muted: bool) -> None:
    """Persist session volume (Kodi snapshot + remote VOL+/− during game)."""
    path = volume_snapshot_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "volume": int(max(0, min(100, vol))),
                    "muted": bool(muted),
                    "ts": time.time(),
                },
                fh,
            )
    except OSError as exc:
        _log(f"volume snapshot write failed: {exc}")


def snapshot_kodi_volume() -> Tuple[int, bool]:
    """Call while Kodi is still alive — persist for wrapper after kill."""
    live = _jsonrpc_volume()
    if live is None:
        live = _guisettings_volume()
    vol, muted = live
    write_volume_snapshot(vol, muted)
    _log(f"snapshot Kodi volume={vol}% muted={muted} → {volume_snapshot_path()}")
    return vol, muted


def adjust_volume(delta: int = 0, *, toggle_mute: bool = False) -> Tuple[int, bool]:
    """Change volume like Kodi (step % / mute). Applies Pulse + snapshot."""
    vol, muted = read_kodi_volume()
    if toggle_mute:
        muted = not muted
    else:
        vol = max(0, min(100, int(vol) + int(delta)))
        if delta != 0:
            muted = False
    apply_volume_to_sink("@DEFAULT_SINK@", vol, muted)
    write_volume_snapshot(vol, muted)
    return vol, muted


# Chrome/Pulse default is a ~2s tsched buffer; the watermark is about half of that,
# which is the "~1 second later" delay. 60ms is low enough to feel realtime and
# large enough that HDMI on the T640 does not underrun (crackle).
PULSE_LATENCY_MSEC = "60"
PIPEWIRE_QUANTUM = "2880/48000"  # 60 ms at 48 kHz
_TSCHED_BUFFER_BYTES = "11520"  # 48000 * 0.060 * 2ch * 2 bytes
_TSCHED_WATERMARK_BYTES = "5760"


def _pactl(*args: str, timeout: float = 8.0) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["pactl", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or b"").decode("utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def apply_volume_to_sink(sink: str, volume_pct: Optional[int] = None, muted: Optional[bool] = None) -> None:
    """Set Pulse sink (+ all non-null sinks) to Kodi volume/mute."""
    if volume_pct is None or muted is None:
        volume_pct, muted = read_kodi_volume()
    volume_pct = max(0, min(100, int(volume_pct)))
    vol_arg = f"{volume_pct}%"
    mute_arg = "1" if muted else "0"
    _pactl("set-sink-volume", sink, vol_arg)
    _pactl("set-sink-mute", sink, mute_arg)
    # Mirror onto duplicate alsa_output.default.* modules
    _c, sinks_out = _pactl("list", "short", "sinks")
    for line in sinks_out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[1]
        if "null" in name.lower():
            continue
        _pactl("set-sink-volume", name, vol_arg)
        _pactl("set-sink-mute", name, mute_arg)
        _pactl("suspend-sink", name, "0")
    # Also clamp any active sink-inputs (Chrome) to same level
    _c, inputs = _pactl("list", "short", "sink-inputs")
    for line in inputs.splitlines():
        parts = line.split()
        if not parts:
            continue
        idx = parts[0]
        _pactl("set-sink-input-volume", idx, vol_arg)
        _pactl("set-sink-input-mute", idx, mute_arg)
    _log(f"Pulse volume → {vol_arg} mute={muted} (from Kodi)")


# LibreELEC DRM/HDMI plays the picture about a second ahead of the sound.
# Pulse adds this to the sink's reported latency. Negative means "device is
# faster than you think", so clients keep less audio queued and the sound
# comes out sooner. Pulse clamps a negative total at 0, so the 60ms buffer
# cannot be asked to play audio that has not been rendered yet.
LE_AUDIO_LEAD_USEC = -1_000_000


def le_drm_session() -> bool:
    """True only on the LibreELEC/CoreELEC DRM appliance, never desktop X11."""
    if os.environ.get("NFSU2_DISPLAY_MODE") == "libreelec-gbm-compat":
        return True
    if os.path.isdir("/storage/.kodi") and not os.path.isdir("/tmp/.X11-unix"):
        return True
    return False


def _sink_ports(dump: str, sink_name: str) -> list:
    ports = []
    current = ""
    in_ports = False
    for line in (dump or "").splitlines():
        if line.startswith("Name:"):
            current = line.split(":", 1)[1].strip()
            in_ports = False
            continue
        if current != sink_name:
            continue
        stripped = line.strip()
        if stripped.startswith("Ports:"):
            in_ports = True
            continue
        if stripped.lower().startswith("active port:"):
            name = stripped.split(":", 1)[1].strip()
            if name and name not in ports:
                ports.append(name)
            continue
        if not in_ports:
            continue
        if line and not line[0].isspace():
            in_ports = False
            continue
        if ":" not in stripped:
            continue
        name = stripped.split(":", 1)[0].strip()
        if name and " " not in name and name not in ports:
            ports.append(name)
    return ports


def apply_le_audio_lead(sink: Optional[str] = None, *, force: bool = False) -> None:
    """Shift LibreELEC DRM audio 1s earlier so it lines up with the picture.

    Desktop / X11 / Wayland sessions are left alone. Volume is not touched.
    """
    if not force and not le_drm_session():
        return
    _code, dump = _pactl("list", "sinks")
    names: list = []
    if sink and sink != "@DEFAULT_SINK@":
        names.append(sink)
    else:
        _c, short = _pactl("list", "short", "sinks")
        for line in short.splitlines():
            parts = line.split()
            if len(parts) >= 2 and "null" not in parts[1].lower():
                names.append(parts[1])
    applied = 0
    for name in names:
        for port in _sink_ports(dump, name):
            code, out = _pactl(
                "set-port-latency-offset", name, port, str(LE_AUDIO_LEAD_USEC)
            )
            if code == 0:
                applied += 1
            else:
                _log(f"audio lead {name} {port}: {out.strip()}")
    _log(f"LibreELEC DRM audio lead {LE_AUDIO_LEAD_USEC} usec on {applied} port(s)")


def _configured_latency_usec(dump: str) -> int:
    vals = [int(n) for n in re.findall(r"configured\s+(\d+)\s+usec", dump or "", flags=re.I)]
    if not vals:
        vals = [int(n) for n in re.findall(r"Latency:\s*(\d+)\s+usec", dump or "", flags=re.I)]
    return max(vals) if vals else 0


def _unload_alsa_sink_modules() -> None:
    """Drop fat module-alsa-sink instances so we can reload a short buffer."""
    _code, out = _pactl("list", "short", "modules")
    for line in out.splitlines():
        parts = line.split("\t") if "\t" in line else line.split()
        if len(parts) >= 2 and parts[1] == "module-alsa-sink":
            _pactl("unload-module", parts[0])


def _load_low_latency_sink(device: str) -> Tuple[int, str]:
    """module-alsa-sink with a 60ms timer buffer (not Pulse's 2s default)."""
    dev = device or "default"
    return _pactl(
        "load-module",
        "module-alsa-sink",
        f"device={dev}",
        "tsched=1",
        f"tsched_buffer_size={_TSCHED_BUFFER_BYTES}",
        f"tsched_buffer_watermark={_TSCHED_WATERMARK_BYTES}",
        "rate=48000",
        "channels=2",
        "format=s16le",
    )


def ensure_pulse_sink_for_game(alsa_device: Optional[str] = None) -> Tuple[bool, str]:
    """
    After Kodi released ALSA: ensure a real Pulse sink exists and is default.
    Volume/mute copied from Kodi — never forced to 100%.
    """
    device, label = read_kodi_alsa_device()
    if alsa_device:
        device = alsa_device

    code, info = _pactl("info")
    if code != 0:
        return False, f"pactl unavailable: {info.strip()}"

    _c, sinks_out = _pactl("list", "short", "sinks")
    sinks = []
    for line in sinks_out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            sinks.append(parts[1])

    target = None
    for name in sinks:
        if "null" not in name.lower():
            target = name
            break

    _code_lat, sink_dump = _pactl("list", "sinks")
    if target and _configured_latency_usec(sink_dump) > 150_000:
        _log(
            "Pulse configured latency "
            f"{_configured_latency_usec(sink_dump)} usec — reloading 60ms ALSA sink"
        )
        _unload_alsa_sink_modules()
        target = None
        time.sleep(0.2)

    if not target:
        _log(f"loading low-latency module-alsa-sink device={device!r} (from Kodi: {label})")
        code, out = _load_low_latency_sink(device)
        if code != 0:
            code, out = _load_low_latency_sink("default")
        if code != 0:
            code, out = _load_low_latency_sink("hdmi:CARD=Generic,DEV=0")
        if code != 0:
            # Last resort: stock sink. Chrome still requests PULSE_LATENCY_MSEC.
            code, out = _pactl("load-module", "module-alsa-sink", "device=default")
        if code != 0:
            return False, f"cannot load alsa sink: {out.strip()}"
        time.sleep(0.3)
        _c, sinks_out = _pactl("list", "short", "sinks")
        for line in sinks_out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and "null" not in parts[1].lower():
                target = parts[1]
                break

    if not target:
        return False, "no usable Pulse sink after ALSA load"

    _pactl("set-default-sink", target)
    _pactl("suspend-sink", target, "0")
    vol, muted = read_kodi_volume()
    apply_volume_to_sink(target, vol, muted)
    apply_le_audio_lead(target)
    _log(f"default sink → {target} (Kodi ALSA={device}, vol={vol}% muted={muted})")
    return True, target


def _addon_setting(key: str, default: str = "") -> str:
    try:
        import xbmcaddon

        raw = xbmcaddon.Addon().getSetting(key)
        if raw is None or str(raw).strip() == "":
            return default
        return str(raw).strip()
    except Exception:
        return default


def chrome_audio_backend() -> str:
    raw = (_addon_setting("chrome_audio_backend", "auto") or "auto").strip().lower()
    if raw not in ("auto", "pulse", "alsa"):
        return "auto"
    return raw


def chrome_force_unmute() -> bool:
    raw = (_addon_setting("chrome_force_unmute", "true") or "true").strip().lower()
    return raw in ("true", "1", "yes", "on")


def resolve_output_device() -> Tuple[str, str]:
    """Prefer plugin override, else Kodi ALSA device."""
    override = (_addon_setting("chrome_audio_device", "") or "").strip()
    if override:
        return override, f"plugin:{override}"
    return read_kodi_alsa_device()


def apply_audio_env(env: dict) -> dict:
    """Set Pulse/ALSA env for Chrome from plugin backend + Kodi volume.

    Chromebook / ChromeOS often has silent Chrome until Pulse sink is forced
    or ALSA device is pinned via --alsa-output-device.
    """
    env = dict(env)
    backend = chrome_audio_backend()
    device, label = resolve_output_device()
    vol, muted = read_kodi_volume()
    if chrome_force_unmute() and muted:
        muted = False
        _log("force unmute: ignoring Kodi mute for game session")
    env["NFSU2_KODI_VOLUME"] = str(vol)
    env["NFSU2_KODI_MUTED"] = "1" if muted else "0"
    env["NFSU2_AUDIO_BACKEND"] = backend
    env["NFSU2_ALSA_DEVICE"] = device or ""
    env.setdefault("ALSA_CARD", "")
    # Ask Pulse and PipeWire for ~60ms. Without this Chrome inherits the sink's
    # ~1s watermark (half of the default 2s tsched buffer).
    env["PULSE_LATENCY_MSEC"] = PULSE_LATENCY_MSEC
    env["PIPEWIRE_LATENCY"] = PIPEWIRE_QUANTUM

    use_pulse = backend in ("auto", "pulse")
    use_alsa = backend == "alsa" or (backend == "auto" and not use_pulse)

    if use_pulse:
        ok, sink_or_err = ensure_pulse_sink_for_game()
        env["PULSE_SERVER"] = env.get("PULSE_SERVER") or "unix:/var/run/pulse/native"
        if os.path.exists("/run/user/0/pulse/native"):
            env["PULSE_SERVER"] = "unix:/run/user/0/pulse/native"
        elif os.path.exists("/var/run/pulse/native"):
            env["PULSE_SERVER"] = "unix:/var/run/pulse/native"
        if ok:
            env["PULSE_SINK"] = sink_or_err
            env["PULSE_RUNTIME_PATH"] = env.get("PULSE_RUNTIME_PATH") or "/var/run/pulse"
            env["PULSE_PROP_media.role"] = "game"
            env["SDL_AUDIODRIVER"] = "pulse"
            env["AE_SINK"] = "PULSE"
            _log(f"backend={backend} PULSE_SINK={sink_or_err} vol={vol}% muted={muted}")
            if backend == "pulse":
                return env
            # auto: Pulse ok — still keep ALSA device hint for Chrome flags
            return env
        _log(f"pulse setup warning: {sink_or_err}; falling back toward ALSA")
        use_alsa = True

    if use_alsa or backend == "alsa":
        env["SDL_AUDIODRIVER"] = "alsa"
        env["AE_SINK"] = "ALSA"
        if device:
            env["ALSA_DEVICE"] = device
        # Avoid steering Chrome at a dead Pulse default when forcing ALSA
        if backend == "alsa":
            env.pop("PULSE_SINK", None)
        _log(f"backend={backend} ALSA device={device or label} vol={vol}% muted={muted}")
    return env


def chrome_audio_flags() -> list:
    """Extra Chrome flags for autoplay + Pulse/ALSA device (Chromebook silent fix)."""
    device, _ = resolve_output_device()
    backend = chrome_audio_backend()
    flags = [
        # ~27ms at 48 kHz. Pulse client latency is PULSE_LATENCY_MSEC (60).
        # Resampler stays ON (44.1 → 48 kHz HDMI crackles when it is forced off).
        # AudioServiceSandbox is disabled in the single --disable-features list
        # (a second flag would replace it). Out-of-process audio stays on so the
        # GPU thread cannot starve the mixer.
        "--audio-buffer-size=1280",
    ]
    if chrome_force_unmute():
        flags.append("--autoplay-policy=no-user-gesture-required")
    # auto/pulse: Chrome follows PULSE_SINK + PULSE_LATENCY_MSEC. Pinning
    # --alsa-output-device makes Chrome open ALSA itself and skip that path
    # (large ALSA period ≈ 1s delay, and it fights Pulse for the HDMI device).
    if device and backend == "alsa":
        flags.append(f"--alsa-output-device={device}")
    return flags


def cdp_volume_js(volume_pct: Optional[int] = None, muted: Optional[bool] = None) -> str:
    """JS snippet: clamp HTMLMediaElement + AudioContext gain to Kodi level."""
    if volume_pct is None or muted is None:
        volume_pct, muted = read_kodi_volume()
    volume_pct = max(0, min(100, int(volume_pct)))
    gain = 0.0 if muted else (volume_pct / 100.0)
    return f"""
(() => {{
  const gain = {gain};
  const muted = {str(bool(muted)).lower()};
  window.__nfsu2KodiVolume = {{ pct: {volume_pct}, muted, gain }};
  try {{
    document.querySelectorAll('audio, video').forEach((el) => {{
      try {{ el.volume = gain; el.muted = muted; }} catch (e) {{}}
    }});
  }} catch (e) {{}}
  try {{
    (window.__nfsu2GameACs || []).forEach((c) => {{
      try {{
        if (!c.__nfsu2Gain) {{
          const g = c.createGain();
          g.connect(c.destination);
          c.__nfsu2Gain = g;
        }}
        c.__nfsu2Gain.gain.value = gain;
      }} catch (e) {{}}
    }});
  }} catch (e) {{}}
  return 'vol:' + {volume_pct} + (muted ? ':mute' : '');
}})()
"""
