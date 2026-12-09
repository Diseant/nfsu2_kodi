# -*- coding: utf-8 -*-
"""
Plugin overlays for Chrome session:
  - Volume OSD: small top-right % + bar. Optional active-skin icons if extract works.
  - Exit modal: Underground frosted / lime italic / pills.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.util
import json
import os
import re
import struct
import zlib
from typing import Dict, List, Optional

import xbmc
import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()

_VOL_ICONS = (
    "dialogs/volume/mute.png",
    "dialogs/volume/volume.png",
    "dialogs/volume/volume1.png",
    "dialogs/volume/volume2.png",
)


def _log(msg: str) -> None:
    xbmc.log(f"[nfsu2-skin-osd] {msg}", xbmc.LOGINFO)


def active_skin_id() -> str:
    try:
        return (xbmc.getSkinDir() or "skin.estuary").strip() or "skin.estuary"
    except Exception:
        return "skin.estuary"


def skin_path() -> str:
    try:
        p = xbmcvfs.translatePath("special://skin/")
        if p and os.path.isdir(p):
            return p.rstrip("/\\")
    except Exception:
        pass
    sid = active_skin_id()
    for base in (
        "/usr/share/kodi/addons",
        "/storage/.kodi/addons",
        os.path.expanduser("~/.kodi/addons"),
    ):
        cand = os.path.join(base, sid)
        if os.path.isdir(cand):
            return cand
    return "/usr/share/kodi/addons/skin.estuary"


def _cache_dir() -> str:
    try:
        from . import profile as profile_mod

        root = os.path.join(profile_mod.addon_data_dir(), "skin_osd", active_skin_id())
    except Exception:
        root = os.path.join("/tmp", "nfsu2-skin-osd", active_skin_id())
    os.makedirs(root, exist_ok=True)
    return root


def _png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + rgba[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def _bgra_to_png(width: int, height: int, bgra: bytes) -> bytes:
    ba = bytearray(width * height * 4)
    for i in range(0, width * height * 4, 4):
        ba[i] = bgra[i + 2]
        ba[i + 1] = bgra[i + 1]
        ba[i + 2] = bgra[i]
        ba[i + 3] = bgra[i + 3]
    return _png_rgba(width, height, bytes(ba))


def _lzo_decompress(blob: bytes, unpacked: int) -> bytes:
    libname = ctypes.util.find_library("lzo2") or ctypes.util.find_library("lzo")
    if not libname:
        raise RuntimeError("liblzo2 missing")
    lib = ctypes.CDLL(libname)
    lib.lzo1x_decompress_safe.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint),
        ctypes.c_void_p,
    ]
    lib.lzo1x_decompress_safe.restype = ctypes.c_int
    dst = (ctypes.c_char * unpacked)()
    dst_len = ctypes.c_uint(unpacked)
    rc = lib.lzo1x_decompress_safe(blob, len(blob), dst, ctypes.byref(dst_len), None)
    if rc != 0:
        raise RuntimeError(f"lzo decompress rc={rc}")
    return bytes(dst[: dst_len.value])


def _parse_xbtf(data: bytes) -> Dict[str, list]:
    if data[:4] != b"XBTF":
        raise RuntimeError("not XBTF")
    nof = struct.unpack_from("<I", data, 5)[0]
    off = 9
    files: Dict[str, list] = {}
    for _ in range(nof):
        path = data[off : off + 256].split(b"\0", 1)[0].decode("utf-8", "replace")
        off += 256
        off += 4  # loop
        nframes = struct.unpack_from("<I", data, off)[0]
        off += 4
        frames = []
        for _j in range(nframes):
            w, h, fmt = struct.unpack_from("<III", data, off)
            off += 12
            packed, unpacked = struct.unpack_from("<QQ", data, off)
            off += 16
            off += 4  # duration
            offset = struct.unpack_from("<Q", data, off)[0]
            off += 8
            frames.append((w, h, fmt, packed, unpacked, offset))
        files[path] = frames
    return files


def _extract_frame(data: bytes, frame: tuple) -> bytes:
    w, h, fmt, packed, unpacked, offset = frame
    blob = data[offset : offset + packed]
    raw = _lzo_decompress(blob, unpacked) if packed != unpacked else blob
    if len(raw) >= w * h * 4:
        return _bgra_to_png(w, h, raw[: w * h * 4])
    raise RuntimeError(f"unsupported fmt {fmt:#x}")


def _find_textures_xbt(skin: str) -> Optional[str]:
    for rel in ("media/Textures.xbt", "media/textures.xbt"):
        p = os.path.join(skin, rel)
        if os.path.isfile(p):
            return p
    return None


def ensure_volume_icons() -> Dict[str, str]:
    """Light extract: mute/volume icons only (no 100 progress frames)."""
    cache = _cache_dir()
    meta = os.path.join(cache, "icons.json")
    if os.path.isfile(meta):
        try:
            with open(meta, "r", encoding="utf-8") as fh:
                uris = json.load(fh).get("uris") or {}
            if uris.get("mute"):
                return uris
        except Exception:
            pass

    skin = skin_path()
    uris: Dict[str, str] = {}
    key_map = {
        "dialogs/volume/mute.png": "mute",
        "dialogs/volume/volume.png": "volume",
        "dialogs/volume/volume1.png": "volume1",
        "dialogs/volume/volume2.png": "volume2",
    }
    wanted = list(_VOL_ICONS)
    pngs: Dict[str, bytes] = {}

    for base in (skin, "/usr/share/kodi/addons/skin.estuary"):
        xbt = _find_textures_xbt(base)
        if not xbt:
            continue
        try:
            data = open(xbt, "rb").read()
            files = _parse_xbtf(data)
            for rel in wanted:
                if rel in pngs or rel not in files:
                    continue
                try:
                    pngs[rel] = _extract_frame(data, files[rel][0])
                except Exception as exc:
                    _log(f"icon {rel}: {exc}")
        except Exception as exc:
            _log(f"xbt {base}: {exc}")
        if len(pngs) >= 2:
            break

    for rel, png in pngs.items():
        if rel in key_map:
            uris[key_map[rel]] = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    try:
        with open(meta, "w", encoding="utf-8") as fh:
            json.dump({"skin": active_skin_id(), "uris": uris}, fh)
    except OSError:
        pass
    _log(f"volume icons={list(uris)}")
    return uris


def ug2_exit_modal_js() -> str:
    return r"""
    window.__nfsu2ExitFocus = function (i) {
      var yes = document.getElementById('nfsu2-exit-yes');
      var no = document.getElementById('nfsu2-exit-no');
      window.__nfsu2ExitFocusIdx = i ? 1 : 0;
      if (yes) yes.classList.toggle('nfsu2-exit-focus', !i);
      if (no) no.classList.toggle('nfsu2-exit-focus', !!i);
    };
    window.__nfsu2ExitActivate = function () {
      var i = window.__nfsu2ExitFocusIdx || 0;
      var m = document.getElementById('nfsu2-exit-modal');
      if (i === 0) {
        window.__nfsu2ExitRequested = true;
        try { document.title = 'nfsu2-exit'; } catch (e) {}
        return 'exit';
      }
      if (m) m.style.display = 'none';
      return 'dismiss';
    };
    if (!window.__nfsu2ExitKeys) {
      window.__nfsu2ExitKeys = true;
      window.addEventListener('keydown', function (ev) {
        var m = document.getElementById('nfsu2-exit-modal');
        if (!m || m.style.display === 'none' || m.style.display === '') return;
        var k = ev.key || '';
        if (k === 'ArrowLeft' || k === 'ArrowUp') {
          window.__nfsu2ExitFocus(0);
        } else if (k === 'ArrowRight' || k === 'ArrowDown') {
          window.__nfsu2ExitFocus(1);
        } else if (k === 'Enter' || k === ' ') {
          window.__nfsu2ExitActivate();
        } else if (k === 'Escape' || k === 'Backspace' || k === 'BrowserBack' || k === 'GoBack') {
          m.style.display = 'none';
        } else {
          return;
        }
        try { ev.preventDefault(); ev.stopPropagation(); } catch (e) {}
      }, true);
    }
    window.__nfsu2ShowExitModal = function () {
      try {
        var m = document.getElementById('nfsu2-exit-modal');
        if (!m) {
          m = document.createElement('div');
          m.id = 'nfsu2-exit-modal';
          m.innerHTML = ''
            + '<div class="nfsu2-ug2-panel">'
            +   '<div class="nfsu2-ug2-eyebrow">Underground 2 Revived</div>'
            +   '<div class="nfsu2-ug2-title">Wyjść do Kodi?</div>'
            +   '<div class="nfsu2-ug2-sub">Gra zostanie zamknięta. Postęp Cloud pozostaje na koncie.</div>'
            +   '<div class="nfsu2-ug2-actions">'
            +     '<button type="button" id="nfsu2-exit-yes" class="nfsu2-ug2-pill nfsu2-ug2-pill-yes">Tak · Wyjdź</button>'
            +     '<button type="button" id="nfsu2-exit-no" class="nfsu2-ug2-pill nfsu2-ug2-pill-no">Nie · Wróć</button>'
            +   '</div>'
            + '</div>';
          (document.documentElement || document.body).appendChild(m);
          var yes = document.getElementById('nfsu2-exit-yes');
          var no = document.getElementById('nfsu2-exit-no');
          if (yes) yes.onclick = function () {
            window.__nfsu2ExitFocus(0);
            window.__nfsu2ExitActivate();
          };
          if (no) no.onclick = function () {
            try { m.style.display = 'none'; } catch (e) {}
          };
        }
        m.style.display = 'flex';
        try {
          var root = document.documentElement || document.body;
          if (m.parentNode !== root) root.appendChild(m);
          else root.appendChild(m);
        } catch (eM) {}
        window.__nfsu2ExitFocus(0);
      } catch (e) {}
    };
