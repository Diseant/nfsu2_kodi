# -*- coding: utf-8 -*-
"""CDP client: inject settings.ini into official nfsu2.xyz UI and press Play."""

from __future__ import annotations

import base64
import json
import os
import re
import socket
import ssl
import struct
import time
from typing import Any, Dict, Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

import xbmc


def _http_json(url: str, timeout: float = 5.0) -> Any:
    req = Request(url, headers={"User-Agent": "plugin.program.nfsu2/1.8.4"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_stray_browser_url(url: str, title: str = "") -> bool:
    """True for Google NTP / sign-in / chrome UI the user must never see."""
    u = (url or "").lower()
    t = (title or "").lower()
    needles = (
        "google.com",
        "accounts.google",
        "chrome://newtab",
        "chrome://new-tab",
        "chrome-untrusted://new-tab",
        "chrome://whats-new",
        "chrome://welcome",
        "chrome://signin",
        "chrome://profile",
        "ntp.msn",
        "duckduckgo.com",
        "bing.com",
    )
    if any(n in u for n in needles):
        return True
    if "google" in t and ("sign" in t or "chrome" in t or "welcome" in t):
        return True
    return False


def close_stray_browser_targets(port: int) -> int:
    """Close Google/NTP/welcome pages via /json/close — keep nfsu2 + boot only."""
    closed = 0
    try:
        targets = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=2.0)
    except Exception:
        return 0
    for t in targets:
        if t.get("type") != "page":
            continue
        url = t.get("url") or ""
        title = t.get("title") or ""
        if not _is_stray_browser_url(url, title):
            continue
        tid = t.get("id")
        if not tid:
            continue
        try:
            # Chrome DevTools HTTP: GET /json/close/{id}
            req = Request(
                f"http://127.0.0.1:{port}/json/close/{tid}",
                headers={"User-Agent": "plugin.program.nfsu2/1.4"},
            )
            with urlopen(req, timeout=2.0) as resp:
                resp.read()
            closed += 1
        except Exception:
            pass
    return closed


class _WebSocket:
    def __init__(self, url: str, timeout: float = 10.0) -> None:
        assert url.startswith("ws://") or url.startswith("wss://")
        secure = url.startswith("wss://")
        rest = url.split("://", 1)[1]
        hostport, path = rest.split("/", 1)
        path = "/" + path
        if ":" in hostport:
            host, port_s = hostport.split(":", 1)
            port = int(port_s)
        else:
            host, port = hostport, (443 if secure else 80)

        raw = socket.create_connection((host, port), timeout=timeout)
        if secure:
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=host)
        self.sock = raw
        self.sock.settimeout(timeout)

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        headers = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {hostport}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        )
        self.sock.sendall(headers.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP websocket handshake closed")
            data += chunk
        if b"101" not in data.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"CDP websocket upgrade failed: {data[:200]!r}")

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        header = bytearray([0x81])
        mask_bit = 0x80
        ln = len(payload)
        if ln < 126:
            header.append(mask_bit | ln)
        elif ln < 65536:
            header.append(mask_bit | 126)
            header.extend(struct.pack("!H", ln))
        else:
            header.append(mask_bit | 127)
            header.extend(struct.pack("!Q", ln))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_text(self, timeout: Optional[float] = None) -> str:
        if timeout is not None:
            self.sock.settimeout(timeout)
        while True:
            hdr = self._recv_exact(2)
            opcode = hdr[0] & 0x0F
            masked = (hdr[1] & 0x80) != 0
            ln = hdr[1] & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(ln)
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise ConnectionError("CDP websocket closed")
            if opcode == 0x9:
                self._send_pong(payload)
                continue
            if opcode == 0x1:
                return payload.decode("utf-8", errors="replace")

    def _send_pong(self, payload: bytes) -> None:
        header = bytearray([0x8A, 0x80 | min(len(payload), 125)])
        if len(payload) < 126:
            pass
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("CDP socket closed")
            buf += chunk
        return buf

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class CDPSession:
    def __init__(self, port: int = 9222) -> None:
        self.port = port
        self.ws: Optional[_WebSocket] = None
        self._id = 0
        self._events: list = []
        self.session_id: Optional[str] = None  # flatten Target session

    def connect(self, timeout: float = 60.0) -> None:
        deadline = time.time() + timeout
        last_err: Optional[Exception] = None
        while time.time() < deadline:
            try:
                # Drop Google / NTP / sign-in tabs before picking a target
                try:
                    close_stray_browser_targets(self.port)
                except Exception:
                    pass
                targets = _http_json(f"http://127.0.0.1:{self.port}/json/list", timeout=2.0)
                game = None
                boot = None
                other = None
                for t in targets:
                    typ = t.get("type")
                    url = (t.get("url") or "").strip()
                    title = (t.get("title") or "").strip()
                    if typ != "page" or not t.get("webSocketDebuggerUrl"):
                        continue
                    if _is_stray_browser_url(url, title):
                        continue
                    low = url.lower()
                    if (
                        "nfsu2" in low
                        or "nfsmwo" in low
                        or "plakmp" in low
                    ):
                        game = t
                        break
                    if boot is None and (
                        "nfsu2-boot.html" in low
                        or low.startswith("file://")
                        or low.startswith("about:blank")
                        or low.startswith("data:text/html")
                    ):
                        boot = t
                    elif other is None and low.startswith("http"):
                        # last resort non-Google http (should be rare)
                        other = t
                page = game or boot or other
                if not page or not page.get("webSocketDebuggerUrl"):
                    raise ConnectionError("no CDP page target yet")
                self.ws = _WebSocket(page["webSocketDebuggerUrl"], timeout=15.0)
                self.session_id = None
                return
            except (URLError, OSError, ConnectionError, TimeoutError, ValueError) as exc:
                last_err = exc
                time.sleep(0.5)
        raise ConnectionError(f"CDP connect failed: {last_err}")

    def connect_browser(self, timeout: float = 30.0) -> None:
        """Attach to the browser-level websocket (for Target.setAutoAttach)."""
        deadline = time.time() + timeout
        last_err: Optional[Exception] = None
        while time.time() < deadline:
            try:
                ver = _http_json(f"http://127.0.0.1:{self.port}/json/version", timeout=2.0)
                ws_url = ver.get("webSocketDebuggerUrl")
                if not ws_url:
                    raise ConnectionError("no browser webSocketDebuggerUrl")
                self.ws = _WebSocket(ws_url, timeout=15.0)
                self.session_id = None
                self._events = []
                return
            except (URLError, OSError, ConnectionError, TimeoutError, ValueError, KeyError) as exc:
                last_err = exc
                time.sleep(0.4)
        raise ConnectionError(f"CDP browser connect failed: {last_err}")

    def call(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
        session_id: Optional[str] = None,
    ) -> Any:
        if not self.ws:
            raise ConnectionError("CDP not connected")
        self._id += 1
        msg_id = self._id
        payload: Dict[str, Any] = {"id": msg_id, "method": method, "params": params or {}}
        sid = session_id if session_id is not None else self.session_id
        if sid:
            payload["sessionId"] = sid
        self.ws.send_text(json.dumps(payload))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv_text(timeout=max(0.2, deadline - time.time()))
            data = json.loads(raw)
            # Stash events (no id) so callers can wait_for_event
            if "method" in data and data.get("id") is None:
                self._events.append(data)
                continue
            if data.get("id") == msg_id:
                if "error" in data:
                    err = data["error"]
                    if isinstance(err, dict):
                        raise RuntimeError(err.get("message") or str(err))
                    raise RuntimeError(str(err))
                return data.get("result")
        raise TimeoutError(f"CDP timeout on {method}")

    def wait_for_event(self, method: str, timeout: float = 30.0) -> Dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for i, ev in enumerate(self._events):
                if ev.get("method") == method:
                    return self._events.pop(i)
            if not self.ws:
                raise ConnectionError("CDP not connected")
            try:
                raw = self.ws.recv_text(timeout=max(0.15, min(0.5, deadline - time.time())))
            except Exception:
                continue
            data = json.loads(raw)
            if "method" in data and data.get("id") is None:
                if data.get("method") == method:
                    return data
                self._events.append(data)
                continue
            # Unrelated response — ignore (should be rare while waiting)
        raise TimeoutError(f"CDP event timeout: {method}")

    def evaluate(self, expression: str, await_promise: bool = True, timeout: float = 180.0) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
                "userGesture": True,
            },
            timeout=timeout,
        )
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            if isinstance(details, dict):
                exc = details.get("exception") or {}
                msg = (
                    details.get("text")
                    or (exc.get("description") if isinstance(exc, dict) else None)
                    or str(details)
                )
                raise RuntimeError(msg)
            raise RuntimeError(str(details))
        return (result.get("result") or {}).get("value")

    def close(self) -> None:
        if self.ws:
            self.ws.close()
            self.ws = None
        self.session_id = None
        self._events = []


