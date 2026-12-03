# -*- coding: utf-8 -*-
"""Launch via nfsu2-engine (LibreELEC) or in-place backend (desktop)."""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from typing import Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui

from . import cdp, engine, runtime
from .profile import get_profile

ADDON = xbmcaddon.Addon()


def _localize(string_id: int, fallback: str = "") -> str:
    text = ADDON.getLocalizedString(string_id)
    return text if text else fallback


def _bool_setting(key: str, default: bool = True) -> bool:
    val = ADDON.getSetting(key)
    if val == "":
        return default
    return val.lower() in ("true", "1", "yes")


def _cdp_port() -> int:
    try:
        return int(ADDON.getSetting("cdp_port") or "9222")
    except ValueError:
        return 9222


class _KodiAudioGuard:
    def __init__(self, mute: bool) -> None:
        self.mute = mute
        self._was_muted: Optional[bool] = None

    def __enter__(self) -> "_KodiAudioGuard":
        if self.mute:
            try:
                self._was_muted = xbmc.getCondVisibility("Player.Muted")
                if not self._was_muted:
                    xbmc.executebuiltin("Action(Mute)")
            except Exception:
                self._was_muted = None
        try:
            xbmc.executebuiltin("InhibitIdleShutdown(true)")
        except Exception:
            pass
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            xbmc.executebuiltin("InhibitIdleShutdown(false)")
        except Exception:
            pass
        if self.mute and self._was_muted is False:
            try:
                if xbmc.getCondVisibility("Player.Muted"):
                    xbmc.executebuiltin("Action(Mute)")
            except Exception:
                pass


def launch_site(
    url: str,
    *,
    inject_profile: bool = True,
    auto_play: bool = True,
    kiosk: Optional[bool] = None,
    mute_kodi: Optional[bool] = None,
) -> Tuple[bool, str]:
    """Public entry: always goes through nfsu2-engine."""
    if kiosk is None:
        kiosk = _bool_setting("kiosk_mode", True)
    if mute_kodi is None:
        mute_kodi = _bool_setting("mute_kodi", True)
    return engine.launch(url, auto_play=auto_play, kiosk=kiosk, mute_kodi=mute_kodi)


def _desktop_ozone() -> str:
    if runtime.host_os() != "linux":
        return "x11"  # ignored on win/mac
    if runtime.has_wayland() and not runtime.has_x11():
        return "wayland"
    return "x11"


