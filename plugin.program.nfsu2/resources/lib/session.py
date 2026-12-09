# -*- coding: utf-8 -*-
"""Branded fullscreen game session for nfsu2.xyz (LibreELEC DRM handoff aware)."""

from __future__ import annotations

import os
from typing import Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui

from . import engine, gamespace, launcher, runtime

ADDON = xbmcaddon.Addon()
ADDON_PATH = ADDON.getAddonInfo("path")

# 512 = static "Loading"; 513 = single dynamic status line (never duplicate)
LBL_LOADING = 512
LBL_STATUS = 513
_ACTIVE_SPLASH: Optional["SplashWindow"] = None


class SplashWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args)
        self.status = kwargs.get("status") or "Starting game session…"

    def onInit(self) -> None:  # noqa: N802
        try:
            # Keep eyebrow as Loading — only status line carries messages
            try:
                from . import langutil

                self.getControl(LBL_LOADING).setLabel(langutil.overlay_i18n().get("loading") or "Loading")
            except Exception:
                self.getControl(LBL_LOADING).setLabel("Loading")
        except Exception:
            pass
        try:
            self.getControl(LBL_STATUS).setLabel(self.status)
        except Exception:
            pass

    def set_status(self, text: str) -> None:
        self.status = text or ""
        try:
            self.getControl(LBL_STATUS).setLabel(self.status)
        except Exception:
            pass
        xbmc.sleep(40)


def update_splash_status(text: str) -> None:
    """Update active Kodi splash from download/bootstrap (no DialogProgress)."""
    splash = _ACTIVE_SPLASH
    if splash:
        try:
            splash.set_status(text)
        except Exception:
            pass


def close_active_splash() -> None:
    """Close Kodi splash once Chrome window owns the screen (stops flicker)."""
    global _ACTIVE_SPLASH
    splash = _ACTIVE_SPLASH
    _ACTIVE_SPLASH = None
    if not splash:
        return
    try:
        splash.close()
    except Exception:
        pass


def _show_splash(status: str) -> Optional[SplashWindow]:
    global _ACTIVE_SPLASH
    xml = os.path.join(ADDON_PATH, "resources", "skins", "default", "1080i", "nfsu2-splash.xml")
    if not os.path.isfile(xml):
        return None
    try:
        win = SplashWindow("nfsu2-splash.xml", ADDON_PATH, "default", "1080i", status=status)
        win.show()
        xbmc.sleep(200)
        _ACTIVE_SPLASH = win
        return win
    except Exception as exc:
        xbmc.log(f"[nfsu2] splash failed: {exc}", xbmc.LOGWARNING)
        return None


def consume_previous_session_error() -> None:
    """After Kodi restarts from a failed LE handoff, surface engine.log / last_error."""
    marker = os.path.join(engine.engine_dir(), "session_pending")
    if not os.path.isfile(marker):
        return
    try:
        os.unlink(marker)
    except OSError:
        pass
    err = engine.read_last_error()
    if not err:
        return
    xbmcgui.Dialog().ok(
        "Underground 2 Revived",
        "Previous game session failed on LibreELEC.\n\n" + err[:900],
    )


