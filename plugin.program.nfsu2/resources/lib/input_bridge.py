# -*- coding: utf-8 -*-
"""
Kodi-core remote + gamepad bridge for LibreELEC DRM handoff.

Same /dev/input devices Kodi uses (USB remote, CEC HID, joysticks) → CDP /
JS virtual gamepad so official nfsu2.xyz stays controllable.

Exit (return to Kodi):
  - Stop, Exit, Red  → immediate exit
  - Home → site menu (#menu); the menu stays until the player closes it
  - Home again while that menu is open → "Wyjść do Kodi?" (OK confirms)
  - Home held ~1.2s → exit immediately
  - Back while the menu or exit dialog is open → the same dialog (arrows + OK)
  - Back short in freeroam → site Escape; hold / triple Back → exit
Physical gamepads are NOT opened here (Chrome native Gamepad API).
"""

from __future__ import annotations

import errno
import json
import os
import select
import struct
import threading
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import cdp

EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
EV_ABS = 0x03

KEY_UP = 103
KEY_DOWN = 108
KEY_LEFT = 105
KEY_RIGHT = 106
KEY_ENTER = 28
KEY_ESC = 1
KEY_BACKSPACE = 14
KEY_SPACE = 57
KEY_TAB = 15
KEY_HOME = 102
KEY_END = 107
KEY_PAGEUP = 104
KEY_PAGEDOWN = 109
KEY_PLAYPAUSE = 164
KEY_PLAYCD = 200
KEY_PLAY = 207
KEY_STOP = 128
KEY_STOPCD = 166
KEY_NEXTSONG = 163
KEY_PREVIOUSSONG = 165
KEY_HOMEPAGE = 172
KEY_BACK = 158
KEY_FORWARD = 159
KEY_MENU = 139
KEY_SELECT = 0x161
KEY_OK = 0x160
KEY_EXIT = 174
KEY_CONTEXT_MENU = 0x1B2
KEY_INFO = 0x166
KEY_RED = 0x18E
KEY_GREEN = 0x18F
KEY_YELLOW = 0x190
KEY_BLUE = 0x191
KEY_VOLUMEUP = 115
KEY_VOLUMEDOWN = 114
KEY_MUTE = 113
KEY_CHANNELUP = 0x192
KEY_CHANNELDOWN = 0x193
KEY_RECORD = 167
KEY_REWIND = 168
KEY_FASTFORWARD = 208
KEY_NUMERIC_0 = 11
KEY_NUMERIC_1 = 2
KEY_NUMERIC_2 = 3
KEY_NUMERIC_3 = 4
KEY_NUMERIC_4 = 5
KEY_NUMERIC_5 = 6
KEY_NUMERIC_6 = 7
KEY_NUMERIC_7 = 8
KEY_NUMERIC_8 = 9
KEY_NUMERIC_9 = 10

# Gamepad / joystick buttons (linux/input-event-codes.h)
BTN_SOUTH = 0x130  # A
BTN_EAST = 0x131  # B
BTN_NORTH = 0x133  # X / Y depending on mapping
BTN_WEST = 0x134
BTN_TL = 0x136
BTN_TR = 0x137
BTN_TL2 = 0x138
BTN_TR2 = 0x139
BTN_SELECT = 0x13A
BTN_START = 0x13B
BTN_MODE = 0x13C
BTN_THUMBL = 0x13D
BTN_THUMBR = 0x13E
BTN_DPAD_UP = 0x220
BTN_DPAD_DOWN = 0x221
BTN_DPAD_LEFT = 0x222
BTN_DPAD_RIGHT = 0x223
BTN_GAMEPAD = 0x09F
BTN_JOYSTICK = 0x120
BTN_TRIGGER = 0x120
BTN_THUMB = 0x121
BTN_THUMB2 = 0x122
BTN_TOP = 0x123
BTN_TOP2 = 0x124
BTN_PINKIE = 0x125
BTN_BASE = 0x126
BTN_BASE2 = 0x127
BTN_BASE3 = 0x128
BTN_BASE4 = 0x129
BTN_BASE5 = 0x12A
BTN_BASE6 = 0x12B
BTN_DEAD = 0x12F

ABS_X = 0x00
ABS_Y = 0x01
ABS_Z = 0x02
ABS_RX = 0x03
ABS_RY = 0x04
ABS_RZ = 0x05
ABS_HAT0X = 0x10
ABS_HAT0Y = 0x11
ABS_BRAKE = 0x17
ABS_GAS = 0x18