_INJECT_JS = r"""
(async (iniText, autoPlay, cloudSeed, kodiVol) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const notes = [];
  const _tr = (key, fb) => {
    try {
      const pack = window.__nfsu2I18n || {};
      if (pack[key]) return pack[key];
    } catch (e) {}
    return fb;
  };

  const forceUnmuteAudio = async () => {
    // Gain follows Kodi volume (injected as 4th arg kodiVol); never force 100%
    const kv = (typeof kodiVol === 'object' && kodiVol) ? kodiVol : { pct: 100, muted: false };
    const pct = Math.max(0, Math.min(100, Number(kv.pct) || 100));
    const muted = !!kv.muted;
    const gain = muted ? 0 : (pct / 100);
    window.__nfsu2KodiVolume = { pct, muted, gain };
    const bits = ['vol:' + pct + (muted ? ':mute' : '')];
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        if (!window.__nfsu2AC) window.__nfsu2AC = new AC({ latencyHint: 'interactive' });
        if (window.__nfsu2AC.state === 'suspended') await window.__nfsu2AC.resume();
        bits.push('ac:' + window.__nfsu2AC.state);
      }
    } catch (e) { bits.push('ac-err'); }
    try {
      document.querySelectorAll('audio, video').forEach((el) => {
        try {
          el.volume = gain;
          el.muted = muted;
          el.play && el.play().catch(() => {});
        } catch (e) {}
      });
    } catch (e) {}
    try {
      const contexts = [];
      const Orig = window.AudioContext || window.webkitAudioContext;
      if (Orig && !window.__nfsu2ACHooked) {
        window.__nfsu2ACHooked = true;
        const wrap = function (...args) {
          // Force interactive (~low) latency. Default / "playback" is hundreds of ms
          // on top of the Pulse watermark.
          let base = {};
          if (args[0] && typeof args[0] === 'object') base = args[0];
          const ctx = new Orig(Object.assign({}, base, { latencyHint: 'interactive' }));
          contexts.push(ctx);
          window.__nfsu2GameACs = contexts;
          return ctx;
        };
        wrap.prototype = Orig.prototype;
        window.AudioContext = wrap;
        if (window.webkitAudioContext) window.webkitAudioContext = wrap;
      }
      (window.__nfsu2GameACs || []).forEach((c) => {
        try { if (c.state === 'suspended') c.resume(); } catch (e) {}
      });
    } catch (e) {}
    return bits.join(',');
  };

  const mountStyle = (el) => {
    try {
      const head = document.head || document.getElementsByTagName('head')[0];
      if (head) head.appendChild(el);
      else document.documentElement.appendChild(el);
    } catch (e) {
      try { document.documentElement.appendChild(el); } catch (e2) {}
    }
  };
  const ensureGameOnlyCss = () => {
    let st = document.getElementById('nfsu2-gameonly-css');
    if (!st) {
      st = document.createElement('style');
      st.id = 'nfsu2-gameonly-css';
      mountStyle(st);
    }
    // Always refresh — early inject may have left a thinner stylesheet
    st.textContent = `
      html.nfsu2-gameonly, html.nfsu2-gameonly body {
        background: #000 !important; margin: 0 !important; overflow: hidden !important;
        cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important; overscroll-behavior: none !important;
        scrollbar-width: none !important; -ms-overflow-style: none !important;
        overflow: hidden !important;
      }
      html.nfsu2-gameonly *, html.nfsu2-gameonly *::before, html.nfsu2-gameonly *::after {
        cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important; scrollbar-width: none !important;
      }
      html.nfsu2-gameonly::-webkit-scrollbar, html.nfsu2-gameonly body::-webkit-scrollbar,
      html.nfsu2-gameonly *::-webkit-scrollbar {
        display: none !important; width: 0 !important; height: 0 !important;
      }
      html.nfsu2-gameonly, html.nfsu2-gameonly *,
      html.nfsu2-gameonly *::before, html.nfsu2-gameonly *::after { cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important; }
      html.nfsu2-gameonly canvas,
      html.nfsu2-gameonly #game,
      html.nfsu2-gameonly .game,
      html.nfsu2-gameonly [data-game],
      html.nfsu2-gameonly #nfsu2-exit-hint,
      html.nfsu2-gameonly #nfsu2-blackout {
        visibility: visible !important;
        opacity: 1 !important;
      }
      /* Lobby / marketing chrome only — NEVER #settings / pause / location / dialogs */
      html.nfsu2-gameonly #app > #page-nav,
      html.nfsu2-gameonly #app > .side > #page-nav,
      html.nfsu2-gameonly #app nav#page-nav.panel.page-nav,
      html.nfsu2-gameonly #app > .side,
      html.nfsu2-ingame #app > #page-nav,
      html.nfsu2-ingame #app > .side,
      html.nfsu2-gameonly #cards,
      html.nfsu2-gameonly #players,
      html.nfsu2-gameonly #news,
      html.nfsu2-gameonly #home,
      html.nfsu2-gameonly #lang-pick,
      html.nfsu2-gameonly #changelog-btn, html.nfsu2-gameonly #donate-btn, html.nfsu2-gameonly #discord,
      html.nfsu2-gameonly #reload-row, html.nfsu2-gameonly #newer-card, html.nfsu2-gameonly #lastgame-card,
      html.nfsu2-gameonly #override-card, html.nfsu2-gameonly .site-footer,
      html.nfsu2-gameonly #playlist, html.nfsu2-shell-hide {
        display: none !important; visibility: hidden !important; opacity: 0 !important;
        pointer-events: none !important;
      }
      html.nfsu2-gameonly:not(.nfsu2-ingame) #vault,
      html.nfsu2-gameonly:not(.nfsu2-ingame) #confirm {
        display: block !important; visibility: hidden !important; opacity: 0 !important;
        pointer-events: auto !important;
      }
      /* #app above canvas so pause/location menus are never buried under WebGL */
      html.nfsu2-ingame #app {
        display: block !important; visibility: visible !important; opacity: 1 !important;
        background: #0d0d0d !important; position: fixed !important; inset: 0 !important;
        width: 100vw !important; height: 100vh !important; z-index: 2 !important;
      }
      html.nfsu2-gameonly canvas, html.nfsu2-gameonly #game, html.nfsu2-gameonly .game, html.nfsu2-gameonly [data-game] {
        position: fixed !important; inset: 0 !important;
        width: 100vw !important; height: 100vh !important;
        max-width: none !important; max-height: none !important;
        z-index: 0 !important; display: block !important; visibility: visible !important;
        opacity: 1 !important; background: #000 !important;
      }
      html.nfsu2-ingame.nfsu2-menu-open canvas,
      html.nfsu2-ingame.nfsu2-menu-open #game,
      html.nfsu2-ingame.nfsu2-menu-open .game,
      html.nfsu2-ingame.nfsu2-menu-open [data-game] {
        pointer-events: none !important;
      }
      /* In-game site menus (pause / quit / location / settings overlays) ABOVE canvas */
      html.nfsu2-ingame #settings,
      html.nfsu2-ingame #sec-settings,
      html.nfsu2-ingame #sec-home,
      html.nfsu2-ingame #sec-online,
      html.nfsu2-ingame #sec-graphics,
      html.nfsu2-ingame #sec-game,
      html.nfsu2-ingame #sec-mods,
      html.nfsu2-ingame #sec-controls,
      html.nfsu2-ingame #pause,
      html.nfsu2-ingame #menu,
      html.nfsu2-ingame #map,
      html.nfsu2-ingame #location,
      html.nfsu2-ingame #confirm,
      html.nfsu2-ingame dialog,
      html.nfsu2-ingame [role="dialog"] {
        display: revert !important; visibility: visible !important; opacity: 1 !important;
        pointer-events: auto !important; z-index: 100 !important;
        cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important;
      }
      html.nfsu2-ingame #settings *,
      html.nfsu2-ingame dialog *,
      html.nfsu2-ingame [role="dialog"] *,
      html.nfsu2-ingame #confirm *,
      html.nfsu2-ingame #pause *,
      html.nfsu2-ingame #map *,
      html.nfsu2-ingame #location *,
      html.nfsu2-ingame #menu * {
        visibility: visible !important; opacity: 1 !important;
        pointer-events: auto !important; cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important;
      }
      html.nfsu2-gameonly:not(.nfsu2-ingame) #play-roam,
      html.nfsu2-gameonly:not(.nfsu2-ingame) button.play {
        display: block !important; visibility: hidden !important; pointer-events: auto !important;
        position: fixed !important; left: 50% !important; top: 50% !important;
        transform: translate(-50%,-50%) !important; z-index: 2147483001 !important;
        opacity: 0 !important; width: 240px !important; height: 80px !important;
      }
      html:not(.nfsu2-ingame) #nfsu2-blackout {
        position: fixed !important; inset: 0 !important; background: #000 !important;
        z-index: 2147483645 !important; pointer-events: none !important;
        opacity: 1 !important; display: block !important; visibility: visible !important;
        overflow: hidden !important; cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important;
      }
      html:not(.nfsu2-ingame) #nfsu2-splash {
        position: fixed !important; inset: 0 !important; z-index: 2147483646 !important;
        visibility: visible !important; opacity: 1 !important; pointer-events: all !important;
        background: #000 !important; overflow: hidden !important; cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0 !important;
      }
      #nfsu2-splash.nfsu2-fade { opacity: 0 !important; visibility: hidden !important; }
      /* Never cover freeroam / site menus with leftover splash or blackout */
      html.nfsu2-ingame #nfsu2-blackout,
      html.nfsu2-ingame #nfsu2-splash {
        display: none !important; visibility: hidden !important; opacity: 0 !important;
        pointer-events: none !important; z-index: -1 !important;
      }
      #nfsu2-vol-osd { visibility: visible !important; }
      #nfsu2-exit-modal { z-index: 2147483647 !important; }
    `;
    try { mountStyle(st); } catch (e) {}
  };
  // Lobby marketing only — never touch in-game pause/location/settings overlays
  window.__nfsu2NukeSiteChrome = function () {
    try {
      document.documentElement.classList.add('nfsu2-gameonly');
      if (window.__nfsu2RealGame) document.documentElement.classList.add('nfsu2-ingame');
      ensureGameOnlyCss();
      var sels = '#page-nav,#app > .side,nav.page-nav,#cards,#players,#news,#home,#lang-pick,#changelog-btn,#donate-btn,#discord,#playlist,#reload-row,#newer-card,#lastgame-card,#override-card,.site-footer';
      document.querySelectorAll(sels).forEach(function (el) {
        try {
          if (el.closest && (el.closest('#settings') || el.closest('dialog') || el.closest('[role="dialog"]') || el.closest('#confirm') || el.closest('#pause') || el.closest('#map'))) return;
          el.style.setProperty('display', 'none', 'important');
          el.style.setProperty('visibility', 'hidden', 'important');
          el.style.setProperty('opacity', '0', 'important');
          el.style.setProperty('pointer-events', 'none', 'important');
        } catch (e0) {}
      });
    } catch (e) {}
  };

  const hideSiteChrome = (ingame) => {
    ensureGameOnlyCss();
    document.documentElement.classList.add('nfsu2-gameonly');
    try {
      if (!ingame && !window.__nfsu2SplashFading && window.__nfsu2Hud) {
        window.__nfsu2Hud(_tr('loading', 'Loading'), 'load');
      }
    } catch (e) {}
    if (!window.__nfsu2LandingExitHook) {
      window.__nfsu2LandingExitHook = true;
      window.addEventListener('keydown', (ev) => {
        const k = ev.key || '';
        if (k === 'Home') {
          // nfsu2.xyz binds Home (and both sticks) to #menu. Leave the event alone
          // so that menu stays until the player closes it. Stop / hold-Back still exit.
          return;
        }
        // During freeroam: Escape belongs to site pause/location menus — do not steal it.
        // Stop / hold-Back still leave to Kodi.
        if (k === 'Escape' || k === 'BrowserBack') {
          if (window.__nfsu2RealGame) return;
          ev.preventDefault();
          ev.stopPropagation();
          try {
            if (window.__nfsu2ShowExitModal) window.__nfsu2ShowExitModal();
            else {
              window.__nfsu2ExitRequested = true;
              document.title = 'nfsu2-exit';
            }
          } catch (e) {}
        }
      }, true);
    }
    if (ingame) {
      let live = false;
      try { live = !!(window.__nfsu2FreeroamLive && window.__nfsu2FreeroamLive()); } catch (e) {}
      if (!live && !window.__nfsu2ForceFade && !window.__nfsu2RealGame) {
        try { if (window.__nfsu2Hud) window.__nfsu2Hud(_tr('loading', 'Loading'), 'load'); } catch (e) {}
        return;
      }
      document.documentElement.classList.add('nfsu2-ingame');
      window.__nfsu2RealGame = true;
      // Soft lobby hide only — leave game menus / settings UI intact
      try { if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome(); } catch (e) {}
      try { if (window.__nfsu2FadeSplash) window.__nfsu2FadeSplash(); } catch (e) {}
    }
  };

  // Landing preview canvases are ~640x640 with clientWidth 0 under blackout.
  // Real freeroam fills the viewport.
  const isGameCanvas = (c) => {
    if (!c) return false;
    const w = c.width | 0, h = c.height | 0;
    const cw = c.clientWidth | 0, ch = c.clientHeight | 0;
    if (cw >= 800 && ch >= 450) return true;
    if (w >= 1280 && h >= 720 && cw >= 200) return true;
    if (cw >= Math.floor((window.innerWidth || 0) * 0.6) && ch >= Math.floor((window.innerHeight || 0) * 0.5)) return true;
    return false;
  };
  const findGameCanvas = () => {
    const all = Array.from(document.querySelectorAll('canvas'));
    return all.find(isGameCanvas) || null;
  };

  const enterGameOnlyMode = (ingame) => {
    try {
      hideSiteChrome(!!ingame);
      window.__nfsu2GameOnly = true;
      window.__nfsu2RequestExit = () => {
        window.__nfsu2ExitRequested = true;
        try { document.title = 'nfsu2-exit'; } catch (e) {}
      };
      const hookQuit = () => {
        document.querySelectorAll('button, a, [role="button"]').forEach((el) => {
          const t = (el.textContent || '').trim().toLowerCase();
          if (/^(quit|wyjd[zź]|exit|leave|zamknij|end session)$/i.test(t) || /quit to (menu|site)/i.test(t)) {
            if (el.__nfsu2Hooked) return;
            el.__nfsu2Hooked = true;
            el.addEventListener('click', () => window.__nfsu2RequestExit(), true);
          }
        });
      };
      hookQuit();
      if (!window.__nfsu2GameOnlyTimer) {
        window.__nfsu2GameOnlyTimer = setInterval(() => {
          const c = findGameCanvas();
          if (c) {
            window.__nfsu2SawCanvas = true;
            let live = false;
            try { live = !!(window.__nfsu2FreeroamLive && window.__nfsu2FreeroamLive()); } catch (e) {}
            if (live || window.__nfsu2ForceFade || window.__nfsu2RealGame) {
              window.__nfsu2RealGame = true;
              hideSiteChrome(true);
              // One soft lobby hide — do not keep nuking (kills game menus)
            } else if (window.__nfsu2LoggedIn) {
              hideSiteChrome(false);
              try { if (window.__nfsu2Hud) window.__nfsu2Hud(_tr('loading', 'Loading'), 'load'); } catch (e) {}
            } else {
              hideSiteChrome(false);
            }
          } else if (!window.__nfsu2SplashFading && !window.__nfsu2RealGame) {
            hideSiteChrome(false);
            try { if (window.__nfsu2Hud) window.__nfsu2Hud(_tr('loading', 'Loading'), 'load'); } catch (e) {}
          }
          // After freeroam, dismissBlockers used to close #menu (its text matches
          // "graphics" / "cloud" / "close") about a second after Home opened it.
          const homeMenuOpen = !!(
            window.__nfsu2MenuOpenLatched
            || document.querySelector('#menu[open], dialog.menu[open]')
          );
          if (!window.__nfsu2RealGame && !homeMenuOpen) dismissBlockers();
          hookQuit();
          forceUnmuteAudio();
          if (!homeMenuOpen && window.__nfsu2SawCanvas && !findGameCanvas()) window.__nfsu2RequestExit();
          if (!homeMenuOpen && window.__nfsu2SawCanvas && location.hash && !/#play|#game|roam/i.test(location.hash)) {
            window.__nfsu2RequestExit();
          }
        }, 2200);
      }
      forceUnmuteAudio();
    } catch (e) { return 'gameonly-err:' + e; }
    return ingame ? 'gameonly-ingame' : 'gameonly';
  };

  const clickPlay = async () => {
    const candidates = [
      '#play-roam',
      'button#play-roam',
      '#play button#play-roam',
      'button[data-play="roam"]',
      '#play #play-roam',
    ];
    for (const sel of candidates) {
      const el = document.querySelector(sel);
      if (el && !el.disabled) {
        el.focus();
        el.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
        el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
        el.click();
        el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
        return 'clicked:' + sel;
      }
    }
    const buttons = Array.from(document.querySelectorAll('button, a[role="button"], input[type="button"]'));
    for (const el of buttons) {
      const t = (el.textContent || el.value || '').replace(/\s+/g, ' ').trim();
      if (/^(play|graj|free roam|start game)$/i.test(t) && !el.disabled) {
        el.focus();
        el.click();
        return 'clicked-text:' + t.slice(0, 40);
      }
    }
    return null;
  };

  const showHud = (msg, kind) => {
    try { if (window.__nfsu2Hud) window.__nfsu2Hud(msg, kind || 'load'); } catch (e) {}
  };

  const captureSiteError = () => {
    const status = ((document.querySelector('#status') || {}).textContent || '').trim();
    const sub = ((document.querySelector('#status-sub') || {}).textContent || '').trim();
    const problems = ((document.querySelector('#problems') || {}).innerText || '').trim();
    const bits = [];
    if (status) bits.push(status);
    if (sub) bits.push(sub);
    if (problems) bits.push(problems.slice(0, 240));
    return bits.join(' — ');
  };

  const acceptCloudLoadConfirm = () => {
    // Site uses custom <dialog id="confirm"> — NOT window.confirm.
    // Closing without returnValue "ok" aborts Load cloud saves → empty nick/profile.
    try {
      const dlg = document.querySelector('#confirm');
      if (!dlg || !dlg.open) return false;
      const title = ((document.querySelector('#confirm-title') || {}).textContent || '').toLowerCase();
      const body = ((document.querySelector('#confirm-body') || {}).textContent || '').toLowerCase();
      const okLabel = ((document.querySelector('#confirm-ok') || {}).textContent || '').toLowerCase();
      const loadCloud = /load cloud|cloud saves|załaduj|wczytaj|sync/.test(title + ' ' + body)
        || /^(load|załaduj|wczytaj)$/i.test(okLabel.trim());
      if (loadCloud || window.__nfsu2HoldVault) {
        try { dlg.close('ok'); } catch (e) {
          try {
            dlg.returnValue = 'ok';
            const ok = document.querySelector('#confirm-ok');
            if (ok) ok.click();
          } catch (e2) {}
        }
        return true;
      }
    } catch (e) {}
    return false;
  };

  const dismissBlockers = () => {
    try {
      // In-game Home menu (#menu) and any open site dialog must stay until the
      // player dismisses them. The old matcher treated "graphics"/"cloud"/"close"
      // inside that menu as a lobby blocker and closed it ~1s later.
      if (window.__nfsu2RealGame || window.__nfsu2MenuOpenLatched) return;
      if (document.querySelector('#menu[open], dialog.menu[open]')) return;
      const holdVault = !!window.__nfsu2HoldVault && !window.__nfsu2VaultUnlocked;
      // Prefer accepting Load cloud saves over dismissing it
      if (holdVault || document.querySelector('#confirm[open]')) {
        acceptCloudLoadConfirm();
      }
      document.querySelectorAll('dialog[open], dialog').forEach((d) => {
        const t = ((d.innerText || '') + ' ' + (d.id || '')).toLowerCase();
        if (!d.open && d.id !== 'confirm' && d.id !== 'menu') return;
        // Never kill the controller Home menu, settings, or the Load-cloud confirm
        if (d.id === 'confirm' || d.id === 'menu' || d.id === 'settings') return;
        if (d.closest && d.closest('#menu, #settings, .menu')) return;
        if (holdVault && /passphrase|cloud|vault|seed|keep your/.test(t)) return;
        if (holdVault && (d.id === 'vault' || d.id === 'keep' || (d.querySelector && d.querySelector('#vault-input')))) return;
        if (/passphrase|cloud|vault|seed|keep your|not ready|problem|sign.?in|google|waiting/.test(t)) {
          try { d.close(); } catch (e) {}
          try { d.removeAttribute('open'); } catch (e) {}
        }
      });
      // NEVER click reload/retry — that navigates and kills the CDP session mid-inject.
      Array.from(document.querySelectorAll('button, a, [role="button"], [onclick]')).forEach((el) => {
        const t = (el.textContent || '').replace(/\s+/g, ' ').trim().toLowerCase();
        if (el.closest && el.closest('#menu, #settings, .menu, #nfsu2-exit-modal, #nfsu2-vol-osd')) return;
        if (/reload|try again|retry|od[sś]wie[zż]|pon[oó]w/.test(t)) return;
        // Don't skip cloud / dismiss vault while unlocking
        if (holdVault && /cloud|vault|passphrase|seed|offline|skip/.test(t)) return;
        if (/^(skip|continue|later|not now|play offline|stop waiting|dismiss|close|ok)$/i.test(t)
            || /play offline|stop waiting|without cloud|skip cloud|continue anyway|dismiss|not now/.test(t)) {
          try { el.click(); } catch (e) {}
        }
      });
    } catch (e) {}
  };

  const recoverFromFailedStart = async () => {
    showHud(_tr('retryGame', 'Retrying game start…'), 'load');
    dismissBlockers();
    // Open in-game menu offline path if lobby wait failed
    try {
      const menu = document.querySelector('#menu');
      if (menu && !menu.open) {
        try { menu.showModal(); } catch (e) { try { menu.setAttribute('open', ''); } catch (e2) {} }
        await sleep(200);
      }
    } catch (e) {}
    dismissBlockers();
    forcePlayEnabled();
    await clickPlay();
    await sleep(400);
  };

  const siteGraphicsBlocked = () => {
    try {
      const blob = (
        ((document.querySelector('#status') || {}).textContent || '') + ' ' +
        ((document.querySelector('#status-sub') || {}).textContent || '') + ' ' +
        ((document.querySelector('#problems') || {}).innerText || '')
      );
      return /not ready|graphics\s*\(webgpu\)|gpu-adapter|vulkan driver is missing|couldn't use this computer's graphics|enable-unsafe-webgpu/i.test(blob);
    } catch (e) { return false; }
  };

  const forcePlayEnabled = () => {
    // Only unlock Play when WebGPU adapter exists — otherwise game stays Not ready.
    // Clearing #problems without an adapter just flashes the lobby Graphics error.
    try {
      const problems = document.querySelector('#problems');
      if (problems) {
        problems.style.setProperty('display', 'none', 'important');
        problems.style.setProperty('visibility', 'hidden', 'important');
        problems.style.setProperty('opacity', '0', 'important');
      }
    } catch (e) {}
    dismissBlockers();
    if (!window.__nfsu2GpuAdapterOk) return false;
    try {
      const st = document.querySelector('#status');
      if (st && /not ready/i.test(st.textContent || '')) st.textContent = 'Ready';
      const sub = document.querySelector('#status-sub');
      if (sub) sub.textContent = '';
      const problems = document.querySelector('#problems');
      if (problems) {
        problems.innerHTML = '';
        try { problems.remove(); } catch (e2) {}
      }
    } catch (e) {}
    const play = document.querySelector('#play-roam');
    if (play) {
      play.disabled = false;
      play.removeAttribute('disabled');
      play.classList.remove('disabled');
    }
    const main = document.querySelector('#play');
    if (main) {
      main.disabled = false;
      main.removeAttribute('disabled');
    }
    return !!(play && !play.disabled);
  };

  const waitGpuReady = async () => {
    const tryAdapter = async (opts) => {
      try { return await navigator.gpu.requestAdapter(opts || {}); } catch (e) { return null; }
    };
    const softName = (a) => {
      try {
        const info = a && (a.info || null);
        const blob = ((info && (info.device || info.description || info.vendor || '')) + '').toLowerCase();
        return /swiftshader|llvmpipe|lavapipe|softpipe|microsoft basic/.test(blob);
      } catch (e) { return false; }
    };
    for (let i = 0; i < 40; i++) {
      try {
        if (navigator.gpu) {
          // Core first, then Compatibility (Dawn OpenGLES on Intel HD / ANGLE).
          const attempts = [
            { powerPreference: 'high-performance' },
            { powerPreference: 'low-power' },
            {},
            { featureLevel: 'compatibility', powerPreference: 'high-performance' },
            { featureLevel: 'compatibility' },
            { compatibilityMode: true, powerPreference: 'high-performance' },
            { compatibilityMode: true },
          ];
          let picked = null;
          for (const opts of attempts) {
            const a = await tryAdapter(opts);
            if (!a) continue;
            if (!softName(a)) { picked = a; break; }
            if (!picked) picked = a;
          }
          if (picked && !softName(picked)) {
            window.__nfsu2GpuAdapterOk = true;
            return 'gpu-ok';
          }
          // Soft-only adapter: keep trying — never unlock Play on SwiftShader for desktop HW.
          if (picked) window.__nfsu2GpuSoftOnly = true;
        }
      } catch (e) {}
      await sleep(300);
    }
    window.__nfsu2GpuAdapterOk = false;
    return 'gpu-fail';
  };

  const waitPlayReady = async () => {
    // Wait for real WebGPU adapter — never force Play while Graphics/Not ready
    const g = await waitGpuReady();
    notes.push(g);
    if (g !== 'gpu-ok') {
      hideSiteChrome(false);
      showHud(_tr('webgpuGraphics', 'WebGPU / Graphics unavailable'), 'load');
      return 'gpu-adapter-fail';
    }
    for (let i = 0; i < 50; i++) {
      hideSiteChrome(false);
      dismissBlockers();
      const status = (document.querySelector('#status') || {}).textContent || '';
      const sub = (document.querySelector('#status-sub') || {}).textContent || '';
      if (siteGraphicsBlocked() && !window.__nfsu2GpuAdapterOk) {
        return 'gpu-adapter-fail';
      }
      if (/^ready$/i.test(status.trim()) || /ready to play|gotowe|graj/i.test(status + ' ' + sub)) {
        if (forcePlayEnabled()) return 'ready';
      }
      // Adapter OK but site still Not ready — clear Graphics banner and unlock
      if (window.__nfsu2GpuAdapterOk && forcePlayEnabled()) {
        if (!siteGraphicsBlocked() || i >= 8) return i >= 8 ? 'ready-cleared' : 'ready';
      }
      await sleep(400);
    }
    return window.__nfsu2GpuAdapterOk && forcePlayEnabled() ? 'ready-late' : 'timeout';
  };

  const waitForCanvas = async (ms) => {
    const deadline = Date.now() + ms;
    while (Date.now() < deadline) {
      dismissBlockers();
      const c = findGameCanvas();
      if (c) {
        hideSiteChrome(true);
        return true;
      }
      hideSiteChrome(false);
      await sleep(250);
    }
    return !!findGameCanvas();
  };

  const normalizeIni = (raw) => {
    let text = String(raw || '');
    if (!/^\s*sound\s*=/mi.test(text)) text += '\nsound = on\n';
    else text = text.replace(/^\s*sound\s*=\s*\S+/mi, 'sound = on');
    if (!/^\s*fps\s*=/mi.test(text)) text += '\nfps = 30\n';
    if (!/^\s*gamepad\s*=/mi.test(text)) text += '\ngamepad = on\n';
    // language must be lowercase for nfsu2 enum
    text = text.replace(/^\s*language\s*=\s*(\S+)/mi, (_, v) => 'language = ' + String(v).toLowerCase());
    if (!text.endsWith('\n')) text += '\n';
    return text;
  };

  const iniKeysOf = (text) => {
    const out = {};
    String(text || '').split(/\n/).forEach((line) => {
      const m = /^\s*([a-z0-9_]+)\s*=\s*(.+?)\s*$/i.exec(line);
      if (m) out[m[1].toLowerCase()] = m[2];
    });
    return out;
  };

  const writeOpfsIni = async (text) => {
    try {
      const root = await navigator.storage.getDirectory();
      const save = await root.getDirectoryHandle('save', { create: true });
      const fh = await save.getFileHandle('settings.ini', { create: true });
      const w = await fh.createWritable();
      await w.write(text);
      await w.close();
      window.__nfsu2OpfsIniWritten = true;
      return 'opfs-ok';
    } catch (e) {
      return 'opfs-err:' + (e && e.message ? e.message : e);
    }
  };

  const readOpfsIni = async () => {
    try {
      const root = await navigator.storage.getDirectory();
      const save = await root.getDirectoryHandle('save', { create: false });
      const fh = await save.getFileHandle('settings.ini', { create: false });
      const f = await fh.getFile();
      return await f.text();
    } catch (e) {
      return null;
    }
  };

  const writeIni = async () => {
    const text = normalizeIni(iniText);
    const opfs = await writeOpfsIni(text);
    let area = document.querySelector('#settings-text');
    let saveBtn = document.querySelector('#settings-text-save');
    if (!area) {
      // Open settings raw panel without navigating to visible #game lobby
      const raw = document.querySelector('#settings-raw');
      if (raw && !raw.open) {
        try { raw.open = true; } catch (e) {}
        try { raw.dispatchEvent(new Event('toggle')); } catch (e) {}
      }
      await sleep(200);
      area = document.querySelector('#settings-text');
      saveBtn = document.querySelector('#settings-text-save');
    }
    let ui = 'ui-skip';
    if (area && saveBtn) {
      const proto = window.HTMLTextAreaElement && window.HTMLTextAreaElement.prototype;
      const desc = proto && Object.getOwnPropertyDescriptor(proto, 'value');
      if (desc && desc.set) desc.set.call(area, text);
      else area.value = text;
      area.dispatchEvent(new Event('input', { bubbles: true }));
      area.dispatchEvent(new Event('change', { bubbles: true }));
      saveBtn.click();
      await sleep(700);
      const msg = ((document.querySelector('#settings-text-msg') || {}).textContent || '').trim();
      ui = /saved|zapis/i.test(msg) ? 'ui-saved' : ('ui-clicked:' + (msg || 'nomsg').slice(0, 40));
    }
    // Apply language select if present (requires owner / writable)
    try {
      const want = (iniKeysOf(text).language || '').toLowerCase();
      const lang = document.querySelector('#lang-pick');
      if (lang && want) {
        const opts = Array.from(lang.options || []);
        const hit = opts.find((o) => String(o.value || '').toLowerCase() === want);
        if (hit) {
          lang.value = hit.value;
          lang.dispatchEvent(new Event('change', { bubbles: true }));
          ui += '|lang:' + hit.value;
        }
      }
    } catch (e) {}
    return opfs + '|' + ui;
  };

  const readBackPrefs = async () => {
    const want = iniKeysOf(normalizeIni(iniText));
    const keys = ['language', 'movies', 'sound', 'fps', 'roam', 'online', 'gamepad', 'autosave'];
    const opfsText = await readOpfsIni();
    const got = iniKeysOf(opfsText || '');
    const area = document.querySelector('#settings-text');
    const areaGot = iniKeysOf(area ? area.value : '');
    const lang = document.querySelector('#lang-pick');
    const parts = [];
    keys.forEach((k) => {
      if (!(k in want)) return;
      parts.push(
        k + '=' + (want[k] || '')
          + '/opfs:' + (got[k] || '-')
          + '/ui:' + (areaGot[k] || '-')
      );
    });
    if (lang) parts.push('langPick=' + (lang.value || '') + (lang.disabled ? ':disabled' : ':ok'));
    parts.push('opfsBytes=' + (opfsText ? opfsText.length : 0));
    return parts.join(',');
  };

  const readNickNow = async () => {
    let n = '';
    try {
      const nameEl = document.querySelector('#name-input');
      n = ((nameEl && nameEl.value) || window.__nfsu2Nick || '').trim();
    } catch (e) {}
    if (!n) {
      try {
        const opfs = await readOpfsIni();
        n = (iniKeysOf(opfs || {}).roam_name || '').trim();
      } catch (e) {}
    }
    if (!n) {
      try { n = (iniKeysOf(normalizeIni(iniText) || {}).roam_name || '').trim(); } catch (e) {}
    }
    return n;
  };

  const MOD_INI_KEYS = [
    'ui_textures', 'hq_vinyls', 'songs', 'subtitles', 'stance', 'crash_damage',
    'gearbox_whine', 'gps_distance', 'show_hidden_races', 'visual_rep_remover',
    'catchup', 'new_cars', 'palmont', 'open_parkade', 'open_tunnel',
    'others_mod_parts', 'engine_pack', 'pixelated_textures', 'world_hfr',
    'hfr_fixes', 'nos_trail_length', 'demo_fog', 'astc_alpha',
  ];
  const countModKeys = (keysObj) => MOD_INI_KEYS.filter((k) => keysObj && keysObj[k] != null && String(keysObj[k]).length).length;
  const listOpfsProfiles = async () => {
    // Site stores careers under save/NFS Underground 2/<name>/ — not "profile*"
    try {
      const root = await navigator.storage.getDirectory();
      const save = await root.getDirectoryHandle('save', { create: false });
      const names = [];
      let career = null;
      try { career = await save.getDirectoryHandle('NFS Underground 2', { create: false }); } catch (e) {}
      if (career) {
        for await (const [name, handle] of career.entries()) {
          if (handle.kind !== 'directory') continue;
          // Only count dirs that look like real careers (have files), not empty shells
          let n = 0;
          try { for await (const _ of handle.entries()) { n += 1; if (n > 0) break; } } catch (e) {}
          if (n > 0) names.push(name);
        }
      }
      return names;
    } catch (e) { return []; }
  };
  const dumpOpfsDeep = async (dir, prefix, out, budget) => {
    if (!dir || budget.n <= 0) return;
    try {
      for await (const [name, handle] of dir.entries()) {
        if (budget.n <= 0) break;
        const path = prefix + name;
        if (handle.kind === 'file') {
          let sz = 0;
          try { sz = (await handle.getFile()).size; } catch (e) {}
          out.push(path + '=' + sz);
          budget.n -= 1;
        } else {
          out.push(path + '/');
          budget.n -= 1;
          await dumpOpfsDeep(handle, path + '/', out, budget);
        }
      }
    } catch (e) {}
  };
  const dumpOpfsSummary = async () => {
    try {
      const root = await navigator.storage.getDirectory();
      const save = await root.getDirectoryHandle('save', { create: false });
      const top = [];
      let files = 0;
      for await (const [name, handle] of save.entries()) {
        top.push(name + ':' + handle.kind);
        if (handle.kind === 'file') files += 1;
        if (handle.kind === 'directory') {
          let n = 0;
          try { for await (const _ of handle.entries()) n += 1; } catch (e) {}
          files += n;
        }
      }
      const deep = [];
      await dumpOpfsDeep(save, 'save/', deep, { n: 40 });
      const profs = await listOpfsProfiles();
      const ini = await readOpfsIni();
      return 'opfsTop:' + top.slice(0, 12).join(',') + '|files~' + files
        + '|profiles:' + profs.length + (profs.length ? '(' + profs.slice(0, 5).join(',') + ')' : '')
        + '|iniBytes:' + (ini ? ini.length : 0)
        + '|tree:' + deep.slice(0, 25).join(';');
    } catch (e) { return 'opfs-err:' + e; }
  };
  // Empty local save so Load cloud writes a full career (thin local was blocking / merging over cloud)
  const wipeLocalSaveForCloudLoad = async () => {
    try {
      const root = await navigator.storage.getDirectory();
      let save;
      try { save = await root.getDirectoryHandle('save', { create: false }); }
      catch (e) { return 'wipe:no-save'; }
      const names = [];
      for await (const [name] of save.entries()) names.push(name);
      for (const name of names) {
        try { await save.removeEntry(name, { recursive: true }); } catch (e) {}
      }
      // Also clear leftover OPFS roots the site may use
      try {
        const extra = [];
        for await (const [name, handle] of root.entries()) {
          if (name === 'save') continue;
          if (handle.kind === 'directory' || handle.kind === 'file') extra.push(name);
        }
        for (const name of extra) {
          try { await root.removeEntry(name, { recursive: true }); } catch (e) {}
        }
        return 'wipe:' + names.length + '+extra:' + extra.length;
      } catch (e2) {
        return 'wipe:' + names.length;
      }
    } catch (e) { return 'wipe-err:' + e; }
  };
  const vaultMsgText = () => ((document.querySelector('#vault-msg') || {}).textContent || '').trim();
  const vaultWhenText = () => ((document.querySelector('#vault-when') || {}).textContent || '').trim();
  // Linked = #vault-on visible (NOT #vault-stop — that button stays in the DOM always)
  const vaultIsLinked = () => {
    const on = document.querySelector('#vault-on');
    if (on) return !on.hidden;
    const load = document.querySelector('#vault-load');
    if (load) return !!load.hidden;
    return false;
  };
  const vaultLooksSynced = () => {
    if (!vaultIsLinked()) return false;
    const msg = vaultMsgText();
    const when = vaultWhenText();
    // "Synchronizacja wyłączona" / Stopped must NOT count as login
    if (/stopped syncing|synchronizacja wyłącz|wyłączona|disabled|przestano synchron/i.test(msg)) return false;
    if (/synced|zsynchronizowano|synchronizowano/i.test(when)) return true;
    if (/loaded\.?\s*this browser syncs|syncs from now on|wczytano.*synchron|od teraz ta przeglądarka/i.test(msg)) return true;
    return false;
  };

  const fill = (el, val) => {
    if (!el) return;
    const proto = window.HTMLInputElement && window.HTMLInputElement.prototype;
    const desc = proto && Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, val); else el.value = val;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };

  const acceptAnyCloudConfirm = () => {
    acceptCloudLoadConfirm();
    try {
      const dlg = document.querySelector('#confirm[open], dialog[open]');
      if (!dlg) return;
      const title = ((document.querySelector('#confirm-title') || {}).textContent || '');
      const body = ((document.querySelector('#confirm-body') || dlg).textContent || '');
      const ok = ((document.querySelector('#confirm-ok') || {}).textContent || '');
      const t = (title + ' ' + body + ' ' + ok).toLowerCase();
      // Prefer cloud / Load / Use the cloud's over Keep mine
      if (/load|cloud|załaduj|wczytaj|sync|use the cloud|cloud's|bring back|stop sync/i.test(t)) {
        try { dlg.close('ok'); } catch (e) {
          try { document.querySelector('#confirm-ok')?.click(); } catch (e2) {}
        }
      }
    } catch (e) {}
  };

  const clickConfirmOk = () => {
    try {
      const ok = document.querySelector('#confirm-ok');
      if (ok && !ok.hidden) { ok.click(); return true; }
      const dlg = document.querySelector('#confirm[open]');
      if (dlg) { dlg.close('ok'); return true; }
    } catch (e) {}
    return false;
  };

  const waitSaveOwner = async () => {
    // Site busy=()=>!!game||starting||!jt.owner — vault use() no-ops until Web Lock owned
    for (let i = 0; i < 50; i++) {
      const txt = ((document.body && document.body.innerText) || '').slice(0, 2000);
      if (!/open elsewhere|another tab|w innym oknie|w innej karcie/i.test(txt)) {
        try {
          if (navigator.locks && navigator.locks.query) {
            const st = await navigator.locks.query();
            const held = (st.held || []).some((l) => l.name === 'nfsu2-saves');
            const pending = (st.pending || []).some((l) => l.name === 'nfsu2-saves');
            if (held || !pending) return 'owner:' + (held ? 'held' : 'free');
          } else {
            return 'owner:nolocks';
          }
        } catch (e) { return 'owner:ok'; }
      }
      await sleep(200);
    }
    return 'owner-timeout';
  };

  const forceStopVault = async () => {
    let did = 0;
    for (let i = 0; i < 10; i++) {
      if (!vaultIsLinked()) return 'stopped:' + did;
      try {
        const stopBtn = document.querySelector('#vault-stop');
        if (stopBtn) {
          stopBtn.disabled = false;
          stopBtn.click();
          did += 1;
        }
      } catch (e) {}
      await sleep(150);
      clickConfirmOk();
      acceptAnyCloudConfirm();
      await sleep(400);
      if (/stopped syncing|przestano|zatrzymano/i.test(vaultMsgText())) return 'stopped-msg:' + did;
    }
    // Clear persisted link keys (in-memory link may remain until forget — still helps next Load)
    try {
      const drop = [];
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i) || '';
        if (/^nfsu2-keyphrase/i.test(k)) drop.push(k);
      }
      drop.forEach((k) => { try { localStorage.removeItem(k); } catch (e) {} });
    } catch (e) {}
    return 'stop-fail-linked:' + vaultIsLinked();
  };

  const applyCloudSeed = async (seed) => {
    if (!seed) return 'no-seed';
    const exact = String(seed).trim();
    if (!exact) return 'empty-seed';
    window.__nfsu2HoldVault = true;
    window.__nfsu2LoggedIn = false;
    window.__nfsu2RequireLogin = true;
    // Stay on Saves for vault UI
    try {
      if (location.hash !== '#saves') location.hash = '#saves';
      await sleep(300);
    } catch (e) {}
    notes.push(await waitSaveOwner());

    const keys = [
      'nfsu2-cloud-seed', 'nfsu2_cloud_seed', 'cloud-seed', 'cloud_seed',
      'cloud-passphrase', 'cloud_passphrase', 'passphrase', 'seed',
      'nfsu2-seed', 'u2r-cloud-seed', 'u2r-passphrase', 'vault-seed', 'vault_seed',
    ];
    try {
      for (const k of keys) {
        localStorage.setItem(k, exact);
        sessionStorage.setItem(k, exact);
      }
    } catch (e) { return 'seed-storage-err:' + e; }

    // Never skip Load for this session — thin OPFS + cached sync looked "good" but blocked
    // full cloud career/mods restore. Always Stop → wipe local → Load my saves.
    notes.push('force-cloud-load');

    // Must Stop syncing first — form onsubmit is a no-op while sync.link exists
    notes.push(await forceStopVault());
    await sleep(400);
    // Wipe thin/broken local OPFS so Load restores full cloud career + settings.ini + mods
    notes.push(await wipeLocalSaveForCloudLoad());
    notes.push(await dumpOpfsSummary());
    await sleep(300);

    let vault = 'vault-wait';
    let nick = '';
    let mods = 0;
    const vaultDeadline = Date.now() + 50000;
    let submitted = 0;
    let lastSubmit = 0;
    while (Date.now() < vaultDeadline) {
      hideSiteChrome(false);
      showHud(_tr('cloudLogin', 'Cloud login…'), 'load');
      acceptAnyCloudConfirm();
      clickConfirmOk();

      // If still linked, keep stopping — never give up after one try
      if (vaultIsLinked() && !vaultLooksSynced()) {
        notes.push(await forceStopVault());
      }

      let input = document.querySelector('#vault-input');
      let form = document.querySelector('#vault-form');
      if (!input || !form) {
        try {
          location.hash = '#saves';
          document.querySelector('a[href="#saves"]')?.click();
        } catch (e) {}
        await sleep(250);
        input = document.querySelector('#vault-input');
        form = document.querySelector('#vault-form');
      }

      const linked = vaultIsLinked();
      const needSubmit = input && form && !linked && (submitted < 8)
        && (Date.now() - lastSubmit > 2800 || submitted === 0);
      if (needSubmit) {
        try { input.readOnly = false; } catch (e) {}
        fill(input, exact);
        try {
          // Prefer explicit "Load my saves" button (#vault-load)
          const loadBtn = document.querySelector('#vault-load');
          if (loadBtn && !loadBtn.hidden) loadBtn.click();
          else if (typeof form.requestSubmit === 'function') form.requestSubmit();
          else form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
          submitted += 1;
          lastSubmit = Date.now();
          notes.push('vault-submit:' + submitted);
        } catch (e) {
          submitted += 1;
          lastSubmit = Date.now();
        }
        await sleep(250);
        // Load cloud saves? / Use the cloud's
        clickConfirmOk();
        acceptAnyCloudConfirm();
        await sleep(500);
        clickConfirmOk();
      } else if (input) {
        try { input.readOnly = false; } catch (e) {}
        if (!(input.value || '').trim() || !linked) fill(input, exact);
      }

      if (submitted === 1 && Date.now() - lastSubmit < 900) {
        notes.push('vault-ui:' + !!(input && form) + '|linked:' + linked);
      }

      const msg = vaultMsgText();
      nick = await readNickNow();
      const opfsKeys = iniKeysOf((await readOpfsIni()) || '');
      mods = countModKeys(opfsKeys);
      let profiles = await listOpfsProfiles();
      const loggedIn = vaultLooksSynced() && nick && nick.length >= 2;

      if (loggedIn) {
        // Wait for restoreVault to finish writing career folders + richer settings.ini
        let bestIni = 0;
        for (let w = 0; w < 48; w++) {
          profiles = await listOpfsProfiles();
          const iniNow = await readOpfsIni();
          bestIni = Math.max(bestIni, iniNow ? iniNow.length : 0);
          mods = countModKeys(iniKeysOf(iniNow || ''));
          // Good restore: career dir(s) OR fat settings with several mod keys
          if (profiles.length > 0 && (mods >= 2 || bestIni > 800)) break;
          if (profiles.length > 0 && w > 16) break;
          await sleep(400);
        }
        notes.push(await dumpOpfsSummary());
        window.__nfsu2VaultUnlocked = true;
        window.__nfsu2LoggedIn = true;
        window.__nfsu2HoldVault = false;
        window.__nfsu2CoverUntilGame = true; // keep splash until freeroam canvas
        window.__nfsu2Nick = nick;
        vault = 'vault-login|mods:' + mods + '|profiles:' + profiles.length + '|iniB:' + bestIni + '|when:' + vaultWhenText().slice(0, 40);
        break;
      }
      if (/stopped syncing|synchronizacja wyłącz/i.test(msg)) vault = 'vault-stopped';
      else if (linked) vault = 'vault-linked-wait';
      else vault = 'vault-pending';
      await sleep(400);
    }

    nick = await readNickNow();
    mods = countModKeys(iniKeysOf((await readOpfsIni()) || ''));
    if (!window.__nfsu2LoggedIn) {
      window.__nfsu2HoldVault = false;
      window.__nfsu2CoverUntilGame = true;
      if (vault.indexOf('timeout') < 0 && vault.indexOf('login') < 0) vault = vault + '-timeout';
      if (nick && nick.length >= 2) {
        window.__nfsu2Nick = nick;
        notes.push('nick-only:' + nick);
      }
    }
    if (nick) window.__nfsu2Nick = nick;
    const parts = exact.replace(/-/g, ' ').trim().split(/\s+/).filter(Boolean).length;
    return 'seed-applied:' + parts + 'p|' + vault + '|nick:' + (nick || 'EMPTY') + '|mods:' + mods
      + '|loggedIn:' + !!window.__nfsu2LoggedIn;
  };

  // Splash covers everything. Order matters for real cloud login + mods:
  // 1) Unlock vault / Load cloud saves FIRST (do NOT write Kodi ini first — that creates a local
  //    save and can block / conflict with cloud Load, wiping mods).
  // 2) THEN overlay only Kodi prefs onto the cloud settings.ini (keep all mod keys).
  hideSiteChrome(false);
  showHud(_tr('loading', 'Loading'), 'load');
  try { if (window.__nfsu2Hud) window.__nfsu2Hud(_tr('loading', 'Loading'), 'load'); } catch (e) {}
  // Plugin UI substitutes lobby — keep opaque splash; never let site chrome show
  try {
    document.documentElement.classList.add('nfsu2-gameonly', 'nfsu2-cover');
    if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome();
  } catch (e) {}
  const fixedIni = normalizeIni(iniText);
  try {
    // Vault needs #saves DOM, but splash covers it — user never sees lobby
    if (location.hash !== '#saves') location.hash = '#saves';
    await sleep(200);
  } catch (e) {}

  const state = await waitPlayReady();
  notes.push('wait:' + state);
  if (state === 'gpu-adapter-fail' || (siteGraphicsBlocked() && !window.__nfsu2GpuAdapterOk)) {
    // Keep splash — never uncover lobby Graphics / Not ready banner
    hideSiteChrome(false);
    showHud(_tr('webgpuDevice', 'WebGPU is not available on this device'), 'err');
    return notes.concat(['gpu-adapter-fail', 'Graphics/WebGPU Not ready', 'bootstrapped']).join('|');
  }
  showHud(_tr('cloudLogin', 'Cloud login…'), 'load');

  notes.push(await applyCloudSeed(typeof cloudSeed !== 'undefined' ? cloudSeed : ''));

  // Start from CLOUD ini (mods + profile); overlay only Kodi A/V prefs
  let saved = false;
  try {
    const cloudText = await readOpfsIni();
    const cloudKeys = iniKeysOf(cloudText || '');
    const want = iniKeysOf(fixedIni);
    let merged = (cloudText && cloudText.trim()) ? cloudText : fixedIni;
    // Overlay keys from Kodi/plugin (quality profiler + user prefs).
    ['language', 'movies', 'sound', 'fps', 'roam', 'online', 'gamepad', 'autosave', 'snow',
     'fullscreen', 'gamepad_deadzone', 'resolution', 'native_resolution', 'sun_shadows',
     'fsaa', 'anisotropic', 'hq_vinyls', 'max_pixels', 'road_textures', 'ui_textures',
     'pixelated_textures', 'other_headlights', 'fov_scale'].forEach((k) => {
      if (!(k in want) || want[k] === '' || want[k] == null) return;
      if (new RegExp('^\\s*' + k + '\\s*=', 'mi').test(merged)) {
        merged = merged.replace(new RegExp('^\\s*' + k + '\\s*=\\s*.*$', 'mi'), k + ' = ' + want[k]);
      } else {
        merged += k + ' = ' + want[k] + '\n';
      }
      notes.push('overlay:' + k + '=' + want[k]);
    });
    // Policy: Cloud must not leave snow on unless plugin explicitly set snow=on
    if (!want.snow || String(want.snow).toLowerCase() !== 'on') {
      if (/^\s*snow\s*=/mi.test(merged)) {
        merged = merged.replace(/^\s*snow\s*=\s*.*$/mi, 'snow = off');
      } else {
        merged += 'snow = off\n';
      }
      notes.push('overlay:snow=off(policy)');
    }
    const nickNow = (cloudKeys.roam_name || window.__nfsu2Nick || want.roam_name || '').trim();
    if (nickNow) {
      if (new RegExp('^\\s*roam_name\\s*=', 'mi').test(merged)) {
        merged = merged.replace(new RegExp('^\\s*roam_name\\s*=\\s*.*$', 'mi'), 'roam_name = ' + nickNow);
      } else {
        merged += 'roam_name = ' + nickNow + '\n';
      }
      window.__nfsu2Nick = nickNow;
      notes.push('nick-kept:' + nickNow);
    }
    // Never blind-uncomment mods; keep Cloud mod keys as-is
    const modN = countModKeys(iniKeysOf(merged));
    notes.push('mods-kept:' + modN + '|no-blind-uncomment');
    notes.push(await writeOpfsIni(merged));
    // Diagnostics: which mod / cloud keys survived Load
    try {
      const allKeys = Object.keys(iniKeysOf(merged));
      const modHit = MOD_INI_KEYS.filter((k) => allKeys.indexOf(k) >= 0);
      notes.push('iniKeys:' + allKeys.length + '|modHit:' + modHit.join(','));
    } catch (e) {}
    // Write OPFS only — do NOT click site settings UI (auto-toggles options user never chose)
    try {
      const area = document.querySelector('#settings-text');
      if (area) {
        area.value = merged;
      }
    } catch (e) {}
    saved = true;
    if (nickNow) {
      try {
        const nameEl = document.querySelector('#name-input');
        if (nameEl) fill(nameEl, nickNow);
      } catch (e) {}
    }
  } catch (e) {
    notes.push('merge-err');
    notes.push(await writeOpfsIni(fixedIni));
  }
  notes.push(saved ? 'ini:cloud-merge' : 'ini:fallback');

  try {
    const rb = await readBackPrefs();
    notes.push('readback:' + rb);
    console.log('[nfsu2] settings readback', rb);
  } catch (e) {
    notes.push('readback-err');
  }

  const playLink = document.querySelector('a[href="#play"]');
  if (playLink) {
    playLink.click();
    await sleep(200);
  }

  notes.push(await forceUnmuteAudio());
  dismissBlockers();

  if (!autoPlay) return notes.concat([saved ? 'saved' : 'no-ui']).join('|');

  // Keep trying Play / offline in-page even if the CDP evaluate ends or reconnects.
  if (!window.__nfsu2BgStart) {
    window.__nfsu2BgStart = setInterval(() => {
      try {
        if (findGameCanvas()) {
          window.__nfsu2PlayClicked = true;
          let live = false;
          try { live = !!(window.__nfsu2FreeroamLive && window.__nfsu2FreeroamLive()); } catch (e) {}
          if (!live) {
            hideSiteChrome(false);
            showHud(_tr('loading', 'Loading'), 'load');
            return;
          }
          hideSiteChrome(true);
          window.__nfsu2RealGame = true;
          try { if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome(); } catch (e) {}
          try { if (window.__nfsu2FadeSplash) window.__nfsu2FadeSplash(); } catch (e) {}
          clearInterval(window.__nfsu2BgStart);
          window.__nfsu2BgStart = null;
          return;
        }
        const st = ((document.querySelector('#status') || {}).textContent || '');
        if (/did not start|not ready|waiting|offline|cloud/i.test(st)) {
          showHud(st || _tr('retryStart', 'Retrying start…'), 'load');
          dismissBlockers();
          recoverFromFailedStart();
        } else {
          dismissBlockers();
          forcePlayEnabled();
          clickPlay();
        }
      } catch (e) {}
    }, 3200);
  }

  let hit = null;
  for (let i = 0; i < 25; i++) {
    dismissBlockers();
    forcePlayEnabled();
    showHud(_tr('startFreeroam', 'Starting freeroam…'), 'load');
    hit = await clickPlay();
    if (hit) {
      window.__nfsu2PlayClicked = true;
      break;
    }
    if (findGameCanvas()) {
      hit = 'canvas-present';
      window.__nfsu2PlayClicked = true;
      break;
    }
    await sleep(350);
  }
  // Cover site chrome but do NOT fade splash yet (enterGameOnlyMode may try)
  notes.push(enterGameOnlyMode(false));
  if (!hit) {
    const err = captureSiteError() || _tr('playFailed', 'Could not press Play');
    showHud(err, 'err');
    notes.push('site-err:' + err.slice(0, 200));
    // Still leave background starter running — Python poll may catch late canvas
    return notes.concat([saved ? 'saved-no-play' : 'no-play', 'bootstrapped']).join('|');
  }

  notes.push(hit);
  // Short canvas wait only — long wait + recover happens in Python (survives CDP reconnect)
  let hasCanvas = await waitForCanvas(12000);
  if (!hasCanvas) {
    const err = captureSiteError();
    if (err) notes.push('status-early:' + err.slice(0, 160));
    showHud(err || _tr('waitingStart', 'Waiting for the game to start…'), 'load');
    await recoverFromFailedStart();
    hasCanvas = await waitForCanvas(8000);
  }
  notes.push(hasCanvas ? 'canvas-ready' : 'pending-canvas');
  notes.push(await forceUnmuteAudio());
  try {
    const c = findGameCanvas();
    if (c) {
      c.focus();
      c.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    }
  } catch (e) {}
  // Keep opaque splash until freeroam is live — never flash lobby/pages
  window.__nfsu2RequireLogin = true;
  let live = false;
  for (let i = 0; i < 55; i++) {
    hideSiteChrome(false);
    showHud(window.__nfsu2LoggedIn ? _tr('loading', 'Loading') : _tr('cloudLogin', 'Cloud login…'), 'load');
    try {
      if (window.__nfsu2FreeroamLive && window.__nfsu2FreeroamLive()) { live = true; break; }
    } catch (e) {}
    const st = ((document.querySelector('#status') || {}).textContent || '');
    if (hasCanvas && window.__nfsu2LoggedIn && /gra trwa|playing|in game|roaming|w grze/i.test(st)) {
      live = true; break;
    }
    await sleep(400);
  }
  // Do NOT ForceFade — canvas alone ≠ freeroam; ForceFade flashed the lobby menu.
  if (live) {
    notes.push(enterGameOnlyMode(true));
    notes.push('in-game');
    notes.push('nick:' + (window.__nfsu2Nick || ((document.querySelector('#name-input')||{}).value)||'EMPTY'));
    notes.push('loggedIn:' + !!window.__nfsu2LoggedIn);
    // Nuke lobby FIRST, keep splash opaque, THEN fade
    try { if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome(); } catch (e) {}
    hideSiteChrome(true);
    await sleep(350);
    try { if (window.__nfsu2FadeSplash) window.__nfsu2FadeSplash(); } catch (e) {}
    await sleep(700);
  } else {
    // Stay covered — better Loading forever than lobby flash
    hideSiteChrome(false);
    showHud(_tr('loading', 'Loading'), 'load');
    notes.push('pending-freeroam|loggedIn:' + !!window.__nfsu2LoggedIn + '|canvas:' + !!hasCanvas);
  }
  return notes.concat(['play', 'bootstrapped']).join('|');
})
"""