def play_game(
    *,
    section: str = "play",
    auto_play: bool = True,
) -> Tuple[bool, str]:
    """
    Splash → prepare runtime/compat → handoff (LE) or inplace kiosk (desktop).
    On LE, engine.launch starts the wrapper then Quits Kodi; splash closes first.
    """
    gamespace.ensure_game_stub(ADDON_PATH)
    from . import ports

    try:
        from . import langutil

        langutil.ensure_game_language()
    except Exception as lexc:
        xbmc.log(f"[nfsu2] language sync: {lexc}", xbmc.LOGDEBUG)

    port = ports.sync_site_url_from_port()
    sec = section or port.default_section or "play"
    if auto_play and port.hash_sections:
        url = ports.launch_url(port, section=port.default_section or "play")
    elif port.hash_sections:
        url = ports.launch_url(port, section=sec)
    else:
        url = ports.launch_url(port)

    def _L(sid: int, fallback: str) -> str:
        try:
            t = ADDON.getLocalizedString(sid)
            if t and not t.startswith("$"):
                return t
        except Exception:
            pass
        return fallback

    splash = _show_splash(_L(30180, "Preparing game runtime…"))
    try:
        xbmc.executebuiltin("InhibitIdleShutdown(true)")
        # Snapshot volume/mute BEFORE muting Kodi for handoff
        try:
            from . import audio as audio_mod

            audio_mod.snapshot_kodi_volume()
        except Exception:
            pass
        try:
            if not xbmc.getCondVisibility("Player.Muted"):
                xbmc.executebuiltin("Action(Mute)")
        except Exception:
            pass

        # Auto quality baseline before runtime (Chromebook → potato/soft)
        if splash:
            splash.set_status(_L(30181, "Detecting best quality for this device…"))
        try:
            from . import quality as quality_mod

            qprof, _applied = quality_mod.ensure_before_launch()
            if splash:
                splash.set_status(
                    _L(30182, "Quality profile: {0}").replace("{0}", qprof)
                )
        except Exception as qexc:
            xbmc.log(f"[nfsu2] quality: {qexc}", xbmc.LOGWARNING)

        # Auto-bootstrap LE deps (cage libs + chrome GTK/X11) — no manual steps
        if splash:
            splash.set_status(_L(30183, "Bootstrapping game dependencies…"))
        from . import bootstrap

        ok_b, bmsg = bootstrap.ensure_bootstrap(ADDON_PATH)
        xbmc.log(f"[nfsu2] {bmsg}", xbmc.LOGINFO)
        desktop = runtime.is_desktop_host()
        if not ok_b and (engine.is_libreelec() or runtime.is_gbm_only()) and not desktop:
            return False, f"Bootstrap failed:\n{bmsg}"
        if not ok_b and desktop:
            xbmc.log(f"[nfsu2] desktop bootstrap soft: {bmsg}", xbmc.LOGWARNING)

        if splash:
            splash.set_status(
                _L(30184, "Chrome for Testing ({0})…").replace(
                    "{0}", runtime.platform_label()
                )
                if desktop
                else _L(30185, "Resolving game runtime ({0})…").replace(
                    "{0}", runtime.platform_label()
                )
            )
        try:
            def _prog(msg: str) -> None:
                if splash:
                    splash.set_status(msg)

            # Progress only in splash — never DialogProgress popup
            path = runtime.ensure_runtime(progress_cb=_prog)
            xbmc.log(f"[nfsu2] runtime ready: {path}", xbmc.LOGINFO)
        except Exception as exc:
            hint = "\n\n" + _L(
                30186,
                "The add-on downloads Chrome for Testing into addon_data/runtime. "
                "Check the network and enable Auto-download game runtime.",
            )
            return False, f"Game runtime missing:\n{exc}{hint}"

        if (engine.is_libreelec() or runtime.is_gbm_only()) and not desktop:
            if splash:
                splash.set_status(_L(30187, "Preparing display handoff (LibreELEC)…"))
            from . import compat

            ok_c, detail = compat.ensure(ADDON_PATH)
            if not ok_c:
                return False, f"Display handoff failed:\n{detail}"

        if splash:
            start_msg = (
                _L(30188, "Starting game window…")
                if desktop
                else _L(30189, "Starting Underground 2 Revived…")
            )
            if port.id != "nfsu2":
                start_msg = _L(30188, "Starting game window…") + f" · {port.tag}"
            splash.set_status(start_msg)
            xbmc.sleep(200)
            # Desktop/Chromebook: keep Kodi splash until Chrome window is up
            # (reduces flicker). LE handoff closes Kodi anyway.
            if not desktop:
                try:
                    splash.close()
                except Exception:
                    pass
                splash = None

        do_auto = bool(auto_play and port.auto_play and sec in ("play", "", port.default_section))
        ok, msg = launcher.launch_site(
            url,
            inject_profile=bool(port.inject_profile),
            auto_play=do_auto,
            kiosk=True,
            mute_kodi=True,
        )
        if not ok and msg:
            # Append engine diagnostics so the dialog is actionable without SSH
            try:
                detail = engine.read_last_error(500)
                logp = engine.engine_log_path()
                if detail and detail not in msg:
                    msg = f"{msg}\n\n---\n{detail}"
                if logp:
                    msg = f"{msg}\n\nLog: {logp}"
            except Exception:
                pass
        return ok, msg
    except Exception as exc:
        # Never leave Play as a silent failure / bare traceback in kodi.log only
        xbmc.log(f"[nfsu2] play_game crashed: {exc}", xbmc.LOGERROR)
        try:
            from . import engine as engine_mod

            engine_mod.clear_last_error()
            path = os.path.join(engine_mod.engine_dir(), "last_error.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f"{type(exc).__name__}: {exc}\n")
        except Exception:
            pass
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        close_active_splash()
        if splash and splash is not _ACTIVE_SPLASH:
            try:
                splash.close()
            except Exception:
                pass