# Keyboard-like → CDP (Kodi remote layout parity where it maps to game controls)
_KEYMAP: Dict[int, Tuple[str, str, int]] = {
    KEY_UP: ("ArrowUp", "ArrowUp", 38),
    KEY_DOWN: ("ArrowDown", "ArrowDown", 40),
    KEY_LEFT: ("ArrowLeft", "ArrowLeft", 37),
    KEY_RIGHT: ("ArrowRight", "ArrowRight", 39),
    KEY_ENTER: ("Enter", "Enter", 13),
    KEY_SPACE: (" ", "Space", 32),
    KEY_ESC: ("Escape", "Escape", 27),
    KEY_BACKSPACE: ("Backspace", "Backspace", 8),
    KEY_TAB: ("Tab", "Tab", 9),
    KEY_END: ("End", "End", 35),
    KEY_PAGEUP: ("PageUp", "PageUp", 33),
    KEY_PAGEDOWN: ("PageDown", "PageDown", 34),
    KEY_OK: ("Enter", "Enter", 13),
    KEY_SELECT: ("Enter", "Enter", 13),
    KEY_BACK: ("Escape", "Escape", 27),
    KEY_MENU: ("Escape", "Escape", 27),
    KEY_CONTEXT_MENU: ("Escape", "Escape", 27),
    KEY_INFO: ("i", "KeyI", 73),
    KEY_GREEN: ("i", "KeyI", 73),
    KEY_YELLOW: ("Tab", "Tab", 9),
    KEY_BLUE: ("m", "KeyM", 77),
    KEY_PLAYPAUSE: (" ", "Space", 32),
    KEY_PLAY: (" ", "Space", 32),
    KEY_PLAYCD: (" ", "Space", 32),
    KEY_NEXTSONG: ("e", "KeyE", 69),
    KEY_PREVIOUSSONG: ("q", "KeyQ", 81),
    KEY_FORWARD: ("e", "KeyE", 69),
    KEY_FASTFORWARD: ("e", "KeyE", 69),
    KEY_REWIND: ("q", "KeyQ", 81),
    KEY_CHANNELUP: ("PageUp", "PageUp", 33),
    KEY_CHANNELDOWN: ("PageDown", "PageDown", 34),
    KEY_NUMERIC_2: ("ArrowDown", "ArrowDown", 40),
    KEY_NUMERIC_4: ("ArrowLeft", "ArrowLeft", 37),
    KEY_NUMERIC_6: ("ArrowRight", "ArrowRight", 39),
    KEY_NUMERIC_8: ("ArrowUp", "ArrowUp", 38),
    KEY_NUMERIC_5: ("Enter", "Enter", 13),
    KEY_NUMERIC_0: (" ", "Space", 32),
    KEY_NUMERIC_1: ("1", "Digit1", 49),
    KEY_NUMERIC_3: ("3", "Digit3", 51),
    KEY_NUMERIC_7: ("7", "Digit7", 55),
    KEY_NUMERIC_9: ("9", "Digit9", 57),
    # D-pad as keys too
    BTN_DPAD_UP: ("ArrowUp", "ArrowUp", 38),
    BTN_DPAD_DOWN: ("ArrowDown", "ArrowDown", 40),
    BTN_DPAD_LEFT: ("ArrowLeft", "ArrowLeft", 37),
    BTN_DPAD_RIGHT: ("ArrowRight", "ArrowRight", 39),
    BTN_SOUTH: ("Enter", "Enter", 13),
    BTN_EAST: ("Escape", "Escape", 27),
    BTN_WEST: (" ", "Space", 32),
    BTN_NORTH: ("e", "KeyE", 69),
    BTN_START: ("Enter", "Enter", 13),
}

# Immediate exit → Kodi. Home is the site menu and must not end the session.
_EXIT_IMMEDIATE = {
    KEY_EXIT,
    KEY_STOP,
    KEY_STOPCD,
    KEY_RED,
}

# Hold / triple → exit (Back/Esc work as Escape in-game on short press)
_EXIT_HOLD = {KEY_BACK, KEY_ESC, KEY_MENU, BTN_EAST, BTN_SELECT}

_VOLUME_KEYS = {KEY_VOLUMEUP, KEY_VOLUMEDOWN, KEY_MUTE}

_SKIP_NAME_SUBSTR = (
    "power button",
    "video bus",
    "hdmi",
    "hd-audio",
    "pc speaker",
    "lid switch",
    "sleep button",
)