_GAME_PROBE_JS = r"""
(() => {
  const isGame = (c) => {
    if (!c) return false;
    const w=c.width|0,h=c.height|0,cw=c.clientWidth|0,ch=c.clientHeight|0;
    return (cw>=800&&ch>=450) || (w>=1280&&h>=720&&cw>=200)
      || (cw>=Math.floor((window.innerWidth||0)*0.6)
          && ch>=Math.floor((window.innerHeight||0)*0.5));
  };
  const c = [...document.querySelectorAll('canvas')].find(isGame) || null;
  // Soft lobby hide only — never treat #settings / game menus as shell leak
  try { if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome(); } catch (e) {}
  const shellSels = ['#page-nav','#cards','#players','#news','#home','.site-footer','#donate-btn','#discord'];
  let shellVis = false;
  let shellLeak = '';
  for (const sel of shellSels) {
    const shell = document.querySelector(sel);
    if (!shell) continue;
    const cs = getComputedStyle(shell);
    const r = shell.getBoundingClientRect();
    // Only count on-screen painted chrome — DOM leftovers with display:none are OK
    const painted = cs.display !== 'none' && cs.visibility !== 'hidden'
      && parseFloat(cs.opacity || '1') > 0.05 && r.width >= 2 && r.height >= 2
      && r.bottom > 0 && r.right > 0
      && r.top < (window.innerHeight || 0) && r.left < (window.innerWidth || 0);
    if (painted) {
      shellVis = true;
      shellLeak = sel;
      break;
    }
  }
  const splash = document.getElementById('nfsu2-splash');
  const splashCs = splash ? getComputedStyle(splash) : null;
  const splashVis = !!(splash
    && splashCs
    && splashCs.display !== 'none'
    && splashCs.visibility !== 'hidden'
    && !splash.classList.contains('nfsu2-fade')
    && parseFloat(splashCs.opacity || '1') > 0.2);
  const bo = document.getElementById('nfsu2-blackout');
  const boVis = !!(bo && getComputedStyle(bo).display !== 'none'
    && getComputedStyle(bo).opacity !== '0');
  const status = ((document.querySelector('#status')||{}).textContent||'').trim();
  const lang = document.querySelector('#lang-pick');
  const ingame = !!(c && (window.__nfsu2GameOnly || window.__nfsu2RealGame));
  return {
    hash: location.hash,
    host: location.hostname,
    canvas: !!c,
    cw: c ? c.clientWidth : 0,
    ch: c ? c.clientHeight : 0,
    bw: c ? c.width : 0,
    bh: c ? c.height : 0,
    gameonly: !!window.__nfsu2GameOnly,
    shellHidden: !shellVis,
    shellLeak: shellLeak,
    splash: splashVis,
    lobbyPixels: shellVis && !splashVis && !ingame && !c,
    opfsIni: !!window.__nfsu2OpfsIniWritten,
    vault: !!window.__nfsu2VaultUnlocked,
    loggedIn: !!window.__nfsu2LoggedIn,
    vaultMsg: ((document.querySelector('#vault-msg')||{}).textContent||'').trim().slice(0, 80),
    holdsLink: !!(document.querySelector('#vault-on') && !document.querySelector('#vault-on').hidden),
    vaultWhen: ((document.querySelector('#vault-when')||{}).textContent||'').trim().slice(0, 60),
    nick: (window.__nfsu2Nick || ((document.querySelector('#name-input')||{}).value) || '').trim(),
    splashCovering: !!(splashVis || (!ingame && document.documentElement.classList.contains('nfsu2-gameonly'))),
    lang: lang ? (lang.value || '') : '',
    'in-game': ingame || !!c,
    blackout: boVis,
    status: status,
    playDisabled: !!(document.querySelector('#play-roam')||{}).disabled,
    siteErr: status,
  };
})()
"""