"""


def ug2_overlay_css() -> str:
    return (
        "#nfsu2-exit-modal{position:fixed!important;inset:0!important;z-index:2147483647!important;"
        "display:none;align-items:center!important;justify-content:center!important;"
        "background:rgba(8,8,8,.78)!important;cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;"
        "font-family:'Helvetica Neue',Helvetica,Arial,sans-serif!important;pointer-events:auto!important;}"
        "#nfsu2-exit-modal,#nfsu2-exit-modal *{cursor:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAgLvRWwAAAABJRU5ErkJggg==) 0 0!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-panel{width:min(92vw,560px)!important;margin:24px!important;"
        "padding:36px 40px 32px!important;border-radius:2px!important;"
        "background:linear-gradient(180deg,rgba(40,40,40,.94),rgba(18,18,18,.97))!important;"
        "border:1px solid rgba(255,255,255,.22)!important;"
        "box-shadow:0 24px 60px rgba(0,0,0,.55)!important;color:#fff!important;text-align:center!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-eyebrow{font-size:13px!important;font-weight:600!important;"
        "font-style:italic!important;letter-spacing:.16em!important;text-transform:uppercase!important;"
        "color:#c8f088!important;margin-bottom:14px!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-title{font-size:clamp(24px,3.2vw,32px)!important;font-weight:700!important;"
        "font-style:italic!important;line-height:1.25!important;margin-bottom:12px!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-sub{font-size:15px!important;color:#9a9a9a!important;font-style:italic!important;"
        "margin-bottom:28px!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-actions{display:flex!important;gap:14px!important;justify-content:center!important;flex-wrap:wrap!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-pill{min-width:150px!important;padding:16px 28px!important;font-size:18px!important;"
        "font-weight:700!important;font-style:italic!important;border-radius:999px!important;border:2px solid transparent!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-pill-yes{background:#c8f088!important;color:#0d0d0d!important;}"
        "#nfsu2-exit-modal .nfsu2-ug2-pill-no{background:rgba(20,20,20,.9)!important;color:#c4c4c4!important;"
        "border-color:rgba(255,255,255,.35)!important;}"
        "#nfsu2-exit-modal .nfsu2-exit-focus{outline:3px solid #fff!important;outline-offset:3px!important;"
        "box-shadow:0 0 0 3px rgba(200,240,136,.55)!important;}"
        # Small volume OSD in the top-right. Inline pin() repeats this because
        # the game canvas used to hide a stylesheet-only bar.
        "#nfsu2-vol-osd{position:fixed!important;top:28px!important;right:28px!important;"
        "left:auto!important;bottom:auto!important;transform:none!important;"
        "z-index:2147483647!important;width:156px!important;min-width:0!important;"
        "padding:8px 12px 10px!important;"
        "background:rgba(12,12,12,.92)!important;border:1px solid rgba(200,240,136,.55)!important;"
        "border-radius:4px!important;color:#fff!important;"
        "font-family:'Helvetica Neue',Helvetica,Arial,sans-serif!important;"
        "opacity:0!important;visibility:hidden!important;pointer-events:none!important;"
        "transition:opacity .15s ease!important;display:block!important;box-sizing:border-box!important;}"
        "#nfsu2-vol-osd.nfsu2-vol-show{opacity:1!important;visibility:visible!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-row{display:flex!important;align-items:center!important;gap:8px!important;"
        "justify-content:flex-end!important;margin-bottom:6px!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-icon{width:16px!important;height:16px!important;object-fit:contain!important;"
        "flex:0 0 auto!important;display:none!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-icon.nfsu2-vol-icon-on{display:block!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-pct{font-size:22px!important;font-weight:700!important;"
        "font-style:italic!important;line-height:1!important;letter-spacing:.02em!important;"
        "color:#c8f088!important;text-align:right!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-label{font-size:10px!important;letter-spacing:.14em!important;"
        "text-transform:uppercase!important;font-style:italic!important;color:#9a9a9a!important;"
        "text-align:right!important;margin-bottom:4px!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-track{height:4px!important;border-radius:2px!important;"
        "background:rgba(255,255,255,.12)!important;overflow:hidden!important;}"
        "#nfsu2-vol-osd .nfsu2-vol-fill{height:100%!important;width:0%!important;background:#c8f088!important;"
        "border-radius:2px!important;transition:width .1s ease!important;}"
    )


def volume_osd_js(uris: Optional[Dict[str, str]] = None) -> str:
    """Small top-right % + bar; optional skin icons."""
    uris = uris or {}
    payload = json.dumps(uris, ensure_ascii=True)
    return (
        "window.__nfsu2SkinVol = "
        + payload
        + r""";
    window.__nfsu2ShowVolume = function (pct, muted) {
      try {
        var p = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
        var m = !!muted;
        var assets = window.__nfsu2SkinVol || {};
        var el = document.getElementById('nfsu2-vol-osd');
        if (!el) {
          el = document.createElement('div');
          el.id = 'nfsu2-vol-osd';
          el.innerHTML = ''
            + '<div class="nfsu2-vol-label" id="nfsu2-vol-label"></div>'
            + '<div class="nfsu2-vol-row">'
            +   '<img class="nfsu2-vol-icon" id="nfsu2-vol-icon" alt="" />'
            +   '<div class="nfsu2-vol-pct" id="nfsu2-vol-pct"></div>'
            + '</div>'
            + '<div class="nfsu2-vol-track"><div class="nfsu2-vol-fill" id="nfsu2-vol-fill"></div></div>';
          (document.documentElement || document.body).appendChild(el);
        }
        var label = document.getElementById('nfsu2-vol-label');
        var pctEl = document.getElementById('nfsu2-vol-pct');
        var fill = document.getElementById('nfsu2-vol-fill');
        var icon = document.getElementById('nfsu2-vol-icon');
        if (label) label.textContent = m ? 'Mute' : 'Volume';
        if (pctEl) pctEl.textContent = m ? 'MUTE' : (String(p) + '%');
        if (fill) fill.style.width = (m ? 0 : p) + '%';
        if (icon) {
          var ik = m ? 'mute' : (p > 66 ? 'volume' : (p > 33 ? 'volume2' : 'volume1'));
          var src = assets[ik] || assets.mute || '';
          if (src) {
            icon.src = src;
            icon.classList.add('nfsu2-vol-icon-on');
          } else {
            icon.classList.remove('nfsu2-vol-icon-on');
          }
        }
        el.classList.add('nfsu2-vol-show');
        // Inline !important — stylesheet opacity:0 and the game canvas layer
        // were hiding the OSD on LibreELEC (Kodi is not running, so no skin OSD).
        var pin = function (node, prop, value) {
          try { node.style.setProperty(prop, value, 'important'); } catch (eP) {}
        };
        pin(el, 'display', 'block');
        pin(el, 'visibility', 'visible');
        pin(el, 'opacity', '1');
        pin(el, 'position', 'fixed');
        pin(el, 'top', '28px');
        pin(el, 'right', '28px');
        pin(el, 'left', 'auto');
        pin(el, 'bottom', 'auto');
        pin(el, 'transform', 'none');
        pin(el, 'z-index', '2147483647');
        pin(el, 'width', '156px');
        pin(el, 'min-width', '0');
        pin(el, 'padding', '8px 12px 10px');
        pin(el, 'background', 'rgba(8,8,8,.94)');
        pin(el, 'color', '#c8f088');
        pin(el, 'border', '1px solid rgba(200,240,136,.75)');
        pin(el, 'border-radius', '4px');
        pin(el, 'text-align', 'right');
        pin(el, 'pointer-events', 'none');
        pin(el, 'font-family', 'Helvetica, Arial, sans-serif');
        if (pctEl) {
          pin(pctEl, 'color', '#c8f088');
          pin(pctEl, 'font-size', '22px');
          pin(pctEl, 'font-weight', '700');
          pin(pctEl, 'font-style', 'italic');
          pin(pctEl, 'line-height', '1');
          pin(pctEl, 'opacity', '1');
          pin(pctEl, 'visibility', 'visible');
        }
        if (label) {
          pin(label, 'color', '#d0d0d0');
          pin(label, 'font-size', '10px');
          pin(label, 'opacity', '1');
          pin(label, 'visibility', 'visible');
        }
        if (fill) {
          pin(fill, 'background', '#c8f088');
          pin(fill, 'height', '4px');
          pin(fill, 'display', 'block');
        }
        try {
          var root = document.documentElement || document.body;
          if (el.parentNode !== root) root.appendChild(el);
          else root.appendChild(el);
        } catch (eM) {}
        clearTimeout(window.__nfsu2VolOsdT);
        window.__nfsu2VolOsdT = setTimeout(function () {
          try {
            el.classList.remove('nfsu2-vol-show');
            el.style.setProperty('opacity', '0', 'important');
            el.style.setProperty('visibility', 'hidden', 'important');
          } catch (e) {}
        }, 2200);
      } catch (e) {}
    };
"""
    )


def inject_overlay_js() -> str:
    """CSS + UG2 exit + reliable volume OSD (light skin icons)."""
    try:
        uris = ensure_volume_icons()
    except Exception as exc:
        _log(f"volume icons: {exc}")
        uris = {}
    css = json.dumps(ug2_overlay_css())
    return (
        "(function(){\n"
        "try {\n"
        "  var st = document.getElementById('nfsu2-ug2-osd-css');\n"
        "  if (!st) { st = document.createElement('style'); st.id = 'nfsu2-ug2-osd-css';\n"
        "    (document.documentElement||document.head).appendChild(st); }\n"
        f"  st.textContent = {css};\n"
        "} catch (e) {}\n"
        + ug2_exit_modal_js()
        + volume_osd_js(uris)
        + "\n})();"
    )