_INPUT_EVENT = struct.Struct("llHHi")


def _log(msg: str) -> None:
    print(f"[input-bridge] {msg}", flush=True)


def list_input_devices() -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    base = "/dev/input"
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        if not name.startswith("event"):
            continue
        path = os.path.join(base, name)
        label = name
        try:
            with open(f"/sys/class/input/{name}/device/name", "r", encoding="utf-8", errors="replace") as fh:
                label = fh.read().strip() or name
        except OSError:
            pass
        out.append((path, label))
    return out


# Physical pads must stay with Chrome's native Gamepad API — opening them in
# the bridge steals/resets the controller ("pad restart") on LibreELEC.
_PAD_NAME_SUBSTR = (
    "joystick",
    "gamepad",
    "xbox",
    "x-box",
    "sony",
    "dualshock",
    "dualsense",
    "wireless controller",
    "nintendo",
    "pro controller",
    "8bitdo",
    "steam",
    "joy-con",
    "controller",
    "wheel",
)


def select_kodi_like_devices(
    devices: Optional[Sequence[Tuple[str, str]]] = None,
) -> List[str]:
    """Remotes / CEC / keyboard only — never exclusive-open physical gamepads."""
    devices = list(devices or list_input_devices())
    chosen: List[str] = []
    for path, label in devices:
        low = label.lower()
        if any(s in low for s in _SKIP_NAME_SUBSTR):
            continue
        if any(tok in low for tok in _PAD_NAME_SUBSTR):
            _log(f"skip pad (native Chrome): {label}")
            continue
        if any(
            tok in low
            for tok in (
                "keyboard",
                "kbd",
                "consumer",
                "remote",
                "xing",
                "flirc",
                "mouse",
                "composite",
                "gpio",
                "cec",
                "usb",
                "2.4g",
                "system control",
            )
        ):
            chosen.append(path)
            continue
        if "usb" in low or "2.4g" in low or "wireless" in low:
            chosen.append(path)
    if not chosen:
        for path, label in devices:
            low = label.lower()
            if any(s in low for s in _SKIP_NAME_SUBSTR):
                continue
            if any(tok in low for tok in _PAD_NAME_SUBSTR):
                continue
            chosen.append(path)
    seen = set()
    uniq = []
    for p in chosen:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _dispatch_key(session: cdp.CDPSession, key: str, code: str, vk: int, pressed: bool) -> None:
    typ = "keyDown" if pressed else "keyUp"
    params = {
        "type": typ,
        "key": key,
        "code": code,
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
    }
    if len(key) == 1:
        params["text"] = key
    session.call("Input.dispatchKeyEvent", params, timeout=2.0)