_RECOVER_JS = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  try { if (window.__nfsu2Hud) window.__nfsu2Hud((window.__nfsu2I18n&&window.__nfsu2I18n.retryGame)||'Retrying game start…', 'load'); } catch (e) {}
  const dismiss = () => {
    try {
      document.querySelectorAll('dialog[open]').forEach((d) => {
        try { d.close(); } catch (e) {}
      });
      Array.from(document.querySelectorAll('button, a, [role="button"]')).forEach((el) => {
        const t = (el.textContent || '').replace(/\s+/g, ' ').trim().toLowerCase();
        if (/reload|try again|retry|od[sś]wie[zż]/.test(t)) return;
        if (/play offline|stop waiting|skip|continue|not now|without cloud|dismiss/.test(t)) {
          try { el.click(); } catch (e) {}
        }
      });
    } catch (e) {}
  };
  dismiss();
  const play = document.querySelector('#play-roam');
  if (play) {
    play.disabled = false;
    play.removeAttribute('disabled');
    try { play.click(); } catch (e) {}
  }
  await sleep(300);
  const c = [...document.querySelectorAll('canvas')].find((el) => {
    const cw = el.clientWidth|0, ch = el.clientHeight|0;
    return cw >= 800 && ch >= 450;
  });
  return c ? 'recovered-canvas' : ('status:' + (((document.querySelector('#status')||{}).textContent)||'').slice(0,120));
})()
"""


def _cdp_nav_error(exc: BaseException) -> bool:
    s = str(exc).lower()
    return "navigated" in s or "closed" in s or "-32000" in s


def _rebind_session(session: "CDPSession", port: int, timeout: float = 8.0) -> None:
    try:
        session.close()
    except Exception:
        pass
    close_stray_browser_targets(port)
    session.connect(timeout=timeout)
    try:
        session.call("Runtime.enable", timeout=3.0)
        session.call("Page.enable", timeout=3.0)
    except Exception:
        pass
    try:
        session.call(
            "Emulation.setDefaultBackgroundColorOverride",
            {"color": {"r": 0, "g": 0, "b": 0, "a": 1}},
            timeout=2.0,
        )
    except Exception:
        pass
    try:
        session.evaluate(_early_hide_js() + "; 'ok'", await_promise=False, timeout=3.0)
    except Exception:
        pass


def _safe_evaluate(
    session: "CDPSession",
    port: int,
    expression: str,
    *,
    await_promise: bool = True,
    timeout: float = 60.0,
    retries: int = 4,
) -> Any:
    last: Optional[Exception] = None
    for attempt in range(retries):
        try:
            return session.evaluate(expression, await_promise=await_promise, timeout=timeout)
        except Exception as exc:
            last = exc
            if not _cdp_nav_error(exc) and not isinstance(exc, (ConnectionError, TimeoutError, OSError)):
                raise
            xbmc.log(f"[nfsu2] CDP eval reconnect ({attempt+1}/{retries}): {exc}", xbmc.LOGWARNING)
            time.sleep(0.4 + 0.3 * attempt)
            try:
                _rebind_session(session, port, timeout=10.0)
            except Exception as rexc:
                last = rexc
                time.sleep(0.5)
    if last:
        raise last
    raise RuntimeError("CDP evaluate failed")

# True software-only GPU identity tokens (match against renderer/vendor strings only —
# never against whole probe JSON, which always contains a "swiftshader" key).
_SOFT_GPU_TOKENS = (
    "swiftshader",
    "llvmpipe",
    "softpipe",
    "lavapipe",
    "microsoft basic render",
    "software rasterizer",
    "google swiftshader",
)
_HW_GPU_TOKENS = (
    "intel",
    "mesa",
    "iris",
    "i965",
    "amd",
    "radeon",
    "nvidia",
    "geforce",
    "quadro",
    "angle (intel",
    "angle (amd",
    "angle (nvidia",
    "uhd graphics",
    "hd graphics",
)


def parse_gpu_probe(info: str) -> Dict[str, Any]:
    """Parse probe_gpu JSON; empty dict on failure / non-JSON."""
    if not info or str(info).startswith("gpu-probe-failed"):
        return {}
    try:
        raw = info if isinstance(info, str) else str(info)
        g = json.loads(raw) if raw.lstrip().startswith("{") else {}
        return g if isinstance(g, dict) else {}
    except Exception:
        return {}


def gpu_probe_identity_blob(info: str, g: Optional[Dict[str, Any]] = None) -> str:
    """
    Renderer/vendor/adapter identity only — never the whole JSON dump.

    Matching soft tokens against the full probe string false-positives on the
    key name ``"swiftshader": false`` (v1.7.48/49 loud-fail path).
    """
    data = g if g is not None else parse_gpu_probe(info)
    if data:
        parts = [
            str(data.get("glRenderer") or ""),
            str(data.get("renderer") or ""),
            str(data.get("adapterName") or ""),
            str(data.get("vendor") or ""),
            str(data.get("backend") or ""),
        ]
        ai = data.get("adapterInfo")
        if isinstance(ai, dict):
            for key in ("vendor", "device", "description", "architecture"):
                parts.append(str(ai.get(key) or ""))
        return " ".join(parts).lower()
    # Non-JSON fallback: strip known JSON key names that would false-positive.
    low = (info or "").lower()
    for noise in (
        '"swiftshader"',
        "'swiftshader'",
        '"soft"',
        "'soft'",
        "swiftshader:",
        "soft:",
    ):
        low = low.replace(noise, " ")
    return low


def is_software_gpu_probe(info: str) -> bool:
    """
    True only for real software rasterizers (SwiftShader / llvmpipe / softpipe / …).

    Hardware Intel/Mesa/ANGLE-on-Intel must return False even when WebGPU adapter
    is missing or the probe JSON contains ``"swiftshader": false``.
    """
    g = parse_gpu_probe(info)
    blob = gpu_probe_identity_blob(info, g)
    soft_in_blob = any(tok in blob for tok in _SOFT_GPU_TOKENS)
    hw_in_blob = any(tok in blob for tok in _HW_GPU_TOKENS)
    if g:
        flagged = g.get("soft") is True or g.get("swiftshader") is True
        if flagged:
            # Explicit soft flag — still prefer clear HW GL identity (mis-parse guard).
            if hw_in_blob and not soft_in_blob:
                return False
            return True
        if g.get("soft") is False or g.get("swiftshader") is False:
            return soft_in_blob
        if g.get("intel") is True or g.get("hardware") is True:
            return soft_in_blob  # only soft if identity string says so
        if soft_in_blob:
            return True
        return False
    return soft_in_blob


def is_hardware_gl_probe(info: str) -> bool:
    """True when WebGL/ANGLE reports a host GPU (Intel/Mesa/AMD/NVIDIA), not soft."""
    if is_software_gpu_probe(info):
        return False
    g = parse_gpu_probe(info)
    if g.get("intel") is True or g.get("hardware") is True:
        return True
    blob = gpu_probe_identity_blob(info, g)
    if any(tok in blob for tok in _HW_GPU_TOKENS):
        return True
    # Any non-empty non-soft GL renderer counts as hardware context present.
    renderer = str(g.get("glRenderer") or g.get("renderer") or "").strip()
    return bool(renderer)


def probe_gpu(port: int, timeout: float = 20.0) -> str:
    """Best-effort WebGL + WebGPU summary via CDP (for engine.log / gpu_verify)."""
    session = CDPSession(port=port)
    try:
        session.connect(timeout=timeout)
        try:
            session.call("Page.enable", timeout=3.0)
            session.call("Runtime.enable", timeout=3.0)
        except Exception:
            pass
        # Prefer JS WebGPU + WebGL renderer string over navigating chrome://gpu
        expr = r"""