def launch_site_inplace(
    url: str,
    *,
    backend: str,
    inject_profile: bool = True,
    auto_play: bool = True,
    kiosk: bool = True,
    mute_kodi: bool = True,
    port: int = 9222,
) -> Tuple[bool, str]:
    """
    Desktop / MX / Windows / macOS path: keep Kodi running, open WebGPU host
    (kiosk/window). Never silent-success if Chrome dies. Prefers CFT.
    """
    ozone = _desktop_ozone()
    args = runtime.build_launch_args(backend, url, port=port, kiosk=kiosk, ozone=ozone)
    xbmc.log(
        f"[nfsu2-engine] desktop inplace ozone={ozone} backend={backend} "
        f"args={len(args)} url={url}",
        xbmc.LOGINFO,
    )

    # Status only via Kodi splash loader — never DialogProgress / DialogProgressBG
    def _splash(msg: str) -> None:
        try:
            from . import session as session_mod

            session_mod.update_splash_status(msg)
        except Exception:
            pass

    _splash(_localize(30133, "Starting Underground 2 Revived…"))

    cloud_seed = ""
    try:
        from .profile import read_cloud_seed

        cloud_seed = read_cloud_seed() or ""
    except Exception:
        cloud_seed = ""

    inject_error: list = []
    chrome_proc: list = []  # filled after start — inject may terminate on GPU fail
    inject_state: dict = {"done": False, "result": "", "playing": False}

    def _kill_chrome(reason: str = "") -> None:
        if reason:
            xbmc.log(f"[nfsu2-engine] killing chrome: {reason}", xbmc.LOGWARNING)
        for p in list(chrome_proc):
            try:
                p.terminate()
            except Exception:
                pass
            try:
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    def _inject() -> None:
        if not inject_profile:
            inject_state["done"] = True
            return
        try:
            soft = runtime.is_chromebook() or runtime.needs_software_gpu()
            time.sleep(0.8 if soft else 1.5)
            ini = get_profile().to_ini()
            # Chromebook: shorter CDP budget — hang must not freeze Kodi forever
            result = cdp.inject_settings_and_play(
                port,
                ini,
                timeout=55.0 if soft else 100.0,
                auto_play=auto_play,
                cloud_seed=cloud_seed,
                navigate_url=url,
            )
            xbmc.log(f"[nfsu2-engine] CDP result: {str(result)[:500]}", xbmc.LOGINFO)
            text = str(result or "")
            inject_state["result"] = text
            failed = bool(
                re.search(
                    r"gpu-adapter-fail|fail-no-game-canvas|Graphics/WebGPU Not ready",
                    text,
                    re.I,
                )
            )
            playing_ok = bool(
                re.search(
                    r"\|in-game\b|\|Playing\b|canvas-ready|\"canvas\":\s*true|\"in-game\":\s*true",
                    text,
                    re.I,
                )
            )
            if playing_ok and not failed:
                inject_state["playing"] = True
            elif (
                text.startswith("bootstrap-soft-fail")
                or failed
                or re.search(r"GPU-ADAPTER|Not ready", text, re.I)
            ):
                # Soft-fail may still recover in probe — only kill on hard GPU/canvas fail
                if failed or "gpu-adapter-fail" in text:
                    inject_error.append(text)
                    _kill_chrome("inject-fail")
                elif not playing_ok:
                    # Leave watchdog to decide after deadline
                    inject_state["result"] = text
        except Exception as exc:
            xbmc.log(f"[nfsu2-engine] CDP inject failed: {exc}", xbmc.LOGERROR)
            inject_error.append(str(exc))
            _kill_chrome("inject-exc")
        finally:
            inject_state["done"] = True

    try:
        with _KodiAudioGuard(mute_kodi):
            _splash(_localize(30184, "Ensuring Chrome for Testing…"))
            # Prefer validated CFT; never keep broken system /usr/bin/chromium
            try:
                use_backend = ""
                cfg = runtime.configured_runtime()
                if cfg:
                    ok_cfg, why_cfg = runtime.validate_runtime(cfg)
                    if ok_cfg:
                        use_backend = cfg
                    else:
                        xbmc.log(
                            f"[nfsu2-engine] settings runtime invalid ({why_cfg}): {cfg}",
                            xbmc.LOGWARNING,
                        )
                if (
                    not use_backend
                    and backend
                    and os.path.isfile(backend)
                    and runtime.is_bundled_cft(backend)
                ):
                    ok_b, why_b = runtime.validate_runtime(backend)
                    if ok_b:
                        use_backend = backend
                    else:
                        xbmc.log(
                            f"[nfsu2-engine] cached CFT invalid ({why_b}): {backend}",
                            xbmc.LOGWARNING,
                        )
                if not use_backend:
                    # resolve → cached CFT or download; skips broken system chromium
                    use_backend = runtime.ensure_runtime(force_download=False)
                # Auto-picked system chromium (not user setting) → force private CFT
                if (
                    use_backend
                    and not runtime.is_bundled_cft(use_backend)
                    and use_backend != cfg
                ):
                    xbmc.log(
                        f"[nfsu2-engine] refusing system backend {use_backend}, forcing CFT",
                        xbmc.LOGWARNING,
                    )
                    use_backend = runtime.ensure_runtime(force_download=True)
                backend = use_backend
                ozone = _desktop_ozone()
                args = runtime.build_launch_args(
                    backend, url, port=port, kiosk=kiosk, ozone=ozone
                )
            except Exception as exc:
                return False, f"Chrome for Testing bootstrap failed:\n{exc}"

            _splash(_localize(30188, "Starting Chrome / WebGPU…"))

            # Chromebook / weak GPU → SwiftShader first; else vulkan → gl → soft
            angle_mode = runtime.preferred_angle()
            if runtime.is_chromebook() or runtime.needs_software_gpu():
                xbmc.log(
                    f"[nfsu2-engine] soft GPU path chromebook={runtime.is_chromebook()} "
                    f"drm={runtime.has_drm_gpu()} angle={angle_mode}",
                    xbmc.LOGINFO,
                )
                soft_icd = runtime.swiftshader_icd_path(backend)
                if not soft_icd and angle_mode == "swiftshader":
                    # Re-download CFT if SwiftShader ICD missing (broken extract)
                    xbmc.log("[nfsu2-engine] SwiftShader ICD missing — re-download CFT", xbmc.LOGWARNING)
                    _splash(_localize(30190, "Repairing Chrome for Testing…"))
                    backend = runtime.ensure_runtime(force_download=True)
                    soft_icd = runtime.swiftshader_icd_path(backend)
                    if not soft_icd:
                        return False, (
                            "Chrome for Testing is missing SwiftShader (software GPU).\n"
                            "Chromebook needs this to launch without Vulkan.\n"
                            "Use «Install / update game runtime» and retry."
                        )
            args = runtime.build_launch_args(
                backend, url, port=port, kiosk=kiosk, ozone=ozone, angle=angle_mode
            )

            def _write_err_log(text: str) -> str:
                try:
                    from .profile import addon_data_dir

                    path = os.path.join(addon_data_dir(), "engine", "desktop_chrome.err")
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(text)
                    return path
                except Exception:
                    return ""

            def _start_and_check(launch_args: list, label: str) -> Tuple[Optional[object], Optional[str]]:
                try:
                    proc_local = runtime.start_chrome(launch_args)
                except FileNotFoundError:
                    return None, (
                        "Chrome binary missing after bootstrap.\n"
                        "Use «Install / update game runtime» or check addon_data/runtime."
                    )
                except OSError as exc:
                    return None, f"Cannot start game runtime:\n{exc}"

                # Dell/slow GPUs: allow up to ~10s before declaring dead
                for tick in range(40):
                    time.sleep(0.25)
                    code = proc_local.poll()
                    if code is not None:
                        err = ""
                        try:
                            if proc_local.stderr:
                                err = (proc_local.stderr.read() or b"")[-2000:].decode(
                                    "utf-8", errors="replace"
                                )
                        except Exception:
                            pass
                        msg = (
                            f"Game runtime exited immediately (code {code}).\n"
                            f"Backend: {backend}\nOzone: {ozone}\nANGLE: {label}\n"
                            f"DISPLAY={os.environ.get('DISPLAY', '')} "
                            f"WAYLAND={os.environ.get('WAYLAND_DISPLAY', '')}\n"
                        )
                        if err.strip():
                            msg += "\n" + err.strip()[-900:]
                        else:
                            msg += (
                                "\nBrak stderr — sprawdź GPU/Mesa, chrome-deps "
                                "i «Desktop ANGLE» w ustawieniach (vulkan→gl)."
                            )
                        logp = _write_err_log(msg)
                        if logp:
                            msg += f"\n\nLog: {logp}"
                        return None, msg
                    if tick % 5 == 0:
                        _splash(_localize(30188, "Starting Chrome / WebGPU…"))
                return proc_local, None

            proc, fail = _start_and_check(args, angle_mode)
            if fail:
                low = fail.lower()
                # 1) Force CFT if system/broken libs
                need_cft = (
                    "symbol lookup" in low
                    or "error while loading shared libraries" in low
                    or "code 127" in low
                    or not runtime.is_bundled_cft(backend)
                )
                if need_cft:
                    xbmc.log(
                        f"[nfsu2-engine] retry forced CFT after: {fail[:280]}",
                        xbmc.LOGWARNING,
                    )
                    _splash(_localize(30184, "Downloading Chrome for Testing…"))
                    try:
                        backend = runtime.ensure_runtime(force_download=True)
                        ozone = _desktop_ozone()
                        args = runtime.build_launch_args(
                            backend, url, port=port, kiosk=kiosk, ozone=ozone, angle=angle_mode
                        )
                    except Exception as exc:
                        return False, f"{fail}\n\nCFT retry failed:\n{exc}"
                    proc, fail = _start_and_check(args, angle_mode)

                # 2) Fallback chain: vulkan → gl → swiftshader (Chromebook / Dell soft)
                chain = []
                if angle_mode == "vulkan":
                    chain = ["gl", "swiftshader"]
                elif angle_mode == "gl":
                    chain = ["swiftshader"]
                elif angle_mode == "swiftshader":
                    chain = ["gl"]  # last resort if soft ICD missing
                for next_angle in chain:
                    if not fail:
                        break
                    xbmc.log(
                        f"[nfsu2-engine] retry ANGLE={next_angle} after: {fail[:240]}",
                        xbmc.LOGWARNING,
                    )
                    label = (
                        _localize(30191, "Software GPU (SwiftShader)…")
                        if next_angle == "swiftshader"
                        else _localize(30192, "Retry Chrome (ANGLE {0})…").replace("{0}", next_angle)
                    )
                    _splash(label)
                    angle_mode = next_angle
                    args = runtime.build_launch_args(
                        backend, url, port=port, kiosk=kiosk, ozone=ozone, angle=next_angle
                    )
                    proc, fail = _start_and_check(args, next_angle)

                if fail:
                    xbmc.log(f"[nfsu2-engine] desktop chrome died: {fail}", xbmc.LOGERROR)
                    hint = ""
                    if runtime.is_chromebook() or "swiftshader" in low:
                        hint = (
                            "\n\nChromebook / słabe GPU: wtyczka próbuje SwiftShader "
                            "(software). Ustaw «Desktop ANGLE» = swiftshader i upewnij się, "
                            "że CFT jest w addon_data/runtime."
                        )
                    return False, fail + hint

            # Verify WebGPU/SwiftShader before inject — surface clear errors on Chromebook
            _splash(_localize(30193, "Checking WebGPU…"))
            gpu_info = ""
            try:
                time.sleep(1.2)
                gpu_info = cdp.probe_gpu(port, timeout=18.0)
                xbmc.log(f"[nfsu2-engine] WebGPU probe: {gpu_info[:500]}", xbmc.LOGINFO)
            except Exception as exc:
                gpu_info = f"gpu-probe-failed:{exc}"
                xbmc.log(f"[nfsu2-engine] WebGPU probe error: {exc}", xbmc.LOGWARNING)

            soft_needed = (
                runtime.is_chromebook()
                or runtime.needs_software_gpu()
                or angle_mode == "swiftshader"
            )

            def _adapter_ok(info: str) -> bool:
                """True only when requestAdapter succeeded (None/false = fail)."""
                if not info or info.startswith("gpu-probe-failed"):
                    return False
                try:
                    import json as _json

                    g = _json.loads(info) if info.lstrip().startswith("{") else {}
                except Exception:
                    g = {}
                if isinstance(g, dict) and g:
                    if g.get("webgpu") is False:
                        return False
                    # adapter must be explicitly True — null/false both mean Not ready
                    return g.get("adapter") is True
                low = info.lower()
                if '"adapter": true' in low or '"adapter":true' in low:
                    return True
                if '"adapter": false' in low or '"adapter":false' in low or '"webgpu": false' in low:
                    return False
                return False

            adapter_ok = _adapter_ok(gpu_info)

            def _gpu_fail_pl(info: str, mode: str) -> str:
                icd = runtime.swiftshader_icd_path(backend) or "(brak — zainstaluj runtime)"
                return (
                    "Gra nie wystartuje na tym Chromebooku: brak WebGPU (Graphics / Not ready).\n\n"
                    "Strona nfsu2.xyz blokuje Play, gdy Chrome nie ma adaptera GPU "
                    "(komunikat GPU-ADAPTER-LINUX / Vulkan).\n\n"
                    "Co zrobić:\n"
                    "1. Ustaw «Desktop ANGLE» = swiftshader\n"
                    "2. «Install / update game runtime» (Chrome for Testing + SwiftShader)\n"
                    "3. Uruchom Graj ponownie\n\n"
                    f"ANGLE: {mode}\nICD: {icd}\n"
                    f"Probe: {(info or '')[:240]}"
                )

            # Hardware path without adapter → soft retry with use-webgpu-adapter=swiftshader
            if not adapter_ok and angle_mode != "swiftshader":
                xbmc.log(
                    f"[nfsu2-engine] WebGPU adapter missing on {angle_mode} — soft retry",
                    xbmc.LOGWARNING,
                )
                try:
                    proc.terminate()
                    time.sleep(0.8)
                except Exception:
                    pass
                angle_mode = "swiftshader"
                args = runtime.build_launch_args(
                    backend, url, port=port, kiosk=kiosk, ozone=ozone, angle=angle_mode
                )
                proc, fail = _start_and_check(args, angle_mode)
                if fail:
                    return False, fail + "\n\n" + _gpu_fail_pl(fail, angle_mode)
                try:
                    time.sleep(1.4)
                    gpu_info = cdp.probe_gpu(port, timeout=20.0)
                    xbmc.log(f"[nfsu2-engine] soft WebGPU probe: {gpu_info[:500]}", xbmc.LOGINFO)
                except Exception as exc:
                    gpu_info = f"gpu-probe-failed:{exc}"
                    xbmc.log(f"[nfsu2-engine] soft probe: {exc}", xbmc.LOGWARNING)
                adapter_ok = _adapter_ok(gpu_info)

            # Soft/Chromebook still no adapter → clear Polish error, never open lobby
            if not adapter_ok and soft_needed:
                try:
                    proc.terminate()
                except Exception:
                    pass
                return False, _gpu_fail_pl(gpu_info, angle_mode)

            if not adapter_ok:
                # Last soft attempt even when not flagged chromebook
                xbmc.log(
                    "[nfsu2-engine] adapter still missing — final swiftshader attempt",
                    xbmc.LOGWARNING,
                )
                try:
                    proc.terminate()
                    time.sleep(0.8)
                except Exception:
                    pass
                angle_mode = "swiftshader"
                args = runtime.build_launch_args(
                    backend, url, port=port, kiosk=kiosk, ozone=ozone, angle=angle_mode
                )
                proc, fail = _start_and_check(args, angle_mode)
                if fail:
                    return False, _gpu_fail_pl(fail, angle_mode)
                try:
                    time.sleep(1.4)
                    gpu_info = cdp.probe_gpu(port, timeout=20.0)
                except Exception as exc:
                    gpu_info = f"gpu-probe-failed:{exc}"
                if not _adapter_ok(gpu_info):
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                    return False, _gpu_fail_pl(gpu_info, angle_mode)

            _splash(_localize(30194, "Injecting profile / cloud…"))

            chrome_proc[:] = [proc]

            # Drop Kodi splash once Chrome window is alive (stops desktop flicker sandwich)
            try:
                from . import session as session_mod

                session_mod.close_active_splash()
            except Exception:
                pass

            if inject_profile:
                threading.Thread(target=_inject, daemon=True).start()

            soft_host = runtime.is_chromebook() or runtime.needs_software_gpu()
            # Dell Chromebook / MX: hard deadline — hung SwiftShader must not block forever
            boot_limit = 75.0 if soft_host else 140.0
            boot_deadline = time.time() + boot_limit
            playing = False

            while True:
                code = proc.poll()
                if code is not None:
                    break
                if inject_state.get("playing"):
                    playing = True
                    break
                if inject_state.get("done") and inject_error:
                    break
                if inject_state.get("done") and not inject_state.get("playing"):
                    # Inject finished without freeroam — don't hang in lobby
                    if not inject_error:
                        inject_error.append(
                            inject_state.get("result")
                            or "Freeroam nie wystartował (timeout inject)."
                        )
                    _kill_chrome("no-freeroam")
                    break
                if time.time() > boot_deadline:
                    inject_error.append(
                        "Przeglądarka zawiesiła się przy starcie (Chromebook / SwiftShader).\n"
                        "Zabito proces Chrome — spróbuj ponownie lub «Install / update runtime»."
                    )
                    _kill_chrome("boot-watchdog")
                    break
                # Soft hosts: rare cover top-ups only — CDP every 0.45s stalls the main thread
                # and makes freeroam feel like ~1 FPS despite a high FPS counter in menus.
                if soft_host:
                    if int(time.time()) % 4 == 0:
                        try:
                            sess = cdp.CDPSession(port=port)
                            try:
                                sess.connect(timeout=1.5)
                                sess.evaluate(
                                    "try{if(window.__nfsu2NukeSiteChrome)window.__nfsu2NukeSiteChrome();}catch(e){};'w'",
                                    await_promise=False,
                                    timeout=0.8,
                                )
                            finally:
                                sess.close()
                        except Exception:
                            pass
                    time.sleep(1.2)
                else:
                    try:
                        sess = cdp.CDPSession(port=port)
                        try:
                            sess.connect(timeout=2.0)
                            sess.evaluate(
                                cdp._early_hide_js() + "; 'w'",
                                await_promise=False,
                                timeout=1.2,
                            )
                        finally:
                            sess.close()
                    except Exception:
                        pass
                    time.sleep(0.6)

            if inject_error and not playing:
                err = inject_error[0][:700]
                if re.search(
                    r"gpu-adapter|Graphics/WebGPU|Not ready|GPU-ADAPTER|zawiesi",
                    err,
                    re.I,
                ):
                    return False, (
                        "Gra nie wystartowała na Chromebooku / MX.\n\n"
                        "Plugin zastępuje lobby strony — nie powinieneś widzieć nfsu2.xyz.\n"
                        "Jeśli Chrome się zawiesza: Desktop ANGLE=swiftshader, "
                        "zaktualizuj runtime, uruchom Graj ponownie.\n\n"
                        f"Szczegóły: {err[:360]}"
                    )
                return False, "Start gry nieudany:\n" + err

            if playing or (inject_profile is False):
                # Freeroam up — NO CDP traffic (it stalls SwiftShader). Just wait for exit.
                while proc.poll() is None:
                    time.sleep(1.5)

            if inject_error and not playing:
                return False, "Start gry nieudany:\n" + inject_error[0][:700]
            return True, ""
    except FileNotFoundError:
        return False, _localize(30131, "Game runtime missing")
    except OSError as exc:
        return False, str(exc)
    finally:
        pass


def ensure_runtime_only() -> Tuple[bool, str]:
    ok, mode = engine.can_take_display()
    if not ok:
        return False, _localize(30132)
    try:
        path = engine.ensure_backend()
        return True, f"{path} ({mode})"
    except Exception as exc:
        return False, str(exc)