def _inject_runtime_helpers(session: cdp.CDPSession) -> None:
    prelude = ""
    try:
        from . import langutil

        prelude = langutil.overlay_i18n_js() + "\n"
    except Exception as exc:
        _log(f"overlay i18n: {exc}")
    js = prelude + r"""
(() => {
  try { window.focus(); document.body && document.body.focus(); } catch (e) {}
  // Physical pads: leave Chrome native Gamepad API alone (no override / no reconnect spam).
  if (!window.__nfsu2PadUpdate) {
    window.__nfsu2PadUpdate = function () {};
  }
  window.__nfsu2SetVolume = (pct, muted) => {
      const p = Math.max(0, Math.min(100, +pct || 0));
      const m = !!muted;
      const gain = m ? 0 : (p / 100);
      window.__nfsu2KodiVolume = { pct: p, muted: m, gain };
      try {
        document.querySelectorAll('audio,video').forEach((el) => {
          try { el.volume = gain; el.muted = m; } catch (e) {}
        });
        (window.__nfsu2GameACs || []).forEach((c) => {
          try { if (c.gain) c.gain.gain.value = gain; } catch (e) {}
        });
      } catch (e) {}
      try {
        if (window.__nfsu2ShowVolume) window.__nfsu2ShowVolume(p, m);
        else {
          var words = window.__nfsu2I18n || {};
          var el = document.getElementById('nfsu2-vol-osd');
          if (!el) {
            el = document.createElement('div');
            el.id = 'nfsu2-vol-osd';
            (document.documentElement || document.body).appendChild(el);
          }
          if (!el.querySelector('#nfsu2-vol-track')) {
            el.innerHTML = '<div id="nfsu2-vol-label"></div><div id="nfsu2-vol-pct"></div>'
              + '<div id="nfsu2-vol-track"><div id="nfsu2-vol-fill"></div></div>';
          }
          var label = document.getElementById('nfsu2-vol-label');
          var pctEl = document.getElementById('nfsu2-vol-pct');
          var track = document.getElementById('nfsu2-vol-track');
          var fill = document.getElementById('nfsu2-vol-fill');
          if (label) label.textContent = m ? (words.mute || 'Mute') : (words.volume || 'Volume');
          if (pctEl) pctEl.textContent = p + '%';
          var pin = function (node, prop, value) {
            try { if (node) node.style.setProperty(prop, value, 'important'); } catch (eP) {}
          };
          pin(el, 'position', 'fixed');
          pin(el, 'top', '22px');
          pin(el, 'right', '22px');
          pin(el, 'z-index', '2147483647');
          pin(el, 'width', '228px');
          pin(el, 'padding', '12px 14px 14px');
          pin(el, 'box-sizing', 'border-box');
          pin(el, 'background', 'rgba(8,8,8,.92)');
          pin(el, 'border', '1px solid rgba(200,255,136,.7)');
          pin(el, 'border-radius', '18px');
          pin(el, 'text-align', 'right');
          pin(el, 'pointer-events', 'none');
          pin(el, 'opacity', '1');
          pin(el, 'visibility', 'visible');
          pin(el, 'display', 'block');
          pin(label, 'color', '#d0d0d0');
          pin(label, 'font', 'italic 700 11px/1.2 Helvetica,Arial,sans-serif');
          pin(label, 'letter-spacing', '.16em');
          pin(label, 'text-transform', 'uppercase');
          pin(pctEl, 'color', m ? '#9a9a9a' : '#c8ff00');
          pin(pctEl, 'font', 'italic 700 26px/1 Helvetica,Arial,sans-serif');
          pin(pctEl, 'margin', '4px 0 10px');
          pin(track, 'display', 'block');
          pin(track, 'height', '12px');
          pin(track, 'width', '100%');
          pin(track, 'border-radius', '999px');
          pin(track, 'overflow', 'hidden');
          pin(track, 'background', 'rgba(255,255,255,.22)');
          pin(fill, 'display', 'block');
          pin(fill, 'height', '12px');
          pin(fill, 'width', (m ? 0 : p) + '%');
          pin(fill, 'background', '#c8ff00');
          pin(fill, 'border-radius', '999px');
          clearTimeout(window.__nfsu2VolOsdT);
          window.__nfsu2VolOsdT = setTimeout(function () {
            try {
              el.style.setProperty('opacity', '0', 'important');
              el.style.setProperty('visibility', 'hidden', 'important');
            } catch (eH) {}
          }, 2000);
        }
      } catch (e) {}
      return 'vol:' + p + (m ? ':mute' : '');
    };
  // Exit + volume OSD come from skin_osd (active Kodi skin DialogVolumeBar + UG2 exit)
  var exitHint = (window.__nfsu2I18n && window.__nfsu2I18n.exitHint) || '';
  if (exitHint && !document.getElementById('nfsu2-exit-hint')) {
    const d = document.createElement('div');
    d.id = 'nfsu2-exit-hint';
    d.textContent = exitHint;
    d.style.cssText = 'position:fixed;left:16px;bottom:16px;z-index:2147483647;padding:10px 16px;'
      + 'background:rgba(18,18,18,.88);border:1px solid rgba(200,240,136,.35);color:#c8f088;'
      + 'font:italic 600 13px/1.3 "Helvetica Neue",Helvetica,Arial,sans-serif;letter-spacing:.06em;'
      + 'border-radius:2px;pointer-events:none;opacity:.9';
    document.documentElement.appendChild(d);
    setTimeout(() => { try { d.remove(); } catch (e) {} }, 8000);
  }
  return 'ok';
})()
"""
    try:
        from . import skin_osd

        js = js + "\n" + skin_osd.inject_overlay_js()
    except Exception as exc:
        _log(f"skin_osd: {exc}")
    try:
        session.evaluate(js, await_promise=False, timeout=8.0)
    except Exception as exc:
        _log(f"helpers: {exc}")


def _update_pad_js(session: cdp.CDPSession, axes: List[float], buttons: List[float]) -> None:
    try:
        session.evaluate(
            f"window.__nfsu2PadUpdate && window.__nfsu2PadUpdate({json.dumps(axes)},{json.dumps(buttons)})",
            await_promise=False,
            timeout=2.0,
        )
    except Exception:
        pass