(async () => {
  const out = {
    webgpu: !!navigator.gpu,
    renderer: null,
    glRenderer: null,
    adapterName: null,
    vendor: null,
    adapter: null,
    soft: false,
    swiftshader: false,
    backend: null,
    compat: false,
    hardware: false,
    intel: false,
  };
  try {
    const c = document.createElement('canvas');
    const gl = c.getContext('webgl2') || c.getContext('webgl') || c.getContext('experimental-webgl');
    if (gl) {
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      if (ext) {
        out.vendor = gl.getParameter(ext.UNMASKED_VENDOR_WEBGL);
        out.glRenderer = gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
      } else {
        out.glRenderer = gl.getParameter(gl.RENDERER);
        out.vendor = gl.getParameter(gl.VENDOR);
      }
      out.renderer = out.glRenderer;
    }
  } catch (e) { out.glErr = String(e); }
  try {
    if (navigator.gpu) {
      const tryA = async (opts) => {
        try { return await navigator.gpu.requestAdapter(opts || {}); } catch (e) { return null; }
      };
      // Core first, then Compatibility (required for Dawn OpenGLES on ANGLE/Intel HD).
      const attempts = [
        { powerPreference: 'high-performance' },
        { powerPreference: 'low-power' },
        {},
        { featureLevel: 'compatibility', powerPreference: 'high-performance' },
        { featureLevel: 'compatibility' },
        { compatibilityMode: true, powerPreference: 'high-performance' },
        { compatibilityMode: true },
      ];
      let a = null;
      let usedCompat = false;
      for (const opts of attempts) {
        const cand = await tryA(opts);
        if (!cand) continue;
        a = cand;
        usedCompat = !!(opts.featureLevel === 'compatibility' || opts.compatibilityMode);
        const blob = JSON.stringify(cand.info || {}).toLowerCase();
        const soft = /swiftshader|llvmpipe|lavapipe|softpipe/.test(blob);
        if (!soft) break;
      }
      if (a) {
        out.adapter = true;
        out.compat = usedCompat;
        try {
          const info = a.info || (a.requestAdapterInfo ? await a.requestAdapterInfo() : null);
          if (info) {
            out.vendor = out.vendor || info.vendor || null;
            out.adapterName = info.device || info.description || null;
            out.renderer = out.glRenderer || out.adapterName;
            out.adapterInfo = info;
            out.backend = info.architecture || info.backend || null;
          }
        } catch (e2) { out.adapterInfoErr = String(e2); }
        out.features = a.features ? Array.from(a.features).slice(0, 12) : [];
      } else {
        out.adapter = false;
      }
    }
  } catch (e) { out.gpuErr = String(e); }
  // Soft match ONLY on identity strings — never on JSON key names.
  const r = (
    (out.glRenderer || '') + ' ' +
    (out.adapterName || '') + ' ' +
    (out.renderer || '') + ' ' +
    (out.vendor || '') + ' ' +
    JSON.stringify(out.adapterInfo || {})
  ).toLowerCase();
  const softRe = /swiftshader|llvmpipe|softpipe|microsoft basic render|lavapipe|software rasterizer/;
  out.soft = softRe.test(' ' + r + ' ');
  out.swiftshader = out.soft; // alias kept for older log parsers
  out.hardware = !out.soft && !!(out.glRenderer || out.renderer || out.adapter);
  out.intel = /intel|mesa.*intel|\bi965\b|\biris\b|\bhud\b|\buhd\b|hd graphics/.test(' ' + r + ' ');
  return out;
})()
"""
        val = session.evaluate(expr, await_promise=True, timeout=25.0)
        return json.dumps(val) if not isinstance(val, str) else val
    except Exception as exc:
        return f"gpu-probe-failed:{exc}"
    finally:
        session.close()


def dismiss_chrome_noise(session: CDPSession) -> None:
    """Best-effort: kill Chrome UI noise — only plugin overlays allowed."""
    try:
        session.call("Page.bringToFront", timeout=2.0)
    except Exception:
        pass
    try:
        session.call(
            "Browser.grantPermissions",
            {
                "permissions": [
                    "audioCapture",
                    "videoCapture",
                    "clipboardReadWrite",
                    "clipboardSanitizedWrite",
                ]
            },
            timeout=3.0,
        )
    except Exception:
        pass
    try:
        session.call("Page.setInterceptFileChooserDialog", {"enabled": False}, timeout=2.0)
    except Exception:
        pass
    # Auto-dismiss native JS dialogs if any are open
    try:
        session.call("Page.handleJavaScriptDialog", {"accept": False}, timeout=1.0)
    except Exception:
        pass
    try:
        session.evaluate(
            """(() => {
              try {
                window.alert = function(){};
                window.confirm = function(){ return true; };
                window.prompt = function(){ return null; };
              } catch (e) {}
              try {
                var cs = document.getElementById('nfsu2-cursor-hide');
                if (!cs) {
                  cs = document.createElement('style');
                  cs.id = 'nfsu2-cursor-hide';
                  (document.documentElement||document.head).appendChild(cs);
                }
                cs.setAttribute('data-ver', '1.8.4');
                cs.textContent = 'html,body{overflow:hidden!important;scrollbar-width:none!important;'
                  + '-ms-overflow-style:none!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
                  + 'html::-webkit-scrollbar,body::-webkit-scrollbar,*::-webkit-scrollbar{'
                  + 'display:none!important;width:0!important;height:0!important;}'
                  + 'html,body,*,*::before,*::after{cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
                  + '*{scrollbar-width:none!important;-ms-overflow-style:none!important;}';
                try { document.documentElement.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0'; } catch (e0) {}
                try { document.documentElement.style.overflow = 'hidden'; } catch (e0b) {}
                try { if (document.body) { document.body.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0'; document.body.style.overflow = 'hidden'; } } catch (e1) {}
                if (!window.__nfsu2CursorLock) {
                  window.__nfsu2CursorLock = setInterval(function () {
                    try {
                      var blank = 'url("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==") 0 0';
                      var node = document.getElementById('nfsu2-cursor-hide');
                      var parent = document.head || document.documentElement;
                      if (node && parent) parent.appendChild(node);
                      document.documentElement.style.setProperty('cursor', blank, 'important');
                      if (document.body) document.body.style.setProperty('cursor', blank, 'important');
                    } catch (eL) {}
                  }, 400);
                }
              } catch (eC) {}
              try {
                document.querySelectorAll(
                  '[class*="infobar"],[id*="infobar"],[class*="bubble"],[class*="toast"],'
                  + '[role="alert"],[aria-live]'
                ).forEach((n) => {
                  const t = ((n.innerText||'') + (n.className||'')).toLowerCase();
                  if (/google|password|translate|restore|sign.?in|chromium|chrome|cookie|notification/.test(t)) {
                    try { n.remove(); } catch (e) {}
                  }
                });
              } catch (e) {}
              return 'ok';
            })()""",
            await_promise=False,
            timeout=3.0,
        )
    except Exception:
        pass


_SPLASH_LOGO_DATA_URI: Optional[str] = None


def _splash_logo_data_uri() -> str:
    """Cached data-URI for plugin PNG logo (splash overlay + boot)."""
    global _SPLASH_LOGO_DATA_URI
    if _SPLASH_LOGO_DATA_URI is not None:
        return _SPLASH_LOGO_DATA_URI
    candidates = []
    try:
        import xbmcaddon

        media = os.path.join(xbmcaddon.Addon().getAddonInfo("path"), "resources", "media")
        for name in ("splash-logo.png", "logo.png", "clearlogo.png", "icon.png"):
            candidates.append(os.path.join(media, name))
    except Exception:
        pass
    try:
        from . import runtime as runtime_mod

        candidates.append(os.path.join(runtime_mod.chrome_profile_dir(), "nfsu2-splash-logo.png"))
    except Exception:
        pass
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                with open(path, "rb") as fh:
                    raw = fh.read()
                _SPLASH_LOGO_DATA_URI = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
                return _SPLASH_LOGO_DATA_URI
            except OSError:
                continue
    _SPLASH_LOGO_DATA_URI = ""
    return ""


def _pad_map_js() -> str:
    try:
        from . import padmap

        return padmap.map_json()
    except Exception:
        return (
            '{"confirm":0,"back":1,"start":9,"select":8,'
            '"up":12,"down":13,"left":14,"right":15}'
        )


def _overlay_i18n() -> dict:
    try:
        from . import langutil

        return langutil.overlay_i18n()
    except Exception:
        return {}


def _prepaint_cover_js() -> str:
    """Synchronous opaque cover. Registered alone so it runs before the site paints.

    The full splash script is large; Chrome can paint nfsu2.xyz while that script
    is still compiling. This one only mounts a black cover + loader shell and
    holds it until the real splash sets __nfsu2SplashCommitted.
    """
    pack = _overlay_i18n()
    loading = json.dumps(pack.get("loading") or "Loading", ensure_ascii=True)
    try:
        from . import langutil

        prelude = langutil.overlay_i18n_js()
    except Exception:
        prelude = "window.__nfsu2I18n=window.__nfsu2I18n||{};"
    return prelude + """
(function(){
  try {
    var html = document.documentElement;
    if (!html) return;
    var LOADING = """ + loading + """;
    var paint = function(){
      try {
        if (window.__nfsu2RealGame || window.__nfsu2SplashFading) return;
        html.classList.add('nfsu2-cover','nfsu2-gameonly');
        try { html.style.setProperty('background','#000','important'); } catch (eB) { html.style.background = '#000'; }
        var bo = document.getElementById('nfsu2-blackout');
        if (!bo) {
          bo = document.createElement('div');
          bo.id = 'nfsu2-blackout';
          html.appendChild(bo);
        }
        bo.style.cssText = 'position:fixed;inset:0;z-index:2147483645;display:block;background:#000;opacity:1;visibility:visible;pointer-events:none;';
        var sp = document.getElementById('nfsu2-splash');
        if (!sp) {
          sp = document.createElement('div');
          sp.id = 'nfsu2-splash';
          sp.innerHTML = '<div class="nfsu2-splash-inner"><div class="nfsu2-loading"></div></div>';
          html.appendChild(sp);
        }
        var ld = sp.querySelector('.nfsu2-loading');
        if (ld && !ld.textContent) ld.textContent = LOADING;
        var committed = !!(window.__nfsu2SplashCommitted && sp.getAttribute('data-nfsu2-full') === '1');
        if (!committed) {
          sp.style.cssText = 'position:fixed;inset:0;z-index:2147483646;display:flex;align-items:center;justify-content:center;background:#000;opacity:1;visibility:visible;pointer-events:all;';
          try { if (bo.parentNode) html.appendChild(bo); } catch (e0) {}
          try { if (sp.parentNode) html.appendChild(sp); } catch (e1) {}
        }
      } catch (eP) {}
    };
    window.__nfsu2PrepaintCover = paint;
    paint();
    if (!window.__nfsu2CoverPin) {
      var n = 0;
      window.__nfsu2CoverPin = setInterval(function(){
        n += 1;
        try {
          if (window.__nfsu2RealGame || window.__nfsu2SplashFading || window.__nfsu2SplashCommitted || n > 40) {
            clearInterval(window.__nfsu2CoverPin);
            window.__nfsu2CoverPin = null;
            return;
          }
          paint();
        } catch (eI) {}
      }, 80);
    }
  } catch (e) {}
})();
"""


def _early_hide_js() -> str:
    """Pre-paint hide + logo Loading splash + skin volume / UG2 exit overlays."""
    logo = json.dumps(_splash_logo_data_uri())
    pad_map = _pad_map_js()
    try:
        from . import skin_osd

        overlay = skin_osd.inject_overlay_js()
    except Exception as exc:
        xbmc.log(f"[nfsu2] skin_osd overlay: {exc}", xbmc.LOGWARNING)
        overlay = "void 0;"
    core = r"""
(function () {
  try {
    var LOGO = """ + logo + r""";
    var _tr = function (k, fb) {
      try { var v = (window.__nfsu2I18n || {})[k]; if (v) return v; } catch (eT) {}
      return fb;
    };
    try { window.__nfsu2PadMap = """ + pad_map + r"""; } catch (eM) {}
    // Marketing lobby only. NEVER #settings / #sec-* / dialogs — freeroam menus live there.
    var LOBBY_HIDE = '#page-nav,#app>.side,nav.page-nav,#cards,#players,#news,#home,#lang-pick,'
      + '#changelog-btn,#donate-btn,#discord,#playlist,#reload-row,#newer-card,#lastgame-card,'
      + '#override-card,.site-footer,header.site,footer.site,#problems,#status,#status-sub,'
      + '.panel.page-nav';
    // Specific freeroam UI only — do NOT whitelist generic .overlay/.modal (lobby marketing uses those)
    // Whitelist all live #sec-* tabs + known freeroam overlays (site menu stays current).
    var GAME_MENU_KEEP = '#settings,#sec-settings,[id^="sec-"],#pause,#menu,#map,#location,'
      + '#confirm,dialog,[role="dialog"]';
    // Opaque splash on <html> covers lobby. Do NOT hide <body> — that zeros canvas.
    var COVER_CSS = 'html,body{background:#000!important;margin:0!important;padding:0!important;'
      + 'overflow:hidden!important;height:100%!important;width:100%!important;'
      + 'overscroll-behavior:none!important;scrollbar-width:none!important;-ms-overflow-style:none!important;'
      + 'cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + 'html::-webkit-scrollbar,body::-webkit-scrollbar,*::-webkit-scrollbar{'
      + 'display:none!important;width:0!important;height:0!important;}'
      + 'html,body,*,*::before,*::after{cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + 'html.nfsu2-cover,html.nfsu2-gameonly{background:#000!important;overflow:hidden!important;'
      + 'scrollbar-width:none!important;}'
      + 'html.nfsu2-cover,html.nfsu2-cover *,html.nfsu2-cover *::before,html.nfsu2-cover *::after,'
      + 'html.nfsu2-ingame,html.nfsu2-ingame *,html.nfsu2-ingame *::before,html.nfsu2-ingame *::after,'
      + 'html.nfsu2-gameonly,html.nfsu2-gameonly *,html.nfsu2-gameonly *::before,html.nfsu2-gameonly *::after{'
      + 'cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      // While splash covers: hide lobby (not after .nfsu2-ingame)
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #app,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #page-nav,html.nfsu2-cover:not(.nfsu2-ingame) #cards,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #players,html.nfsu2-cover:not(.nfsu2-ingame) #news,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #home,html.nfsu2-cover:not(.nfsu2-ingame) #problems,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #status,html.nfsu2-cover:not(.nfsu2-ingame) #status-sub,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #donate-btn,html.nfsu2-cover:not(.nfsu2-ingame) #discord,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #changelog-btn,html.nfsu2-cover:not(.nfsu2-ingame) .site-footer,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #playlist,html.nfsu2-cover:not(.nfsu2-ingame) #app>.side,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) nav.page-nav,html.nfsu2-cover:not(.nfsu2-ingame) #lang-pick,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #reload-row,html.nfsu2-cover:not(.nfsu2-ingame) #newer-card,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #lastgame-card,html.nfsu2-cover:not(.nfsu2-ingame) #override-card,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) header.site,html.nfsu2-cover:not(.nfsu2-ingame) footer.site,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) .site-header,html.nfsu2-cover:not(.nfsu2-ingame) #saves,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #vault,html.nfsu2-cover:not(.nfsu2-ingame) #login,'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #seed{'
      + 'visibility:hidden!important;opacity:0!important;pointer-events:none!important;}'
      + 'html.nfsu2-cover:not(.nfsu2-ingame) #app{background:#000!important;overflow:hidden!important;}'
      + 'html.nfsu2-ingame #app{display:block!important;visibility:visible!important;opacity:1!important;'
      + 'background:#000!important;position:fixed!important;inset:0!important;z-index:2!important;'
      + 'overflow:hidden!important;scrollbar-width:none!important;}'
      // Canvas UNDER #app — z-index:2 on canvas buried pause/location menus
      + 'html.nfsu2-ingame canvas,html.nfsu2-ingame #game,html.nfsu2-ingame .game,html.nfsu2-ingame [data-game]{'
      + 'opacity:1!important;visibility:visible!important;position:fixed!important;inset:0!important;'
      + 'width:100vw!important;height:100vh!important;z-index:0!important;display:block!important;'
      + 'background:#000!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + 'html.nfsu2-ingame.nfsu2-menu-open canvas,html.nfsu2-ingame.nfsu2-menu-open #game,'
      + 'html.nfsu2-ingame.nfsu2-menu-open .game,html.nfsu2-ingame.nfsu2-menu-open [data-game]{'
      + 'pointer-events:none!important;}'
      // Permanent lobby hide after freeroam — marketing only
      + 'html.nfsu2-ingame #page-nav,html.nfsu2-ingame #app>.side,html.nfsu2-ingame nav.page-nav,'
      + 'html.nfsu2-ingame #cards,html.nfsu2-ingame #players,html.nfsu2-ingame #news,html.nfsu2-ingame #home,'
      + 'html.nfsu2-ingame #donate-btn,html.nfsu2-ingame #discord,html.nfsu2-ingame #changelog-btn,'
      + 'html.nfsu2-ingame .site-footer,html.nfsu2-ingame #playlist,html.nfsu2-ingame #problems,'
      + 'html.nfsu2-ingame #lang-pick,html.nfsu2-ingame header.site,html.nfsu2-ingame footer.site,'
      + 'html.nfsu2-ingame #reload-row,html.nfsu2-ingame #newer-card,html.nfsu2-ingame #lastgame-card,'
      + 'html.nfsu2-ingame #override-card{'
      + 'display:none!important;visibility:hidden!important;opacity:0!important;pointer-events:none!important;}'
      // Whitelist in-game menus ABOVE canvas (all live #sec-* + pause / quit / location)
      + 'html.nfsu2-ingame #settings,html.nfsu2-ingame #sec-settings,html.nfsu2-ingame [id^="sec-"],'
      + 'html.nfsu2-ingame #pause,html.nfsu2-ingame #menu,html.nfsu2-ingame #map,'
      + 'html.nfsu2-ingame #location,html.nfsu2-ingame #confirm,'
      + 'html.nfsu2-ingame dialog,html.nfsu2-ingame [role="dialog"]{'
      + 'display:revert!important;visibility:visible!important;opacity:1!important;'
      + 'pointer-events:auto!important;z-index:100!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + 'html.nfsu2-ingame #settings *,html.nfsu2-ingame dialog *,html.nfsu2-ingame [role="dialog"] *,'
      + 'html.nfsu2-ingame #confirm *,html.nfsu2-ingame #pause *,html.nfsu2-ingame #map *,'
      + 'html.nfsu2-ingame #location *,html.nfsu2-ingame #menu *{'
      + 'visibility:visible!important;opacity:1!important;pointer-events:auto!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + '#nfsu2-exit-modal,#nfsu2-hud{visibility:visible!important;opacity:1!important;pointer-events:auto!important;'
      + 'z-index:2147483647!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + 'html:not(.nfsu2-ingame) #nfsu2-blackout{position:fixed!important;inset:0!important;z-index:2147483645!important;'
      + 'display:block!important;background:#000!important;opacity:1!important;visibility:visible!important;'
      + 'pointer-events:none!important;overflow:hidden!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'
      + 'html:not(.nfsu2-ingame) #nfsu2-splash{position:fixed!important;inset:0!important;z-index:2147483646!important;'
      + 'display:flex!important;align-items:center!important;justify-content:center!important;'
      + 'background:#000!important;opacity:1!important;visibility:visible!important;pointer-events:all!important;'
      + 'overflow:hidden!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;'
      + 'font-family:"Helvetica Neue",Helvetica,Arial,sans-serif!important;'
      + 'transition:opacity .5s ease!important;}'
      + '#nfsu2-splash .nfsu2-splash-inner{display:flex!important;flex-direction:column!important;'
      + 'align-items:center!important;justify-content:center!important;width:min(90vw,720px)!important;'
      + 'max-height:90vh!important;padding:24px!important;box-sizing:border-box!important;}'
      + '#nfsu2-splash.nfsu2-fade{opacity:0!important;pointer-events:none!important;visibility:hidden!important;}'
      + 'html.nfsu2-ingame #nfsu2-blackout,html.nfsu2-ingame #nfsu2-splash{'
      + 'display:none!important;visibility:hidden!important;opacity:0!important;pointer-events:none!important;z-index:-1!important;}'
      + '#nfsu2-splash img{max-width:min(42vw,420px)!important;max-height:min(28vh,220px)!important;'
      + 'width:auto!important;height:auto!important;object-fit:contain!important;object-position:center!important;'
      + 'opacity:1!important;visibility:visible!important;display:block!important;}'
      + '#nfsu2-splash .nfsu2-loading{margin-top:28px!important;color:#c4c4c4!important;'
      + 'font-size:clamp(15px,1.8vw,20px)!important;font-weight:700!important;font-style:italic!important;'
      + 'letter-spacing:.14em!important;text-transform:uppercase!important;'
      + 'visibility:visible!important;display:block!important;animation:nfsu2pulse 1.4s ease-in-out infinite!important;}'
      + '#nfsu2-splash .nfsu2-tag{margin-top:18px!important;color:#8a8a8a!important;font-size:13px!important;'
      + 'font-style:italic!important;letter-spacing:.08em!important;visibility:visible!important;}'
      + '@keyframes nfsu2pulse{0%,100%{opacity:.35}50%{opacity:1}}'
      + '#nfsu2-exit-modal{z-index:2147483647!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}'

    var COVER_CSS_VER = '1.8.4-cover';
    var ensureCoverCss = function () {
      try {
        var st = document.getElementById('nfsu2-early-hide');
        if (!st) {
          st = document.createElement('style');
          st.id = 'nfsu2-early-hide';
          (document.documentElement || document).appendChild(st);
        }
        // Refresh only when version drifts — rewriting textContent every tick
        // forces style recalc and tanks freeroam to ~1 FPS under CDP hammering.
        if (st.getAttribute('data-css') !== COVER_CSS_VER || !st.textContent) {
          st.textContent = COVER_CSS;
          st.setAttribute('data-css', COVER_CSS_VER);
        }
        // Keep style on <html> so body SPA swaps cannot remove it
        if (st.parentNode !== document.documentElement && document.documentElement) {
          document.documentElement.appendChild(st);
        }
      } catch (e) {}
    };

    var ensureSplash = function () {
      try {
        if (window.__nfsu2SplashFading && window.__nfsu2RealGame) return;
        var html = document.documentElement;
        if (!html) return;
        html.classList.add('nfsu2-gameonly', 'nfsu2-cover');
        html.style.background = '#000';
        html.style.overflow = 'hidden';
        html.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
        if (document.body) {
          document.body.style.background = '#000';
          document.body.style.overflow = 'hidden';
          document.body.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
        }
        ensureCoverCss();
        var mount = function (el) {
          // ALWAYS on <html>, never inside <body> (site replaces body content)
          if (el.parentNode !== html) html.appendChild(el);
        };
        var bo = document.getElementById('nfsu2-blackout');
        if (!bo) {
          bo = document.createElement('div');
          bo.id = 'nfsu2-blackout';
        }
        mount(bo);
        var sp = document.getElementById('nfsu2-splash');
        if (sp && window.__nfsu2SplashReady && sp.getAttribute('data-nfsu2-full') === '1') {
          mount(sp);
          // Remount order: blackout under splash so no chrome peeks through gaps
          try { if (bo.parentNode === html) html.appendChild(bo); } catch (eOrd0) {}
          try { if (sp.parentNode === html) html.appendChild(sp); } catch (eOrd1) {}
          if (!window.__nfsu2RealGame && !window.__nfsu2SplashFading) {
            try { sp.classList.remove('nfsu2-fade'); } catch (eF) {}
            // Keep inline fallback styles — clearing cssText broke the loader when CSS lag
            sp.style.cssText = 'position:fixed;inset:0;z-index:2147483646;display:flex;'
              + 'align-items:center;justify-content:center;background:#000;opacity:1;visibility:visible;'
              + 'pointer-events:all;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0;overflow:hidden;font-family:Helvetica,Arial,sans-serif';
            bo.style.cssText = 'position:fixed;inset:0;z-index:2147483645;display:block;background:#000;'
              + 'opacity:1;visibility:visible;pointer-events:none;overflow:hidden;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
            var ldKeep = sp.querySelector('.nfsu2-loading');
            if (ldKeep) {
              var wantLd = _tr('loading', 'Loading');
              if (!ldKeep.textContent || ldKeep.textContent === 'Loading') ldKeep.textContent = wantLd;
            }
            window.__nfsu2SplashCommitted = true;
          }
          return;
        }
        if (!sp) {
          sp = document.createElement('div');
          sp.id = 'nfsu2-splash';
        }
        if (sp.getAttribute('data-nfsu2-full') !== '1') {
          try { while (sp.firstChild) sp.removeChild(sp.firstChild); } catch (eClr) {}
          var inner = document.createElement('div');
          inner.className = 'nfsu2-splash-inner';
          if (LOGO) {
            var img = document.createElement('img');
            img.src = LOGO;
            img.alt = '';
            img.style.cssText = 'max-width:min(42vw,420px);max-height:min(28vh,220px);width:auto;height:auto;object-fit:contain;display:block';
            inner.appendChild(img);
          } else {
            var fb = document.createElement('div');
            fb.textContent = 'Underground 2 Revived';
            fb.style.cssText = 'color:#fff;font-size:clamp(22px,3.2vw,40px);font-weight:700;font-style:italic;text-align:center;padding:0 16px';
            inner.appendChild(fb);
          }
          var tag = document.createElement('div');
          tag.className = 'nfsu2-tag';
          tag.textContent = 'nfsu2.xyz';
          inner.appendChild(tag);
          var ld = document.createElement('div');
          ld.className = 'nfsu2-loading';
          ld.textContent = _tr('loading', 'Loading');
          inner.appendChild(ld);
          sp.appendChild(inner);
          sp.setAttribute('data-nfsu2-full', '1');
        }
        // Inline styles first — CSS sheet can lag a frame on soft GPU / SPA navigations
        bo.style.cssText = 'position:fixed;inset:0;z-index:2147483645;display:block;background:#000;'
          + 'opacity:1;visibility:visible;pointer-events:none;overflow:hidden;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
        sp.style.cssText = 'position:fixed;inset:0;z-index:2147483646;display:flex;'
          + 'align-items:center;justify-content:center;background:#000;opacity:1;visibility:visible;'
          + 'pointer-events:all;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0;overflow:hidden;font-family:Helvetica,Arial,sans-serif';
        mount(sp);
        try { if (bo.parentNode === html) html.appendChild(bo); } catch (eOrd2) {}
        try { if (sp.parentNode === html) html.appendChild(sp); } catch (eOrd3) {}
        window.__nfsu2SplashReady = true;
        window.__nfsu2SplashCommitted = true;
        try { if (window.__nfsu2CoverPin) { clearInterval(window.__nfsu2CoverPin); window.__nfsu2CoverPin = null; } } catch (ePin) {}
      } catch (e) {}
    };

    window.__nfsu2IsGameMenuEl = function (el) {
      try {
        if (!el) return false;
        if (el.id && /^(settings|sec-|pause|menu|map|location|confirm)/i.test(el.id)) return true;
        if (el.matches && el.matches(GAME_MENU_KEEP)) return true;
        if (el.closest && el.closest(GAME_MENU_KEEP)) return true;
      } catch (e) {}
      return false;
    };
    window.__nfsu2RevealGameMenus = function () {
      try {
        document.querySelectorAll(GAME_MENU_KEEP).forEach(function (el) {
          try {
            el.style.removeProperty('display');
            el.style.removeProperty('visibility');
            el.style.removeProperty('opacity');
            el.style.removeProperty('pointer-events');
            el.style.removeProperty('z-index');
          } catch (e0) {}
        });
      } catch (e) {}
    };
    // Visible freeroam site menu (pause / location / settings) — not marketing lobby
    window.__nfsu2GameMenuOpen = function () {
      try {
        var nodes = document.querySelectorAll(
          '#settings,#pause,#menu,#map,#location,#confirm,dialog[open],[role="dialog"]'
        );
        for (var i = 0; i < nodes.length; i++) {
          var el = nodes[i];
          if (!el || (el.id === 'confirm' && window.__nfsu2HoldVault)) continue;
          var st = window.getComputedStyle(el);
          if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') < 0.05) continue;
          var r = el.getBoundingClientRect();
          if (r.width > 48 && r.height > 48) return true;
        }
      } catch (e) {}
      return false;
    };
    window.__nfsu2SyncMenuClass = function () {
      try {
        var open = !!(window.__nfsu2GameMenuOpen && window.__nfsu2GameMenuOpen());
        window.__nfsu2MenuOpenLatched = open;
        document.documentElement.classList.toggle('nfsu2-menu-open', open);
        if (open && window.__nfsu2RevealGameMenus) window.__nfsu2RevealGameMenus();
      } catch (e) {}
    };
    window.__nfsu2NukeSiteChrome = function () {
      try {
        // Lobby marketing only — NEVER touch in-game pause/location/settings overlays
        ensureCoverCss();
        document.documentElement.classList.add('nfsu2-gameonly');
        if (window.__nfsu2RealGame) document.documentElement.classList.add('nfsu2-ingame');
        document.querySelectorAll(LOBBY_HIDE).forEach(function (el) {
          try {
            if (window.__nfsu2IsGameMenuEl(el)) return;
            el.style.setProperty('display', 'none', 'important');
            el.style.setProperty('visibility', 'hidden', 'important');
            el.style.setProperty('opacity', '0', 'important');
            el.style.setProperty('pointer-events', 'none', 'important');
          } catch (e0) {}
        });
        if (window.__nfsu2RealGame) {
          try { window.__nfsu2RevealGameMenus(); } catch (eR) {}
          try { window.__nfsu2SyncMenuClass(); } catch (eS) {}
          // Drop leftover cover layers that would sit above site menus
          try {
            var bo = document.getElementById('nfsu2-blackout');
            var sp = document.getElementById('nfsu2-splash');
            if (bo) bo.remove();
            if (sp) sp.remove();
          } catch (eB) {}
        }
      } catch (e) {}
    };
    // If a thinner binder already ran, still continue so FadeSplash / Hud / timers install.
    // Early return here previously left a broken loader (splash without fade handlers).
    var _reentry = !!window.__nfsu2EarlyHideInstalled;
    var _handlersReady = !!(window.__nfsu2FadeSplash && window.__nfsu2NukeSiteChrome);
    window.__nfsu2EarlyHideInstalled = true;
    if (_reentry && _handlersReady) {
      // Lightweight reentry: handlers already installed — never remount splash/CSS.
      // Full rebuild on every CDP evaluate was a desktop 1 FPS root cause.
      try {
        ensureCoverCss();
        if (window.__nfsu2RealGame) {
          try { window.__nfsu2NukeSiteChrome(); } catch (eN) {}
          return 'reentry-ingame';
        }
        document.documentElement.classList.add('nfsu2-gameonly', 'nfsu2-cover');
        if (!window.__nfsu2SplashCommitted || !document.getElementById('nfsu2-splash')) {
          try { ensureSplash(); } catch (eSp) {}
        }
        try { window.__nfsu2NukeSiteChrome(); } catch (eN2) {}
        return 'reentry-cover';
      } catch (eR) {}
    }
    // First install (or thin binder without FadeSplash) — full setup once.
    // Do NOT reset login/vault latches on a partial reentry that still needs handlers.
    if (!_reentry) {
      window.__nfsu2RequireLogin = true;
      window.__nfsu2LoggedIn = false;
      window.__nfsu2HoldVault = true; // until inject clears after vault
      window.__nfsu2CoverUntilGame = true; // NEVER uncover until freeroam
    } else {
      window.__nfsu2CoverUntilGame = window.__nfsu2CoverUntilGame !== false;
    }
    document.documentElement.style.background = '#000';
    document.documentElement.style.overflow = 'hidden';
    document.documentElement.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
    document.documentElement.style.color = 'transparent';
    document.documentElement.classList.add('nfsu2-gameonly', 'nfsu2-cover');
    ensureCoverCss();
    ensureSplash();

    // Kill page-level Chrome/site dialogs; only plugin modals allowed
    try {
      window.alert = function () { return undefined; };
      window.confirm = function () { return true; };
      window.prompt = function () { return null; };
    } catch (e) {}
    // Auto-accept site <dialog id="confirm"> for "Load cloud saves?" (profile restore).
    // Without this, CSS-hidden confirm never gets OK → empty nick / no cloud profile.
    try {
      if (!window.__nfsu2ConfirmHooked && typeof HTMLDialogElement !== 'undefined') {
        window.__nfsu2ConfirmHooked = true;
        var _showModal = HTMLDialogElement.prototype.showModal;
        HTMLDialogElement.prototype.showModal = function () {
          var self = this;
          var ret = _showModal.apply(self, arguments);
          try {
            if (self && self.id === 'confirm') {
              setTimeout(function () {
                try {
                  var title = ((document.querySelector('#confirm-title') || {}).textContent || '');
                  var ok = ((document.querySelector('#confirm-ok') || {}).textContent || '');
                  if (window.__nfsu2HoldVault || /load|cloud|załaduj|wczytaj|sync/i.test(title + ' ' + ok)) {
                    try { self.close('ok'); } catch (e1) {
                      try { self.returnValue = 'ok'; document.querySelector('#confirm-ok') && document.querySelector('#confirm-ok').click(); } catch (e2) {}
                    }
                  }
                } catch (e3) {}
              }, 30);
            }
          } catch (e4) {}
          return ret;
        };
      }
    } catch (e) {}

    // Exit modal + volume OSD installed by skin_osd append (UG2 / active Kodi skin)

    window.__nfsu2FreeroamLive = function () {
      try {
        // Radical: splash stays until cloud login AND freeroam canvas — never show lobby/seed UI
        if (window.__nfsu2HoldVault) return false;
        if (window.__nfsu2RequireLogin && !window.__nfsu2LoggedIn) return false;
        var readyCanvas = [...document.querySelectorAll('canvas')].some(function (c) {
          return (c.clientWidth|0) >= 800 && (c.clientHeight|0) >= 450;
        });
        if (!readyCanvas) return false;
        var st = ((document.querySelector('#status') || {}).textContent || '');
        var gameRunning = /gra trwa|playing|in game|roaming|free roam|w grze/i.test(st);
        // Never ForceFade alone — that uncovered the lobby before freeroam
        if (!gameRunning) return false;
        // Latch freeroam — keeps cover until FadeSplash; do NOT clear CoverUntilGame here
        window.__nfsu2RealGame = true;
        try { document.documentElement.classList.add('nfsu2-ingame', 'nfsu2-gameonly'); } catch (e0) {}
        return true;
      } catch (e) { return false; }
    };

    // Soft lobby hide only (overwrites the thin binder above once full install runs)
    window.__nfsu2NukeSiteChrome = function () {
      try {
        ensureCoverCss();
        document.documentElement.classList.add('nfsu2-gameonly');
        if (window.__nfsu2RealGame) document.documentElement.classList.add('nfsu2-ingame');
        document.querySelectorAll(LOBBY_HIDE).forEach(function (el) {
          try {
            if (window.__nfsu2IsGameMenuEl && window.__nfsu2IsGameMenuEl(el)) return;
            el.style.setProperty('display', 'none', 'important');
            el.style.setProperty('visibility', 'hidden', 'important');
            el.style.setProperty('opacity', '0', 'important');
            el.style.setProperty('pointer-events', 'none', 'important');
          } catch (e0) {}
        });
        if (window.__nfsu2RealGame) {
          try { if (window.__nfsu2RevealGameMenus) window.__nfsu2RevealGameMenus(); } catch (eR) {}
          try { if (window.__nfsu2SyncMenuClass) window.__nfsu2SyncMenuClass(); } catch (eS) {}
          try {
            var boX = document.getElementById('nfsu2-blackout');
            var spX = document.getElementById('nfsu2-splash');
            if (boX) boX.remove();
            if (spX) spX.remove();
          } catch (eB) {}
        }
      } catch (e) {}
    };
    // Boot: frequent lobby cover. After freeroam: slow marketing-only re-hide (lobby can SPA back).
    if (!window.__nfsu2NukeLoop) {
      window.__nfsu2NukeLoop = setInterval(function () {
        try {
          if (window.__nfsu2RealGame) {
            try { clearInterval(window.__nfsu2NukeLoop); window.__nfsu2NukeLoop = null; } catch (eS) {}
            if (!window.__nfsu2LobbyGuard) {
              window.__nfsu2LobbyGuard = setInterval(function () {
                try {
                  if (!window.__nfsu2RealGame) return;
                  if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome();
                  if (window.__nfsu2SyncMenuClass) window.__nfsu2SyncMenuClass();
                } catch (eG) {}
              }, 8000);
            }
            return;
          }
          if (window.__nfsu2LoggedIn || window.__nfsu2CoverUntilGame) window.__nfsu2NukeSiteChrome();
        } catch (e) {}
      }, 1800);
    }

    window.__nfsu2FadeSplash = function () {
      try {
        if (window.__nfsu2SplashFading) return;
        if (!window.__nfsu2FreeroamLive()) {
          window.__nfsu2CoverUntilGame = true;
          ensureSplash();
          return;
        }
        // Lobby marketing gone; keep site menus usable; never leave splash/blackout on top
        try { window.__nfsu2NukeSiteChrome(); } catch (e0) {}
        window.__nfsu2SplashFading = true;
        window.__nfsu2RealGame = true;
        window.__nfsu2CoverUntilGame = false;
        document.documentElement.classList.add('nfsu2-ingame', 'nfsu2-gameonly');
        document.documentElement.classList.remove('nfsu2-cover');
        try { if (window.__nfsu2RevealGameMenus) window.__nfsu2RevealGameMenus(); } catch (eR) {}
        try { if (window.__nfsu2CoverTimer) { clearInterval(window.__nfsu2CoverTimer); window.__nfsu2CoverTimer = null; } } catch (e) {}
        try { if (window.__nfsu2NukeLoop) { clearInterval(window.__nfsu2NukeLoop); window.__nfsu2NukeLoop = null; } } catch (e) {}
        try { if (window.__nfsu2BgStart) { clearInterval(window.__nfsu2BgStart); window.__nfsu2BgStart = null; } } catch (e) {}
        try { if (window.__nfsu2EarlyObs) window.__nfsu2EarlyObs.disconnect(); } catch (e) {}
        try { if (window.__nfsu2SplashRAF) cancelAnimationFrame(window.__nfsu2SplashRAF); } catch (e) {}
        // Soft marketing re-hide after freeroam — slow interval (never per-frame)
        if (!window.__nfsu2LobbyGuard) {
          window.__nfsu2LobbyGuard = setInterval(function () {
            try {
              if (!window.__nfsu2RealGame) return;
              if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome();
              if (window.__nfsu2SyncMenuClass) window.__nfsu2SyncMenuClass();
            } catch (eG) {}
          }, 8000);
        }
        var sp = document.getElementById('nfsu2-splash');
        var hud = document.getElementById('nfsu2-hud');
        var bo = document.getElementById('nfsu2-blackout');
        if (hud) try { hud.style.display = 'none'; } catch (e) {}
        // Remove cover immediately once freeroam is live — delayed remove left opaque CSS covering menus
        try { if (bo) bo.remove(); } catch (e) {}
        if (sp) {
          try { sp.classList.add('nfsu2-fade'); } catch (e) {}
          try { sp.remove(); } catch (e) {}
        }
      } catch (e) {}
    };

    window.__nfsu2StopEarlyHide = function () {
      /* Intentionally empty: never drop coverage early. Fade only via __nfsu2FadeSplash after live freeroam. */
    };

    window.__nfsu2Hud = function (msg, kind) {
      try {
        if (kind === 'vol') {
          var m = /mute|wycisz/i.test(String(msg || ''));
          var n = parseInt(String(msg || '').replace(/[^0-9]/g, ''), 10);
          if (window.__nfsu2ShowVolume) window.__nfsu2ShowVolume(isNaN(n) ? 0 : n, m);
          return;
        }
        if (kind === 'ok') {
          // Do NOT fade on HUD ok alone — wait for FreeroamLive gate inside FadeSplash
          try { if (window.__nfsu2FreeroamLive && window.__nfsu2FreeroamLive()) window.__nfsu2FadeSplash(); } catch (e) {}
          return;
        }
        // Keep logo splash as primary loader; soft-update Loading label
        ensureSplash();
        var ld = document.querySelector('#nfsu2-splash .nfsu2-loading');
        if (ld && kind !== 'err') {
          ld.textContent = String(msg || _tr('loading', 'Loading')).slice(0, 80) || _tr('loading', 'Loading');
          return;
        }
        if (kind === 'err') {
          var el = document.getElementById('nfsu2-hud');
          if (!el) {
            el = document.createElement('div');
            el.id = 'nfsu2-hud';
            el.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;pointer-events:none;background:rgba(0,0,0,.72);font-family:system-ui,sans-serif';
            el.innerHTML = '<div style="max-width:560px;margin:24px;padding:28px 32px;border-radius:16px;background:rgba(18,22,34,.94);border:1px solid rgba(255,255,255,.12);color:#f4f6fb;text-align:center"><div id="nfsu2-hud-msg" style="font-size:22px;font-weight:600"></div><div id="nfsu2-hud-back" style="margin-top:12px;opacity:.75"></div></div>';
            var backEl = document.getElementById('nfsu2-hud-back');
            if (backEl) backEl.textContent = _tr('backToKodi', 'Returning to Kodi…');
            (document.body || document.documentElement).appendChild(el);
          }
          el.style.display = 'flex';
          var bodyEl = document.getElementById('nfsu2-hud-msg');
          if (bodyEl) bodyEl.textContent = String(msg || '');
        }
      } catch (e) {}
    };

    var paint = function () {
      try {
        if (window.__nfsu2SplashFading && window.__nfsu2RealGame) return;
        if (window.__nfsu2RealGame) return;
        document.documentElement.classList.add('nfsu2-gameonly', 'nfsu2-cover');
        ensureCoverCss();
        ensureSplash();
        document.documentElement.style.background = '#000';
        document.documentElement.style.overflow = 'hidden';
        document.documentElement.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
        if (document.body) {
          document.body.style.background = '#000';
          document.body.style.overflow = 'hidden';
          document.body.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
        }
        try { if (window.__nfsu2NukeSiteChrome) window.__nfsu2NukeSiteChrome(); } catch (eN) {}
      } catch (e) {}
    };
    paint();
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', paint);
    }
    // No MutationObserver — it caused Chromebook flicker (constant splash thrash)
    // Slow cover check — soft GPU cannot spare a 2.5 Hz paint loop
    if (!window.__nfsu2CoverTimer) {
      window.__nfsu2CoverTimer = setInterval(function () {
        try {
          if (window.__nfsu2RealGame || window.__nfsu2SplashFading) {
            try { clearInterval(window.__nfsu2CoverTimer); window.__nfsu2CoverTimer = null; } catch (eC) {}
            return;
          }
          paint();
          if (window.__nfsu2FreeroamLive && window.__nfsu2FreeroamLive()) {
            try { window.__nfsu2FadeSplash(); } catch (e) {}
          }
        } catch (e) {}
      }, 1600);
    }

    // Gamepad → site menus (lobby OR open freeroam pause/location). Driving uses native pad.
    if (!window.__nfsu2PadBridgeInstalled) {
      window.__nfsu2PadBridgeInstalled = true;
      window.__nfsu2PadMap = window.__nfsu2PadMap || {
        up: 12, down: 13, left: 14, right: 15, confirm: 0, back: 1, start: 9, select: 8
      };
      var padPrev = {};
      var fireKey = function (key, code, keyCode) {
        try {
          var opts = { key: key, code: code, keyCode: keyCode || 0, which: keyCode || 0, bubbles: true, cancelable: true };
          document.dispatchEvent(new KeyboardEvent('keydown', opts));
          document.dispatchEvent(new KeyboardEvent('keyup', opts));
        } catch (e) {}
      };
      var padTick = function () {
        try {
          if (window.__nfsu2ExitRequested) return;
          var pads = navigator.getGamepads ? navigator.getGamepads() : [];
          var map = window.__nfsu2PadMap || {};
          var inGame = !!window.__nfsu2RealGame;
          // Freeroam driving: native pad only. Poll Start at ~8 Hz — never getComputedStyle/RAF.
          var menuOpen = !!(window.__nfsu2MenuOpenLatched);
          if (!inGame) {
            try { if (window.__nfsu2SyncMenuClass) window.__nfsu2SyncMenuClass(); } catch (eM) {}
            menuOpen = false;
          } else if (menuOpen) {
            try { if (window.__nfsu2SyncMenuClass) window.__nfsu2SyncMenuClass(); } catch (eM2) {}
          }
          var bridge = !inGame || menuOpen;
          for (var i = 0; i < pads.length; i++) {
            var gp = pads[i];
            if (!gp) continue;
            window.__nfsu2PadDetected = gp.id || ('pad-' + i);
            var btns = gp.buttons || [];
            var axes = gp.axes || [];
            var pressed = function (idx) {
              var b = btns[idx];
              return !!(b && (b.pressed || (typeof b.value === 'number' && b.value > 0.5)));
            };
            var edge = function (name, on) {
              var k = i + ':' + name;
              if (on && !padPrev[k]) {
                padPrev[k] = true;
                return true;
              }
              if (!on) padPrev[k] = false;
              return false;
            };
            // Always watch Start so UG2 exit modal works while driving
            if (edge('start', pressed(map.start))) {
              if (menuOpen) fireKey('Escape', 'Escape', 27);
              else {
                try { if (window.__nfsu2ShowExitModal) window.__nfsu2ShowExitModal(); } catch (e2) {}
              }
            }
            if (!bridge) continue;
            var axX = axes[0] || 0, axY = axes[1] || 0;
            if (edge('up', pressed(map.up) || axY < -0.55)) fireKey('ArrowUp', 'ArrowUp', 38);
            if (edge('down', pressed(map.down) || axY > 0.55)) fireKey('ArrowDown', 'ArrowDown', 40);
            if (edge('left', pressed(map.left) || axX < -0.55)) fireKey('ArrowLeft', 'ArrowLeft', 37);
            if (edge('right', pressed(map.right) || axX > 0.55)) fireKey('ArrowRight', 'ArrowRight', 39);
            if (edge('ok', pressed(map.confirm))) fireKey('Enter', 'Enter', 13);
            if (edge('back', pressed(map.back))) fireKey('Escape', 'Escape', 27);
          }
        } catch (e) {}
      };
      // Lobby: RAF for snappy menus. Freeroam: 8 Hz timer (no per-frame DOM).
      var padSchedule = function () {
        try {
          if (window.__nfsu2ExitRequested) return;
          padTick();
          if (window.__nfsu2RealGame && !window.__nfsu2MenuOpenLatched) {
            window.__nfsu2PadRAF = null;
            if (!window.__nfsu2PadTimer) {
              window.__nfsu2PadTimer = setInterval(function () {
                try {
                  if (window.__nfsu2ExitRequested) {
                    try { clearInterval(window.__nfsu2PadTimer); } catch (eC) {}
                    window.__nfsu2PadTimer = null;
                    return;
                  }
                  if (!window.__nfsu2RealGame || window.__nfsu2MenuOpenLatched) {
                    try { clearInterval(window.__nfsu2PadTimer); } catch (eC2) {}
                    window.__nfsu2PadTimer = null;
                    try { window.__nfsu2PadRAF = requestAnimationFrame(padSchedule); } catch (eR) {}
                    return;
                  }
                  // Latch menu open ~8 Hz without getComputedStyle every frame
                  try {
                    window.__nfsu2MenuOpenLatched = !!(window.__nfsu2GameMenuOpen && window.__nfsu2GameMenuOpen());
                  } catch (eL) { window.__nfsu2MenuOpenLatched = false; }
                  padTick();
                } catch (eT) {}
              }, 125);
            }
            return;
          }
          try { window.__nfsu2PadRAF = requestAnimationFrame(padSchedule); } catch (e3) {}
        } catch (eS) {}
      };
      try { window.__nfsu2PadRAF = requestAnimationFrame(padSchedule); } catch (e) {}
      window.addEventListener('gamepadconnected', function (ev) {
        try { window.__nfsu2PadDetected = (ev.gamepad && ev.gamepad.id) || 'connected'; } catch (e) {}
      });
    }
  } catch (e) {}
})();
"""
    return _prepaint_cover_js() + "\n" + core + "\n" + overlay


def _webgpu_compat_shim_js() -> str:
    """
    Wrap navigator.gpu.requestAdapter so nfsu2.xyz (core-only calls) can still
    obtain Dawn OpenGLES Compatibility adapters on Intel HD / ANGLE.
    Prefer non-soft adapters; never silently keep SwiftShader when compat HW exists.
    """
    return r"""
(function () {
  try {
    if (!navigator.gpu || navigator.gpu.__nfsu2CompatShim) return;
    var orig = navigator.gpu.requestAdapter.bind(navigator.gpu);
    var softBlob = function (a) {
      try {
        var info = a && a.info;
        var s = JSON.stringify(info || {}).toLowerCase();
        return /swiftshader|llvmpipe|lavapipe|softpipe|microsoft basic/.test(s);
      } catch (e) { return false; }
    };
    navigator.gpu.requestAdapter = async function (options) {
      var base = Object.assign({}, options || {});
      var tryOne = async function (o) {
        try { return await orig(o); } catch (e) { return null; }
      };
      var a = await tryOne(base);
      if (a && !softBlob(a)) return a;
      var compatOpts = [
        Object.assign({}, base, { featureLevel: 'compatibility' }),
        Object.assign({}, base, { compatibilityMode: true }),
        { featureLevel: 'compatibility', powerPreference: 'high-performance' },
        { compatibilityMode: true, powerPreference: 'high-performance' },
      ];
      for (var i = 0; i < compatOpts.length; i++) {
        var c = await tryOne(compatOpts[i]);
        if (c && !softBlob(c)) return c;
        if (!a && c) a = c;
      }
      return a;
    };
    navigator.gpu.__nfsu2CompatShim = true;
  } catch (e) {}
})();
"""


def _seed_bootstrap_js(cloud_seed: str) -> str:
    """Run on every new document BEFORE site JS — exact seed (hyphens kept) in localStorage."""
    seed = (cloud_seed or "").strip()
    if not seed:
        return "void 0;"
    return f"""
(function(){{
  try {{
    var exact = {json.dumps(seed)};
    window.__nfsu2CloudSeed = exact;
    var keys = ['nfsu2-cloud-seed','nfsu2_cloud_seed','cloud-seed','cloud_seed',
      'cloud-passphrase','cloud_passphrase','passphrase','seed','nfsu2-seed',
      'u2r-cloud-seed','u2r-passphrase','vault-seed','vault_seed'];
    keys.forEach(function(k){{
      try {{ localStorage.setItem(k, exact); sessionStorage.setItem(k, exact); }} catch(e){{}}
    }});
    window.__nfsu2SeedPreloaded = true;
  }} catch(e){{}}
}})();
"""


def _ini_bootstrap_js(ini_text: str) -> str:
    """Write settings.ini into OPFS /save before site Fs.load when possible."""
    text = ini_text or ""
    # Force lowercase language in bootstrap too
    text = re.sub(
        r"(?im)^(\s*language\s*=\s*)(\S+)",
        lambda m: m.group(1) + m.group(2).lower(),
        text,
    )
    if text and not text.endswith("\n"):
        text += "\n"
    return f"""
(function(){{
  try {{
    var text = {json.dumps(text)};
    window.__nfsu2IniText = text;
    if (!text) return;
    var go = async function(){{
      try {{
        var root = await navigator.storage.getDirectory();
        var save = await root.getDirectoryHandle('save', {{ create: true }});
        var fh = await save.getFileHandle('settings.ini', {{ create: true }});
        var w = await fh.createWritable();
        await w.write(text);
        await w.close();
        window.__nfsu2OpfsIniWritten = true;
      }} catch(e) {{
        window.__nfsu2OpfsIniErr = String(e && e.message || e);
      }}
    }};
    go();
  }} catch(e){{}}
}})();
"""


def _install_prepaint_scripts(session: CDPSession, ini_text: str, cloud_seed: str) -> None:
    """Register splash + OPFS ini + seed so every new document is covered before site JS."""
    try:
        session.call(
            "Emulation.setDefaultBackgroundColorOverride",
            {"color": {"r": 0, "g": 0, "b": 0, "a": 1}},
            timeout=2.0,
        )
    except Exception:
        pass
    for src in (
        _prepaint_cover_js(),
        _webgpu_compat_shim_js(),
        _early_hide_js(),
        _ini_bootstrap_js(ini_text),
        _seed_bootstrap_js(cloud_seed) if (cloud_seed or "").strip() else None,
    ):
        if not src:
            continue
        try:
            session.call(
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": src},
                timeout=5.0,
            )
        except Exception:
            pass
    try:
        session.evaluate(
            _webgpu_compat_shim_js() + _early_hide_js() + "; 'ok'",
            await_promise=False,
            timeout=3.0,
        )
    except Exception:
        pass


def _navigate_under_blackout(
    port: int,
    target: str,
    ini_text: str,
    cloud_seed: str,
    timeout: float,
) -> CDPSession:
    """
    Prefer browser Target.setAutoAttach + waitForDebuggerOnStart so lobby never paints
    before our splash/OPFS scripts run. Fall back to page-target reconnect hammer.
    """
    session = CDPSession(port=port)
    attached = False

    # --- Path A: browser-level pause-on-attach ---
    try:
        xbmc.log("[nfsu2] CDP blackout path A (browser auto-attach)", xbmc.LOGINFO)
        close_stray_browser_targets(port)
        session.connect_browser(timeout=min(12.0, timeout))
        session.call("Target.setDiscoverTargets", {"discover": True}, timeout=5.0)
        # waitForDebuggerOnStart=False: pausing without a reliable resume hung inject for minutes.
        # Pre-paint coverage comes from addScriptToEvaluateOnNewDocument + splash CSS instead.
        session.call(
            "Target.setAutoAttach",
            {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True},
            timeout=5.0,
        )
        infos = session.call("Target.getTargets", timeout=5.0) or {}
        page_id = None
        for info in infos.get("targetInfos") or []:
            if info.get("type") != "page":
                continue
            url = (info.get("url") or "").lower()
            title = (info.get("title") or "").lower()
            if _is_stray_browser_url(url, title):
                continue
            page_id = info.get("targetId")
            if "nfsu2-boot" in url or url.startswith("file:") or "nfsu2" in url or url.startswith("about:"):
                break
        if page_id:
            try:
                session.call(
                    "Target.attachToTarget",
                    {"targetId": page_id, "flatten": True},
                    timeout=5.0,
                )
            except Exception:
                pass
            # Wait briefly for flattened attach event
        try:
            ev = session.wait_for_event("Target.attachedToTarget", timeout=4.0)
            sid = (ev.get("params") or {}).get("sessionId")
            if sid:
                session.session_id = sid
        except Exception:
            # Maybe already attached via autoAttach — peek events
            for ev in list(session._events):
                if ev.get("method") == "Target.attachedToTarget":
                    sid = (ev.get("params") or {}).get("sessionId")
                    if sid:
                        session.session_id = sid
                        break

        if session.session_id:
            try:
                session.call("Runtime.enable", timeout=3.0)
                session.call("Page.enable", timeout=3.0)
            except Exception:
                pass
            _install_prepaint_scripts(session, ini_text, cloud_seed)
            xbmc.log(f"[nfsu2] CDP browser-navigate → {target}", xbmc.LOGINFO)
            session.call("Page.navigate", {"url": target}, timeout=20.0)
            # New document may arrive as another attach
            deadline = time.time() + 6.0
            while time.time() < deadline:
                for ev in list(session._events):
                    if ev.get("method") == "Target.attachedToTarget":
                        sid = (ev.get("params") or {}).get("sessionId")
                        waiting = (ev.get("params") or {}).get("waitingForDebugger")
                        if sid:
                            session.session_id = sid
                            try:
                                session.call("Runtime.enable", timeout=2.0)
                                session.call("Page.enable", timeout=2.0)
                            except Exception:
                                pass
                            _install_prepaint_scripts(session, ini_text, cloud_seed)
                            if waiting:
                                try:
                                    session.call("Runtime.runIfWaitingForDebugger", timeout=3.0)
                                except Exception:
                                    pass
                try:
                    session.evaluate(_early_hide_js() + "; 'ok'", await_promise=False, timeout=2.0)
                    host = session.evaluate(
                        "(location.hostname||'') + '|' + !!document.getElementById('nfsu2-splash')",
                        await_promise=False,
                        timeout=2.0,
                    )
                    if isinstance(host, str) and "nfsu2" in host:
                        attached = True
                        try:
                            session.call("Runtime.runIfWaitingForDebugger", timeout=2.0)
                        except Exception:
                            pass
                        if "true" in host:
                            break
                except Exception:
                    pass
                # Drain more events
                try:
                    session.wait_for_event("Target.attachedToTarget", timeout=0.35)
                except Exception:
                    time.sleep(0.05)
            if attached:
                xbmc.log("[nfsu2] CDP attached under blackout (browser auto-attach)", xbmc.LOGINFO)
                return session
            # Cap path A — do not burn the CDP budget if splash attach is slow
            xbmc.log("[nfsu2] CDP path A incomplete — falling back to page target", xbmc.LOGINFO)
    except Exception as exc:
        xbmc.log(f"[nfsu2] CDP browser-attach path: {exc}", xbmc.LOGWARNING)

    # --- Path B: classic page target + tight reconnect hammer ---
    xbmc.log("[nfsu2] CDP blackout path B (page target)", xbmc.LOGINFO)
    try:
        session.close()
    except Exception:
        pass
    session = CDPSession(port=port)
    close_stray_browser_targets(port)
    session.connect(timeout=min(25.0, timeout))
    try:
        session.call("Runtime.enable", timeout=5.0)
        session.call("Page.enable", timeout=5.0)
    except Exception:
        pass
    _install_prepaint_scripts(session, ini_text, cloud_seed)
    xbmc.log(f"[nfsu2] CDP navigate (under blackout) → {target}", xbmc.LOGINFO)
    try:
        session.call("Page.navigate", {"url": target}, timeout=30.0)
    except Exception as nav_exc:
        xbmc.log(f"[nfsu2] Page.navigate: {nav_exc}", xbmc.LOGWARNING)
        try:
            session.evaluate(f"location.href = {json.dumps(target)}", await_promise=False, timeout=5.0)
        except Exception:
            pass

    # Keep session if alive; hammer early-hide without waiting for full reconnect cycle
    alive = False
    for _ in range(40):
        try:
            session.evaluate(_early_hide_js() + "; 'ok'", await_promise=False, timeout=1.5)
            ready = session.evaluate(
                "document.readyState + '|' + (location.hostname||'') + '|' + !!document.getElementById('nfsu2-splash')",
                await_promise=False,
                timeout=1.5,
            )
            if isinstance(ready, str) and "nfsu2" in ready:
                alive = True
                if "true" in ready or "complete" in ready or "interactive" in ready:
                    break
        except Exception:
            break
        time.sleep(0.05)

    if not alive:
        try:
            session.close()
        except Exception:
            pass
        for _ in range(60):
            close_stray_browser_targets(port)
            try:
                session.connect(timeout=4.0)
                session.call("Runtime.enable", timeout=2.0)
                session.call("Page.enable", timeout=2.0)
                _install_prepaint_scripts(session, ini_text, cloud_seed)
                session.evaluate(_early_hide_js() + "; 'ok'", await_promise=False, timeout=2.0)
                if (cloud_seed or "").strip():
                    try:
                        session.evaluate(
                            _seed_bootstrap_js(cloud_seed) + "; 'seed-ok'",
                            await_promise=False,
                            timeout=2.0,
                        )
                    except Exception:
                        pass
                try:
                    session.evaluate(
                        _ini_bootstrap_js(ini_text) + "; 'ini-ok'",
                        await_promise=False,
                        timeout=2.0,
                    )
                except Exception:
                    pass
                ready = session.evaluate(
                    "document.readyState + '|' + (location.hostname||'') + '|' + !!document.getElementById('nfsu2-splash')",
                    await_promise=False,
                    timeout=2.0,
                )
                if isinstance(ready, str) and "nfsu2" in ready:
                    attached = True
                    if "true" in ready or "complete" in ready or "interactive" in ready:
                        break
            except Exception:
                try:
                    session.close()
                except Exception:
                    pass
            time.sleep(0.08)
        if not attached:
            session.connect(timeout=max(30.0, timeout))
            try:
                session.evaluate(_early_hide_js() + "; 'ok'", await_promise=False, timeout=3.0)
            except Exception:
                pass
    return session


def _force_cursor_scrollbar_hide_js() -> str:
    """Sticky CSS + inline styles — hide cursor and all scrollbars for any port."""
    return """(() => {
      try {
        var cs = document.getElementById('nfsu2-cursor-hide');
        if (!cs) {
          cs = document.createElement('style');
          cs.id = 'nfsu2-cursor-hide';
          (document.documentElement || document.head || document.body).appendChild(cs);
        }
        cs.setAttribute('data-ver', '1.8.4');
        cs.textContent = [
          'html,body{overflow:hidden!important;scrollbar-width:none!important;',
          '-ms-overflow-style:none!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}',
          'html::-webkit-scrollbar,body::-webkit-scrollbar,*::-webkit-scrollbar{',
          'display:none!important;width:0!important;height:0!important;}',
          'html,body,*,*::before,*::after{cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}',
          '*{scrollbar-width:none!important;-ms-overflow-style:none!important;}'
        ].join('');
        try { document.documentElement.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0'; } catch (e0) {}
        try { document.documentElement.style.overflow = 'hidden'; } catch (e1) {}
        try {
          if (document.body) {
            document.body.style.cursor = 'url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0';
            document.body.style.overflow = 'hidden';
          }
        } catch (e2) {}
        // Re-pin after the site paints. `cursor:none` is a null Wayland
        // surface and cage draws left_ptr; a 1px image is a real surface.
        if (!window.__nfsu2CursorLock) {
          window.__nfsu2CursorLock = setInterval(function () {
            try {
              var blank = 'url("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==") 0 0';
              var node = document.getElementById('nfsu2-cursor-hide');
              var parent = document.head || document.documentElement;
              if (node && parent) parent.appendChild(node);
              document.documentElement.style.setProperty('cursor', blank, 'important');
              if (document.body) document.body.style.setProperty('cursor', blank, 'important');
            } catch (eL) {}
          }, 400);
        }
        return 'cursor-hide-ok';
      } catch (e) { return 'cursor-hide-fail'; }
    })()"""


def navigate_kiosk_session(
    port: int,
    navigate_url: str = "",
    timeout: float = 70.0,
) -> str:
    """
    Generic-port path: boot blank → CDP navigate → force hide cursor/scrollbars.
    No settings.ini inject, no lobby hide, no auto-Play (nfsmwo and future ports).
    """
    session = CDPSession(port=port)
    try:
        close_stray_browser_targets(port)
        target = (navigate_url or "").strip()
        if (
            not target
            or target.startswith("about:")
            or target.startswith("file:")
            or "nfsu2-boot" in target
        ):
            try:
                from . import ports

                target = ports.launch_url()
            except Exception:
                target = "https://web.nfsmwo.com/"

        # Wait until Chrome CDP is up (boot blank HTML already painted).
        deadline_connect = time.time() + min(25.0, timeout)
        last_err = ""
        while time.time() < deadline_connect:
            try:
                session.connect(timeout=4.0)
                last_err = ""
                break
            except Exception as exc:
                last_err = str(exc)
                time.sleep(0.25)
        if last_err and not getattr(session, "ws", None):
            return f"navigate-fail:cdp-connect:{last_err}"
        try:
            session.call("Page.enable", timeout=3.0)
            session.call("Runtime.enable", timeout=3.0)
        except Exception:
            pass
        dismiss_chrome_noise(session)
        try:
            session.evaluate(_force_cursor_scrollbar_hide_js(), await_promise=False, timeout=3.0)
        except Exception:
            pass
        try:
            session.call("Page.navigate", {"url": target}, timeout=10.0)
        except Exception as nav_exc:
            xbmc.log(f"[nfsu2] kiosk navigate: {nav_exc}", xbmc.LOGWARNING)
            try:
                session.evaluate(
                    f"location.href = {json.dumps(target)}",
                    await_promise=False,
                    timeout=5.0,
                )
            except Exception:
                return f"navigate-fail:{nav_exc}"
        deadline = time.time() + max(8.0, min(timeout, 40.0))
        while time.time() < deadline:
            try:
                dismiss_chrome_noise(session)
                session.evaluate(
                    _force_cursor_scrollbar_hide_js(), await_promise=False, timeout=2.0
                )
                loc = session.evaluate(
                    "(location.href||'') + '|' + document.readyState",
                    await_promise=False,
                    timeout=2.0,
                )
                if isinstance(loc, str) and "complete" in loc and "nfsu2-boot" not in loc:
                    break
            except Exception:
                pass
            time.sleep(0.35)
        try:
            session.evaluate(_force_cursor_scrollbar_hide_js(), await_promise=False, timeout=2.0)
        except Exception:
            pass
        return f"kiosk-ready|navigated|{target}"
    except Exception as exc:
        xbmc.log(f"[nfsu2] navigate_kiosk_session: {exc}", xbmc.LOGERROR)
        return f"kiosk-fail:{exc}"
    finally:
        try:
            session.close()
        except Exception:
            pass


def inject_settings_and_play(
    port: int,
    ini_text: str,
    timeout: float = 90.0,
    auto_play: bool = True,
    cloud_seed: str = "",
    navigate_url: str = "",
) -> str:
    """
    Boot path: Chrome starts on local black HTML (--app=file://…/nfsu2-boot.html).
    Install pre-paint hide, navigate to nfsu2 under blackout, auto-Play.
    User never sees Google UI or marketing landing — only black then game canvas.
    """
    session = CDPSession(port=port)
    try:
        close_stray_browser_targets(port)

        target = (navigate_url or "").strip()
        if (
            not target
            or target.startswith("about:")
            or target.startswith("file:")
            or "nfsu2-boot" in target
        ):
            try:
                from . import ports

                target = ports.launch_url()
            except Exception:
                target = "https://nfsu2.xyz/#play"
        # Only force #play for SPA-style ug2 hosts — never rewrite generic ports.
        try:
            from . import ports

            _port = ports.get_port()
            force_hash = bool(_port.hash_sections)
        except Exception:
            force_hash = "nfsu2.xyz" in target.lower()
        if force_hash and "#" not in target:
            target = target.rstrip("/") + "/#play"

        fixed = ini_text or ""
        if not re.search(r"^\s*sound\s*=\s*on\b", fixed, re.I | re.M):
            fixed = re.sub(r"^\s*sound\s*=\s*\S+", "sound = on", fixed, flags=re.I | re.M)
            if not re.search(r"^\s*sound\s*=", fixed, re.I | re.M):
                fixed = fixed.rstrip() + "\nsound = on\n"
        fixed = re.sub(
            r"(?im)^(\s*language\s*=\s*)(\S+)",
            lambda m: m.group(1) + m.group(2).lower(),
            fixed,
        )
        # Soft / Intel HD: cap fps + resolution from autodetected quality profile.
        try:
            from . import runtime as runtime_mod

            need_scale = False
            intel_hd = False
            try:
                host_prof = runtime_mod.detect_host_profile()
                intel_hd = host_prof.name in ("intel_hd", "libreelec_intel_hd") or (
                    host_prof.quality_class == "intel_hd"
                )
                need_scale = (
                    runtime_mod.is_chromebook()
                    or runtime_mod.needs_software_gpu()
                    or intel_hd
                )
            except Exception:
                need_scale = runtime_mod.is_chromebook() or runtime_mod.needs_software_gpu()
                intel_hd = False
            if need_scale:
                try:
                    from . import quality as quality_mod

                    _prof, applied = quality_mod.ensure_before_launch()
                    soft_fps = applied.get("fps") or (ADDON.getSetting("fps_pref") or "24").strip() or "24"
                    soft_res = applied.get("resolution") or (
                        ADDON.getSetting("soft_render_scale") or ("1280x720" if intel_hd else "960x540")
                    ).strip() or ("1280x720" if intel_hd else "960x540")
                except Exception:
                    soft_fps = (ADDON.getSetting("fps_pref") or ("30" if intel_hd else "24")).strip() or (
                        "30" if intel_hd else "24"
                    )
                    soft_res = (ADDON.getSetting("soft_render_scale") or ("1280x720" if intel_hd else "960x540")).strip() or (
                        "1280x720" if intel_hd else "960x540"
                    )
                    applied = {}
                if soft_fps.lower() in ("auto", "120", "240", "uncapped", "60", "off", "native", "max", "game"):
                    if intel_hd:
                        soft_fps = "30"
                    else:
                        soft_fps = "20" if soft_res.startswith("800") else "24"
                if soft_fps not in ("20", "24", "30"):
                    soft_fps = "30" if intel_hd else "24"
                if re.search(r"(?im)^\s*fps\s*=", fixed):
                    fixed = re.sub(r"(?im)^\s*fps\s*=\s*\S+", f"fps = {soft_fps}", fixed)
                else:
                    fixed = fixed.rstrip() + f"\nfps = {soft_fps}\n"
                if soft_res.lower() in ("800x450", "960x540", "1024x576", "1280x720"):
                    if re.search(r"(?im)^\s*resolution\s*=", fixed):
                        fixed = re.sub(
                            r"(?im)^\s*resolution\s*=\s*\S+",
                            f"resolution = {soft_res}",
                            fixed,
                        )
                    else:
                        fixed = fixed.rstrip() + f"\nresolution = {soft_res}\n"
                    if re.search(r"(?im)^\s*native_resolution\s*=", fixed):
                        fixed = re.sub(
                            r"(?im)^\s*native_resolution\s*=\s*\S+",
                            "native_resolution = off",
                            fixed,
                        )
                    else:
                        fixed = fixed.rstrip() + "\nnative_resolution = off\n"
                # Merge remaining quality keys into fixed ini for CDP overlay
                for qk, qv in (applied or {}).items():
                    if qk in ("fps", "resolution"):
                        continue
                    if re.search(rf"(?im)^\s*{re.escape(qk)}\s*=", fixed):
                        fixed = re.sub(
                            rf"(?im)^\s*{re.escape(qk)}\s*=\s*\S+",
                            f"{qk} = {qv}",
                            fixed,
                        )
                    else:
                        fixed = fixed.rstrip() + f"\n{qk} = {qv}\n"
                if not re.search(r"(?im)^\s*snow\s*=", fixed):
                    fixed = fixed.rstrip() + "\nsnow = off\n"
                xbmc.log(
                    f"[nfsu2] scaled GPU path intel_hd={intel_hd} fps={soft_fps} "
                    f"resolution={soft_res} keys={list((applied or {}).keys())}",
                    xbmc.LOGINFO,
                )
        except Exception:
            pass

        if (cloud_seed or "").strip():
            xbmc.log(
                f"[nfsu2] CDP pre-seed words={len((cloud_seed or '').split())}",
                xbmc.LOGINFO,
            )

        session = _navigate_under_blackout(port, target, fixed, cloud_seed or "", timeout)

        # Intel HD last resort: lock CDP viewport to 1280×720 (matches window + ini).
        try:
            from . import runtime as runtime_mod

            _hp = runtime_mod.detect_host_profile()
            if _hp.name in ("intel_hd", "libreelec_intel_hd") or _hp.quality_class == "intel_hd":
                scale = (_hp.render_scale or "1280x720").lower()
                wh = {"1280x720": (1280, 720), "1024x576": (1024, 576), "960x540": (960, 540)}.get(
                    scale, (1280, 720)
                )
                try:
                    session.call(
                        "Emulation.setDeviceMetricsOverride",
                        {
                            "width": wh[0],
                            "height": wh[1],
                            "deviceScaleFactor": 1,
                            "mobile": False,
                        },
                        timeout=3.0,
                    )
                    xbmc.log(
                        f"[nfsu2] CDP device metrics {wh[0]}x{wh[1]} (intel_hd)",
                        xbmc.LOGINFO,
                    )
                except Exception as mex:
                    xbmc.log(f"[nfsu2] CDP device metrics skipped: {mex}", xbmc.LOGDEBUG)
        except Exception:
            pass

        dismiss_chrome_noise(session)
        kodi_vol = {"pct": 100, "muted": False}
        try:
            from . import audio as audio_mod

            pct, muted = audio_mod.read_kodi_volume()
            kodi_vol = {"pct": int(pct), "muted": bool(muted)}
        except Exception:
            pass
        # Log keys we are about to push
        try:
            keys = []
            for line in fixed.splitlines():
                m = re.match(r"^\s*([a-z0-9_]+)\s*=\s*(.+?)\s*$", line, re.I)
                if m and m.group(1).lower() in (
                    "language",
                    "movies",
                    "sound",
                    "fps",
                    "roam",
                    "online",
                    "gamepad",
                    "autosave",
                    "seed_registry",
                ):
                    keys.append(f"{m.group(1).lower()}={m.group(2)}")
            xbmc.log(f"[nfsu2] CDP inject keys: {', '.join(keys)}", xbmc.LOGINFO)
        except Exception:
            pass
        expr = (
            f"({_INJECT_JS})({json.dumps(fixed)}, "
            f"{json.dumps(bool(auto_play))}, {json.dumps(cloud_seed or '')}, "
            f"{json.dumps(kodi_vol)})"
        )
        xbmc.log(f"[nfsu2] CDP inject auto_play={auto_play} seed={bool(cloud_seed)}", xbmc.LOGINFO)
        # Cap bootstrap so Chromebook hang cannot freeze forever
        boot_eval_t = max(35.0, min(float(timeout), 90.0))
        try:
            value = _safe_evaluate(
                session,
                port,
                expr,
                await_promise=True,
                timeout=boot_eval_t,
                retries=3 if boot_eval_t < 70 else 5,
            )
        except Exception as exc:
            # Bootstrap may have landed before WS died — continue polling
            xbmc.log(f"[nfsu2] CDP bootstrap soft-fail: {exc}", xbmc.LOGWARNING)
            value = f"bootstrap-soft-fail:{exc}"
            try:
                _rebind_session(session, port, timeout=8.0)
            except Exception:
                pass
        try:
            xbmc.log(f"[nfsu2] CDP inject result: {str(value)[:800]}", xbmc.LOGINFO)
            if isinstance(value, str) and "readback:" in value:
                rb = value.split("readback:", 1)[1].split("|", 1)[0]
                xbmc.log(f"[nfsu2] CDP settings readback: {rb}", xbmc.LOGINFO)
        except Exception:
            pass

        probe: Any = None
        # Short probe window on soft/Chromebook hosts
        probe_budget = 45.0 if timeout <= 60 else (75.0 if auto_play else 5.0)
        deadline = time.time() + (probe_budget if auto_play else 5.0)
        recover_every = 8
        cover_every = 4
        cover_sleep = 1.2
        try:
            from . import runtime as runtime_mod

            _hp2 = runtime_mod.detect_host_profile()
            if _hp2.name in ("intel_hd", "libreelec_intel_hd") or _hp2.quality_class == "intel_hd":
                # Cut CDP/overlay cost on weak Intel HD during freeroam boot.
                cover_every = 8
                cover_sleep = 1.8
                recover_every = 12
        except Exception:
            pass
        tick = 0
        while time.time() < deadline:
            tick += 1
            try:
                probe = session.evaluate(_GAME_PROBE_JS, await_promise=False, timeout=5.0)
            except Exception as exc:
                xbmc.log(f"[nfsu2] CDP probe reconnect: {exc}", xbmc.LOGWARNING)
                try:
                    _rebind_session(session, port, timeout=10.0)
                except Exception:
                    time.sleep(0.6)
                    continue
                try:
                    probe = session.evaluate(_GAME_PROBE_JS, await_promise=False, timeout=5.0)
                except Exception:
                    time.sleep(0.6)
                    continue
            # Light cover only — full _early_hide_js every tick remounts CSS and
            # stalls the renderer on desktop Intel while freeroam loads.
            if tick == 1 or tick % cover_every == 0:
                try:
                    session.evaluate(
                        "try{if(window.__nfsu2NukeSiteChrome)window.__nfsu2NukeSiteChrome();"
                        "document.documentElement.classList.add('nfsu2-gameonly','nfsu2-cover');"
                        "}catch(e){};'cover'",
                        await_promise=False,
                        timeout=1.0,
                    )
                except Exception:
                    pass
            if isinstance(probe, dict):
                host = str(probe.get("host") or "")
                if "nfsu2" not in host:
                    time.sleep(0.5)
                    continue
                covering = probe.get("splashCovering") or probe.get("splash")
                if not covering and not (probe.get("in-game") or probe.get("canvas")):
                    if tick % max(6, cover_every) == 0:
                        xbmc.log("[nfsu2] CDP cover missing — re-inject splash", xbmc.LOGWARNING)
                        try:
                            session.evaluate(
                                _early_hide_js() + "; 'cover-full'",
                                await_promise=False,
                                timeout=2.0,
                            )
                        except Exception:
                            pass
                if probe.get("in-game") or probe.get("canvas"):
                    break
                status = str(probe.get("status") or "")
                if tick % recover_every == 0 or re.search(
                    r"did not start|not ready|waiting|offline|cloud", status, re.I
                ):
                    try:
                        _safe_evaluate(
                            session,
                            port,
                            _RECOVER_JS,
                            await_promise=True,
                            timeout=20.0,
                            retries=2,
                        )
                    except Exception as rexc:
                        xbmc.log(f"[nfsu2] CDP recover: {rexc}", xbmc.LOGWARNING)
            time.sleep(cover_sleep)

        # Final probe + optional fail HUD
        try:
            if probe is None:
                probe = _safe_evaluate(
                    session, port, _GAME_PROBE_JS, await_promise=False, timeout=5.0, retries=3
                )
        except Exception as exc:
            xbmc.log(f"[nfsu2] CDP final probe failed: {exc}", xbmc.LOGWARNING)
            probe = None

        good = isinstance(probe, dict) and (probe.get("in-game") or probe.get("canvas"))
        gpu_blocked = False
        try:
            blob = " ".join(
                str(x)
                for x in (
                    value,
                    (probe or {}).get("status") if isinstance(probe, dict) else "",
                    (probe or {}).get("siteErr") if isinstance(probe, dict) else "",
                )
            )
            gpu_blocked = bool(
                re.search(
                    r"gpu-adapter-fail|not ready|graphics\s*\(?webgpu\)?|gpu-adapter|vulkan driver",
                    blob,
                    re.I,
                )
            )
        except Exception:
            gpu_blocked = "gpu-adapter-fail" in str(value)
        if not good and auto_play:
            site_err = ""
            if isinstance(probe, dict):
                site_err = str(probe.get("siteErr") or probe.get("status") or "")
            if gpu_blocked or re.search(
                r"not ready|graphics|gpu-adapter|vulkan", site_err, re.I
            ):
                pack = _overlay_i18n()
                err_msg = pack.get("webgpuSwift") or (
                    "WebGPU / Graphics unavailable — this device needs SwiftShader. "
                    "Set Desktop ANGLE=swiftshader and update the runtime."
                )
            else:
                pack = _overlay_i18n()
                err_msg = site_err or pack.get("gameFailed") or "The game did not start"
            try:
                # Keep cover; do not flash lobby Graphics list
                _safe_evaluate(
                    session,
                    port,
                    "(function(){ try { if (window.__nfsu2Hud) window.__nfsu2Hud("
                    + json.dumps(err_msg)
                    + ", 'err'); "
                    "document.documentElement.classList.add('nfsu2-gameonly'); "
                    "var p=document.querySelector('#problems'); if(p) p.style.display='none'; "
                    "} catch(e) {} return 'hud'; })()",
                    await_promise=False,
                    timeout=5.0,
                    retries=2,
                )
                time.sleep(2.5)
            except Exception:
                pass
            value = f"{value}|site-err:{err_msg[:220]}|fail-no-game-canvas|no-canvas"
            if gpu_blocked:
                value += "|gpu-adapter-fail"

        xbmc.log(f"[nfsu2] CDP game probe: {probe}", xbmc.LOGINFO)
        markers = []
        try:
            if isinstance(probe, dict):
                if probe.get("gameonly"):
                    markers.append("gameonly")
                if probe.get("shellHidden"):
                    markers.append("shellHidden")
                if probe.get("loggedIn"):
                    markers.append("loggedIn")
                if probe.get("splashCovering"):
                    markers.append("splashCovering")
                if probe.get("in-game") or probe.get("canvas"):
                    markers.append("in-game")
                if good:
                    markers.append("Playing")
        except Exception:
            pass
        tag = ("|" + "|".join(markers)) if markers else ""
        value = f"{value}|probe:{probe}{tag}"
        return str(value)
    finally:
        session.close()


def poll_exit_requested(port: int, timeout: float = 2.0) -> bool:
    """True when game-only mode asked to tear down the browser (Quit / left canvas)."""
    session = CDPSession(port=port)
    try:
        session.connect(timeout=timeout)
        val = session.evaluate(
            "!!(window.__nfsu2ExitRequested) || document.title === 'nfsu2-exit'",
            await_promise=False,
            timeout=2.0,
        )
        return bool(val)
    except Exception:
        return False
    finally:
        session.close()