def _load_abs_range(event_name: str, code: int) -> Optional[Tuple[int, int]]:
    """Read abs min/max from sysfs for correct stick/trigger normalization."""
    # absinfo format in sysfs: "min max fuzz flat resolution" under absN or via uevent — try absN files
    for base in (
        f"/sys/class/input/{event_name}/device",
        f"/sys/class/input/{event_name}",
    ):
        # Newer kernels expose abs via capability only; use EVIOCGABS via fallback defaults
        path = os.path.join(base, f"abs{code}")
        if os.path.isfile(path):
            try:
                parts = open(path, "r", encoding="utf-8").read().split()
                if len(parts) >= 2:
                    return int(parts[0]), int(parts[1])
            except (OSError, ValueError):
                pass
    return None


class InputBridge:
    def __init__(self, port: int = 9222, devices: Optional[Iterable[str]] = None) -> None:
        self.port = port
        self.devices = list(devices) if devices is not None else select_kodi_like_devices()
        self._stop = threading.Event()
        self.exit_requested = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._fds: List[int] = []
        self._back_down_at = 0.0
        self._back_taps: List[float] = []
        self._home_down_at = 0.0
        self._home_menu_was_open = False
        self._exit_modal = False
        self._axes = [0.0, 0.0, 0.0, 0.0]
        self._buttons: List[float] = [0.0] * 17
        self._abs_ranges: Dict[Tuple[int, int], Tuple[int, int]] = {}  # (fd,code)->(min,max)
        self._fd_is_gamepad: Dict[int, bool] = {}
        self._fd_event_name: Dict[int, str] = {}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="nfsu2-input-bridge", daemon=True)
        self._thread.start()
        _log(f"started devices={self.devices}")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
        self._close_fds()

    def _request_exit(self, reason: str) -> None:
        _log(f"EXIT → Kodi ({reason})")
        self.exit_requested.set()
        self._stop.set()

    def _close_fds(self) -> None:
        for fd in self._fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self._fds = []

    def _open_fds(self) -> None:
        self._close_fds()
        self._fd_is_gamepad.clear()
        self._fd_event_name.clear()
        for path in self.devices:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                self._fds.append(fd)
                ename = os.path.basename(path)
                self._fd_event_name[fd] = ename
                label = ename
                try:
                    with open(
                        f"/sys/class/input/{ename}/device/name",
                        "r",
                        encoding="utf-8",
                        errors="replace",
                    ) as fh:
                        label = fh.read().strip() or ename
                except OSError:
                    pass
                low = label.lower()
                is_pad = any(
                    t in low
                    for t in (
                        "controller",
                        "gamepad",
                        "joystick",
                        "xbox",
                        "x-box",
                        "dualshock",
                        "dualsense",
                        "nintendo",
                        "pro controller",
                        "8bitdo",
                        "steam",
                        "joy-con",
                    )
                )
                self._fd_is_gamepad[fd] = is_pad
                # Prefetch common abs ranges
                for code in (ABS_X, ABS_Y, ABS_RX, ABS_RY, ABS_Z, ABS_RZ, ABS_GAS, ABS_BRAKE, ABS_HAT0X, ABS_HAT0Y):
                    rng = _load_abs_range(ename, code)
                    if rng:
                        self._abs_ranges[(fd, code)] = rng
                _log(f"listening {path} ({label}) pad={is_pad}")
            except OSError as exc:
                _log(f"open {path}: {exc}")

    def _run(self) -> None:
        session: Optional[cdp.CDPSession] = None
        try:
            session = cdp.CDPSession(port=self.port)
            session.connect(timeout=90.0)
            try:
                session.call("Input.setIgnoreInputEvents", {"ignore": False}, timeout=3.0)
            except Exception:
                pass
            try:
                session.call("Runtime.enable", timeout=3.0)
            except Exception:
                pass
            _inject_runtime_helpers(session)
            self._open_fds()
            if not self._fds:
                _log("no input devices — remote bridge idle")
                while not self._stop.wait(1.0):
                    pass
                return

            last_helpers = 0.0
            while not self._stop.is_set():
                try:
                    readable, _, _ = select.select(self._fds, [], [], 0.35)
                except (OSError, ValueError) as sel_exc:
                    # Reopen carefully — do not thrash devices (pad reset)
                    _log(f"select: {sel_exc}; reopening remotes only")
                    time.sleep(0.4)
                    self._open_fds()
                    continue
                for fd in readable:
                    try:
                        self._drain_fd(fd, session)
                    except OSError:
                        continue
                # Periodically re-inject helpers (exit modal / volume) — never fake pads
                now = time.time()
                if now - last_helpers > 8.0:
                    try:
                        _inject_runtime_helpers(session)
                    except Exception:
                        pass
                    last_helpers = now
        except Exception as exc:
            _log(f"fatal: {exc}")
        finally:
            if session:
                session.close()
            self._close_fds()
            _log("stopped")

    def _norm_abs(self, fd: int, code: int, value: int) -> float:
        key = (fd, code)
        amin, amax = self._abs_ranges.get(key, (-32768, 32767))
        if amax == amin:
            return 0.0
        t = (2.0 * (value - amin) / (amax - amin)) - 1.0
        if abs(t) < 0.10:
            return 0.0
        # Slight stick boost so freeroam steering / look feel responsive
        boosted = max(-1.0, min(1.0, t * 1.08))
        return boosted

    def _norm_trigger(self, fd: int, code: int, value: int) -> float:
        """0..1 trigger axis (Xbox ABS_Z/RZ are 0..255; some pads -32768..32767)."""
        key = (fd, code)
        amin, amax = self._abs_ranges.get(key, (0, 255))
        if amax == amin:
            return 0.0
        # If range looks signed full stick, treat high half as press
        if amin < 0 and amax > 0 and (amax - amin) > 1000:
            t = (value - amin) / float(amax - amin)
        else:
            t = (value - amin) / float(amax - amin)
        t = max(0.0, min(1.0, t))
        if t < 0.04:
            return 0.0
        return t

    def _set_button(self, idx: int, value: float) -> None:
        if 0 <= idx < len(self._buttons):
            self._buttons[idx] = float(value)

    def _drain_fd(self, fd: int, session: cdp.CDPSession) -> None:
        while True:
            try:
                data = os.read(fd, _INPUT_EVENT.size)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return
                raise
            if len(data) < _INPUT_EVENT.size:
                return
            _sec, _usec, etype, code, value = _INPUT_EVENT.unpack(data)

            if etype == EV_KEY:
                self._on_key(session, code, value)
            elif etype == EV_ABS:
                self._on_abs(fd, code, value)

    def _apply_volume_key(self, session: cdp.CDPSession, code: int) -> None:
        """VOL+/VOL−/Mute → Pulse like Kodi + in-page gain."""
        try:
            from . import audio as audio_mod

            if code == KEY_MUTE:
                vol, muted = audio_mod.adjust_volume(0, toggle_mute=True)
            elif code == KEY_VOLUMEUP:
                vol, muted = audio_mod.adjust_volume(+5)
            else:
                vol, muted = audio_mod.adjust_volume(-5)
            _log(f"volume remote → {vol}% muted={muted}")
            try:
                session.evaluate(
                    f"window.__nfsu2SetVolume && window.__nfsu2SetVolume({int(vol)}, {str(bool(muted)).lower()})",
                    await_promise=False,
                    timeout=2.0,
                )
            except Exception:
                pass
        except Exception as exc:
            _log(f"volume: {exc}")

    def _drive_exit_ui(self, session: cdp.CDPSession, action: str) -> str:
        """Drive the quit dialog without forwarding a second Home into the page.

        Cage already delivers Home to Chrome. Dispatching it again toggles
        #menu shut, so this only inspects the page and shows our own dialog.
        """
        js = (
            "(() => {\n"
            f"  var action = {json.dumps(action)};\n"
            """  function modal() {
    var m = document.getElementById('nfsu2-exit-modal');
    if (!m || m.style.display === 'none' || m.style.display === '') return null;
    return m;
  }
  function menuLatched() {
    return !!(window.__nfsu2MenuOpenLatched
      || document.querySelector('#menu[open], dialog#menu[open], dialog.menu[open]'));
  }
  function showModal() {
    if (window.__nfsu2ShowExitModal) window.__nfsu2ShowExitModal();
    if (window.__nfsu2ExitFocus) window.__nfsu2ExitFocus(0);
    return 'exit-modal';
  }
  function confirmExit() {
    if (window.__nfsu2ExitFocus) window.__nfsu2ExitFocus(0);
    if (window.__nfsu2ExitActivate) return window.__nfsu2ExitActivate();
    window.__nfsu2ExitRequested = true;
    try { document.title = 'nfsu2-exit'; } catch (e) {}
    return 'exit';
  }
  if (action === 'home-snap') {
    if (modal()) return 'was-open';
    if (window.__nfsu2MenuOpenLatched) return 'was-open';
    return 'was-closed';
  }
  if (action === 'home-quit') {
    if (modal()) return confirmExit();
    return showModal();
  }
  if (action === 'left') {
    if (!modal()) return 'noop';
    if (window.__nfsu2ExitFocus) window.__nfsu2ExitFocus(0);
    return 'focus-yes';
  }
  if (action === 'right') {
    if (!modal()) return 'noop';
    if (window.__nfsu2ExitFocus) window.__nfsu2ExitFocus(1);
    return 'focus-no';
  }
  if (action === 'confirm') {
    if (!modal()) return 'noop';
    if ((window.__nfsu2ExitFocusIdx || 0) === 0) return confirmExit();
    var m = document.getElementById('nfsu2-exit-modal');
    if (m) m.style.display = 'none';
    return 'modal-close';
  }
  if (action === 'back') {
    var m = modal();
    if (m) { m.style.display = 'none'; return 'modal-close'; }
    if (menuLatched()) return showModal();
    if (window.__nfsu2RealGame) {
      try {
        document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape',code:'Escape',keyCode:27,bubbles:true,cancelable:true}));
        document.dispatchEvent(new KeyboardEvent('keyup', {key:'Escape',code:'Escape',keyCode:27,bubbles:true,cancelable:true}));
      } catch (e) {}
      return 'esc-game';
    }
    return showModal();
  }
  return 'noop';
})()"""
        )
        try:
            val = session.evaluate(js, await_promise=False, timeout=2.0)
        except Exception as exc:
            _log(f"exit ui {action}: {exc}")
            return "err"
        text = str(val or "")
        if text == "exit-modal":
            self._exit_modal = True
        elif text in ("modal-close", "was-closed", "home-menu", "esc-game", "dismiss", "noop", "err"):
            self._exit_modal = False
        elif text == "exit":
            self._exit_modal = False
        return text

    def _finish_exit_action(self, result: str, reason: str) -> None:
        if result == "exit":
            self._request_exit(reason)

    def _on_key(self, session: cdp.CDPSession, code: int, value: int) -> None:
        if value not in (0, 1, 2):
            return
        pressed = value != 0

        # Volume like Kodi (CEC / IR Consumer Control)
        if pressed and code in _VOLUME_KEYS:
            self._apply_volume_key(session, code)
            return

        # Home opens the site menu. Cage delivers that key itself — do not
        # CDP-dispatch a second Home or the menu toggles shut. Hold exits.
        # A later Home, once the menu latch is already set, opens the quit dialog.
        if code in (KEY_HOME, KEY_HOMEPAGE):
            if value == 1:
                self._home_down_at = time.time()
                self._home_menu_was_open = self._drive_exit_ui(session, "home-snap") == "was-open"
                return
            if value == 2 and self._home_down_at and (time.time() - self._home_down_at) >= 1.2:
                self._request_exit("hold-Home")
                return
            if value == 0 and self._home_down_at:
                held = time.time() - self._home_down_at
                self._home_down_at = 0.0
                if held >= 1.2:
                    self._request_exit("hold-Home")
                    return
                if self._home_menu_was_open or self._exit_modal:
                    self._finish_exit_action(
                        self._drive_exit_ui(session, "home-quit"),
                        "home-quit",
                    )
                return
            return

        # Immediate exit
        if pressed and code in _EXIT_IMMEDIATE:
            self._request_exit(f"key {code}")
            return

        # Quit dialog is on screen: arrows and OK stay here, not in the game.
        if self._exit_modal and pressed and code in (
            KEY_LEFT, KEY_RIGHT, KEY_ENTER, KEY_NUMERIC_4, KEY_NUMERIC_6, KEY_NUMERIC_5,
            BTN_DPAD_LEFT, BTN_DPAD_RIGHT, BTN_SOUTH, BTN_START,
        ):
            if code in (KEY_LEFT, KEY_NUMERIC_4, BTN_DPAD_LEFT):
                action = "left"
            elif code in (KEY_RIGHT, KEY_NUMERIC_6, BTN_DPAD_RIGHT):
                action = "right"
            else:
                action = "confirm"
            self._finish_exit_action(self._drive_exit_ui(session, action), "exit-modal-ok")
            return

        # Back/Esc: short → styled exit modal; hold / triple → exit to Kodi
        if code in _EXIT_HOLD:
            if value == 1:
                self._back_down_at = time.time()
                now = time.time()
                self._back_taps = [t for t in self._back_taps if now - t < 1.6]
                self._back_taps.append(now)
                if len(self._back_taps) >= 3:
                    self._request_exit("triple-Back")
                    return
                return  # wait for release / hold — don't forward Esc into the game
            elif value == 2 and self._back_down_at and (time.time() - self._back_down_at) >= 1.2:
                self._request_exit("hold-Back")
                return
            elif value == 0 and self._back_down_at:
                held = time.time() - self._back_down_at
                self._back_down_at = 0.0
                if held >= 1.2:
                    self._request_exit("hold-Back-up")
                    return
                # Short Back: menu or quit dialog → that dialog (arrows + OK).
                # Freeroam with the menu closed → site Escape. Hold/triple still exit.
                self._finish_exit_action(self._drive_exit_ui(session, "back"), "back-quit")
                return

        # Standard gamepad buttons → virtual pad indices (W3C standard mapping)
        # Linux hid-nintendo Pro Controller: SOUTH/EAST/… already use BTN_* codes;
        # ZR/ZL are digital BTN_TR2/TL2 → full RT/LT (throttle/brake).
        pad_map = {
            BTN_SOUTH: 0,  # A
            BTN_EAST: 1,  # B
            BTN_WEST: 2,  # X
            BTN_NORTH: 3,  # Y
            BTN_TL: 4,
            BTN_TR: 5,
            BTN_TL2: 6,  # LT / ZL
            BTN_TR2: 7,  # RT / ZR — throttle
            BTN_SELECT: 8,
            BTN_START: 9,
            BTN_THUMBL: 10,
            BTN_THUMBR: 11,
            BTN_DPAD_UP: 12,
            BTN_DPAD_DOWN: 13,
            BTN_DPAD_LEFT: 14,
            BTN_DPAD_RIGHT: 15,
            BTN_MODE: 16,
            BTN_TRIGGER: 0,
            BTN_THUMB: 1,
            BTN_THUMB2: 2,
            BTN_TOP: 3,
            BTN_TOP2: 4,
            BTN_PINKIE: 5,
            BTN_BASE: 8,
            BTN_BASE2: 9,
        }
        if code in pad_map:
            self._set_button(pad_map[code], 1.0 if pressed else 0.0)

        # Gamepad face/shoulder → Gamepad API only (no keyboard spam that opens menus / slows input)
        is_pad_btn = code in pad_map or code in (
            BTN_SOUTH, BTN_EAST, BTN_WEST, BTN_NORTH,
            BTN_TL, BTN_TR, BTN_TL2, BTN_TR2,
            BTN_SELECT, BTN_START, BTN_THUMBL, BTN_THUMBR,
            BTN_DPAD_UP, BTN_DPAD_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT,
        )
        if is_pad_btn:
            return

        mapping = _KEYMAP.get(code)
        if not mapping:
            return
        key, kcode, vk = mapping
        try:
            if value == 1:
                _dispatch_key(session, key, kcode, vk, True)
            elif value == 0:
                _dispatch_key(session, key, kcode, vk, False)
        except Exception as exc:
            _log(f"cdp key: {exc}")

    def _on_abs(self, fd: int, code: int, value: int) -> None:
        # Sticks (standard): 0=LX 1=LY 2=RX 3=RY
        if code == ABS_X:
            self._axes[0] = self._norm_abs(fd, code, value)
        elif code == ABS_Y:
            self._axes[1] = self._norm_abs(fd, code, value)
        elif code == ABS_RX:
            self._axes[2] = self._norm_abs(fd, code, value)
        elif code == ABS_RY:
            self._axes[3] = self._norm_abs(fd, code, value)
        # Xbox-style analog triggers — NOT stick axes
        elif code == ABS_Z:
            self._set_button(6, self._norm_trigger(fd, code, value))
        elif code == ABS_RZ:
            self._set_button(7, self._norm_trigger(fd, code, value))
        elif code == ABS_HAT0X:
            self._set_button(14, 1.0 if value < 0 else 0.0)
            self._set_button(15, 1.0 if value > 0 else 0.0)
        elif code == ABS_HAT0Y:
            self._set_button(12, 1.0 if value < 0 else 0.0)
            self._set_button(13, 1.0 if value > 0 else 0.0)
        elif code == ABS_GAS:
            self._set_button(7, self._norm_trigger(fd, code, value))
        elif code == ABS_BRAKE:
            self._set_button(6, self._norm_trigger(fd, code, value))


def start_bridge(port: int = 9222) -> InputBridge:
    bridge = InputBridge(port=port)
    bridge.start()
    return bridge
