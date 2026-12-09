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
        try:
            soft = runtime.is_chromebook() or runtime.needs_software_gpu()
            time.sleep(0.8 if soft else 1.5)
            if inject_profile:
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
            else:
                # Other ports (e.g. nfsmwo): navigate + force hide cursor/scrollbars only.
                result = cdp.navigate_kiosk_session(
                    port,
                    navigate_url=url,
                    timeout=40.0 if soft else 70.0,
                )
            xbmc.log(f"[nfsu2-engine] CDP result: {str(result)[:500]}", xbmc.LOGINFO)
            text = str(result or "")
            inject_state["result"] = text
            if not inject_profile:
                # Generic port: treat successful navigate as playing for watchdog.
                if "navigated" in text or "kiosk-ready" in text or "ok" in text.lower():
                    inject_state["playing"] = True
                inject_state["done"] = True
                return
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
            # Desktop: prefer validated system Chrome (host Mesa/Vulkan). Else CFT.
            # Never keep broken system chromium — validate_runtime gates it.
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
                    and not runtime.allow_system_runtime()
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
                    # resolve → system Chrome (desktop) / cached CFT / download
                    use_backend = runtime.ensure_runtime(force_download=False)
                # Refuse broken auto-picked system chromium; keep healthy system Chrome.
                if (
                    use_backend
                    and not runtime.is_bundled_cft(use_backend)
                    and use_backend != cfg
                    and not runtime.allow_system_runtime()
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

            # Autodetect: Intel HD → ANGLE GLES + Dawn OpenGLES; Iris/AMD/NVIDIA → Vulkan;
            # Chromebook → soft. Desktop DRM never takes SwiftShader.
            try:
                host_prof = runtime.log_host_profile()
            except Exception:
                host_prof = None
            angle_mode = runtime.preferred_angle()
            desktop_hw = False
            intel_hd_boot = False
            try:
                desktop_hw = runtime.is_desktop_hardware_host()
            except Exception:
                desktop_hw = (
                    runtime.is_desktop_host()
                    and not runtime.is_chromebook()
                    and not runtime.needs_software_gpu()
                )
            try:
                intel_hd_boot = runtime.is_intel_hd_class()
            except Exception:
                intel_hd_boot = False
            if desktop_hw and angle_mode == "swiftshader":
                angle_mode = "gl"
            gl_modes = (
                runtime.hardware_gl_modes(intel_hd=intel_hd_boot)
                if (desktop_hw or intel_hd_boot) and angle_mode in ("gl", "opengl")
                else ([""] if angle_mode == "vulkan" else [""])
            )
            gl_mode = gl_modes[0] if gl_modes else ""
            xbmc.log(
                f"[nfsu2-engine] WebGPU angle={angle_mode} gl_mode={gl_mode or '-'} "
                f"profile={getattr(host_prof, 'name', '-')} "
                f"vk={runtime.has_usable_vulkan()} "
                f"host_icd={runtime.preferred_host_vulkan_icd() or '-'} "
                f"system_chrome={runtime.allow_system_runtime()} "
                f"chromebook={runtime.is_chromebook()} drm={runtime.has_drm_gpu()}",
                xbmc.LOGINFO,
            )
            try:
                engine.append_engine_log(
                    f"[nfsu2] launch angle={angle_mode} gl_mode={gl_mode or '-'} "
                    f"profile={getattr(host_prof, 'name', '-')} "
                    f"force_hw={int(bool(desktop_hw or intel_hd_boot))}"
                )
            except Exception:
                pass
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
                backend,
                url,
                port=port,
                kiosk=kiosk,
                ozone=ozone,
                angle=angle_mode,
                gl_mode=gl_mode,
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

            def _fail_loud(text: str) -> Tuple[bool, str]:
                try:
                    engine.write_last_error(text)
                    engine.append_engine_log(f"[nfsu2] last_error: {(text or '')[:400]}")
                except Exception:
                    pass
                return False, text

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
                                "\nNo stderr — check host Mesa (i965/iris), system Chrome, "
                                "and that chrome-deps is not on LD_LIBRARY_PATH."
                            )
                        logp = _write_err_log(msg)
                        if logp:
                            msg += f"\n\nLog: {logp}"
                        return None, msg
                    if tick % 5 == 0:
                        _splash(_localize(30188, "Starting Chrome / WebGPU…"))
                return proc_local, None

            proc, fail = _start_and_check(args, f"{angle_mode}/{gl_mode or '-'}")
            if fail:
                low = fail.lower()
                # 1) Force CFT if system/broken libs
                need_cft = (
                    "symbol lookup" in low
                    or "error while loading shared libraries" in low
                    or "code 127" in low
                    or not runtime.is_bundled_cft(backend)
                )
                if need_cft and not desktop_hw:
                    xbmc.log(
                        f"[nfsu2-engine] retry forced CFT after: {fail[:280]}",
                        xbmc.LOGWARNING,
                    )
                    _splash(_localize(30184, "Downloading Chrome for Testing…"))
                    try:
                        backend = runtime.ensure_runtime(force_download=True)
                        ozone = _desktop_ozone()
                        args = runtime.build_launch_args(
                            backend,
                            url,
                            port=port,
                            kiosk=kiosk,
                            ozone=ozone,
                            angle=angle_mode,
                            gl_mode=gl_mode,
                        )
                    except Exception as exc:
                        return _fail_loud(f"{fail}\n\nCFT retry failed:\n{exc}")
                    proc, fail = _start_and_check(args, f"{angle_mode}/{gl_mode or '-'}")
                elif need_cft and desktop_hw and not runtime.is_bundled_cft(backend):
                    # Desktop HW: one CFT attempt only if system Chrome died on missing libs;
                    # still strip chrome-deps via bootstrap LD path.
                    xbmc.log(
                        f"[nfsu2-engine] desktop HW: retry CFT after: {fail[:280]}",
                        xbmc.LOGWARNING,
                    )
                    try:
                        backend = runtime.ensure_runtime(force_download=True)
                        ozone = _desktop_ozone()
                        args = runtime.build_launch_args(
                            backend,
                            url,
                            port=port,
                            kiosk=kiosk,
                            ozone=ozone,
                            angle=angle_mode,
                            gl_mode=gl_mode,
                        )
                    except Exception as exc:
                        return _fail_loud(f"{fail}\n\nCFT retry failed:\n{exc}")
                    proc, fail = _start_and_check(args, f"{angle_mode}/{gl_mode or '-'}")

                # 2) Fallback: vulkan → gl (HW); GL mode retry ANGLE→desktop; never soft on desktop.
                chain = []
                if angle_mode == "vulkan":
                    chain = ["gl"] if desktop_hw else ["gl", "swiftshader"]
                elif angle_mode == "gl":
                    chain = [] if (desktop_hw or intel_hd_boot) else ["swiftshader"]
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
                    if next_angle == "gl" and (desktop_hw or intel_hd_boot):
                        gl_modes = runtime.hardware_gl_modes(intel_hd=intel_hd_boot)
                        gl_mode = gl_modes[0] if gl_modes else "angle-gles"
                    else:
                        gl_mode = ""
                    args = runtime.build_launch_args(
                        backend,
                        url,
                        port=port,
                        kiosk=kiosk,
                        ozone=ozone,
                        angle=next_angle,
                        gl_mode=gl_mode,
                    )
                    proc, fail = _start_and_check(args, f"{next_angle}/{gl_mode or '-'}")

                # 3) Desktop HW: one alternate GL mode if primary ANGLE/GL failed to start
                if fail and (desktop_hw or intel_hd_boot) and angle_mode == "gl" and len(gl_modes) > 1:
                    alt = gl_modes[1]
                    xbmc.log(
                        f"[nfsu2-engine] retry gl_mode={alt} after: {fail[:240]}",
                        xbmc.LOGWARNING,
                    )
                    _splash(_localize(30192, "Retry Chrome (ANGLE {0})…").replace("{0}", alt))
                    gl_mode = alt
                    args = runtime.build_launch_args(
                        backend,
                        url,
                        port=port,
                        kiosk=kiosk,
                        ozone=ozone,
                        angle=angle_mode,
                        gl_mode=gl_mode,
                    )
                    proc, fail = _start_and_check(args, f"{angle_mode}/{gl_mode}")

                if fail:
                    xbmc.log(f"[nfsu2-engine] desktop chrome died: {fail}", xbmc.LOGERROR)
                    hint = ""
                    if (not desktop_hw) and (
                        runtime.is_chromebook() or "swiftshader" in low
                    ):
                        hint = (
                            "\n\nChromebook / słabe GPU: wtyczka próbuje SwiftShader "
                            "(software). Ustaw «Desktop ANGLE» = swiftshader i upewnij się, "
                            "że CFT jest w addon_data/runtime."
                        )
                    return _fail_loud(fail + hint)

            # Verify WebGPU / GPU renderer before inject.
            # Desktop DRM: hardware Intel/Mesa only — soft renderer → one GL retry then fail loud.
            _splash(_localize(30193, "Checking WebGPU…"))
            gpu_info = ""
            try:
                time.sleep(1.2)
                gpu_info = cdp.probe_gpu(port, timeout=18.0)
                xbmc.log(f"[nfsu2-engine] WebGPU probe: {gpu_info[:500]}", xbmc.LOGINFO)
            except Exception as exc:
                gpu_info = f"gpu-probe-failed:{exc}"
                xbmc.log(f"[nfsu2-engine] WebGPU probe error: {exc}", xbmc.LOGWARNING)
            try:
                engine.append_engine_log(
                    f"[nfsu2] gpu_probe gl_mode={gl_mode or '-'} angle={angle_mode} "
                    f"{(gpu_info or '')[:500]}"
                )
            except Exception:
                pass

            soft_needed = (
                runtime.is_chromebook()
                or runtime.needs_software_gpu()
                or angle_mode == "swiftshader"
            ) and not desktop_hw

            def _probe_json(info: str) -> dict:
                return cdp.parse_gpu_probe(info)

            def _is_software_renderer(info: str) -> bool:
                # Match renderer/vendor identity only — never whole JSON
                # (probe always includes key "swiftshader": false → false soft=1).
                return cdp.is_software_gpu_probe(info)

            def _is_swiftshader_probe(info: str) -> bool:
                return _is_software_renderer(info)

            def _has_hw_gl(info: str) -> bool:
                return cdp.is_hardware_gl_probe(info)

            def _adapter_ok(info: str) -> bool:
                """True when requestAdapter succeeded on a non-soft adapter."""
                if not info or info.startswith("gpu-probe-failed"):
                    return False
                g = _probe_json(info)
                if g:
                    if g.get("webgpu") is False:
                        return False
                    # Soft renderer on desktop = not OK (unplayable freeroam)
                    if desktop_hw and _is_software_renderer(info):
                        return False
                    return g.get("adapter") is True
                low = info.lower()
                if desktop_hw and _is_software_renderer(info):
                    return False
                if '"adapter": true' in low or '"adapter":true' in low:
                    return True
                if '"adapter": false' in low or '"adapter":false' in low or '"webgpu": false' in low:
                    return False
                return False

            def _log_gpu_verdict(info: str, *, ok: bool, note: str = "") -> None:
                g = _probe_json(info)
                gl_r = (g.get("glRenderer") or g.get("renderer") or "") if g else ""
                adapter_name = (g.get("adapterName") or "") if g else ""
                vendor = (g.get("vendor") or "") if g else ""
                soft = _is_software_renderer(info)
                adapter = g.get("adapter") if g else None
                webgpu = g.get("webgpu") if g else None
                line = (
                    f"[nfsu2] gpu_verify ok={int(ok)} soft={int(soft)} "
                    f"adapter={adapter if adapter is not None else '-'} "
                    f"webgpu={webgpu if webgpu is not None else '-'} "
                    f"vendor={vendor or '-'} gl={gl_r or '-'} "
                    f"webgpu_adapter={adapter_name or '-'} "
                    f"gl_mode={gl_mode or '-'} {note}"
                ).strip()
                xbmc.log(line, xbmc.LOGINFO if ok and not soft else xbmc.LOGWARNING)
                try:
                    engine.append_engine_log(line)
                except Exception:
                    pass

            adapter_ok = _adapter_ok(gpu_info)
            hw_gl = _has_hw_gl(gpu_info)
            # Desktop: true soft (SwiftShader/llvmpipe) → hard fail / GL retry.
            # Hardware Intel/Mesa GL with missing WebGPU adapter → continue (compat
            # shim / game path); do NOT refuse as "Software renderer refused".
            if desktop_hw and _is_software_renderer(gpu_info) and not hw_gl:
                adapter_ok = False
                _log_gpu_verdict(gpu_info, ok=False, note="software-renderer-detected")
            elif desktop_hw and not adapter_ok:
                if hw_gl or gpu_info.startswith("gpu-probe-failed") or not _probe_json(gpu_info):
                    xbmc.log(
                        "[nfsu2-engine] desktop WebGPU adapter missing/flaky but "
                        "hardware GL present — continuing (no SwiftShader fallback)",
                        xbmc.LOGWARNING,
                    )
                    adapter_ok = True
                    note = (
                        "hw-gl-continue-without-adapter"
                        if hw_gl
                        else "probe-inconclusive-continue-hw"
                    )
                    _log_gpu_verdict(gpu_info, ok=True, note=note)
                else:
                    _log_gpu_verdict(gpu_info, ok=False, note="adapter-missing")
            else:
                _log_gpu_verdict(gpu_info, ok=adapter_ok)

            def _gpu_fail_pl(info: str, mode: str) -> str:
                icd = runtime.swiftshader_icd_path(backend) or "(brak — zainstaluj runtime)"
                if desktop_hw or intel_hd_boot:
                    try:
                        prof_name = runtime.detect_host_profile().name
                    except Exception:
                        prof_name = "-"
                    host = runtime.preferred_host_vulkan_icd() or "(none)"
                    g = _probe_json(info)
                    gl_r = (g.get("glRenderer") or g.get("renderer") if g else None) or "-"
                    adapter_name = (g.get("adapterName") if g else None) or "-"
                    soft = _is_software_renderer(info)
                    if soft:
                        headline = (
                            "Hardware GPU / WebGPU required — software renderer refused.\n\n"
                            "Detected a software GPU (SwiftShader / llvmpipe / softpipe), "
                            "not Intel/Mesa hardware.\n"
                            "Autodetect will not fall back to SwiftShader on desktop DRM.\n\n"
                        )
                    else:
                        headline = (
                            "Hardware GPU context missing after ANGLE retries.\n\n"
                            "WebGPU adapter stayed unavailable and no Intel/Mesa GL "
                            "renderer was reported.\n\n"
                        )
                    return (
                        headline
                        + "Check:\n"
                        "1. Install google-chrome or chromium (system Chrome preferred)\n"
                        "2. Host Mesa Intel driver (i965/iris) — leave «Desktop ANGLE» on auto\n"
                        "3. Runtime → Install / update game runtime\n"
                        "4. Runtime → Show last game error / engine.log\n\n"
                        f"Profile: {prof_name}\nANGLE: {mode}\ngl_mode: {gl_mode or '-'}\n"
                        f"Host ICD: {host}\nGL renderer: {gl_r}\n"
                        f"WebGPU adapter: {adapter_name}\n"
                        f"Probe: {(info or '')[:280]}"
                    )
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

            def _retry_hw_gl(next_gl: str, reason: str) -> bool:
                """Kill Chrome, relaunch with alternate hardware GL mode, re-probe."""
                nonlocal proc, args, gpu_info, adapter_ok, gl_mode, fail
                xbmc.log(
                    f"[nfsu2-engine] HW GL retry gl_mode={next_gl} reason={reason[:160]}",
                    xbmc.LOGWARNING,
                )
                try:
                    engine.append_engine_log(
                        f"[nfsu2] hw_gl_retry from={gl_mode or '-'} to={next_gl} "
                        f"reason={reason[:200]}"
                    )
                except Exception:
                    pass
                try:
                    proc.terminate()
                    time.sleep(0.8)
                except Exception:
                    pass
                gl_mode = next_gl
                args = runtime.build_launch_args(
                    backend,
                    url,
                    port=port,
                    kiosk=kiosk,
                    ozone=ozone,
                    angle=angle_mode if angle_mode != "swiftshader" else "gl",
                    gl_mode=gl_mode,
                )
                proc, fail = _start_and_check(args, f"gl/{gl_mode}")
                if fail:
                    return False
                try:
                    time.sleep(1.4)
                    gpu_info = cdp.probe_gpu(port, timeout=20.0)
                    xbmc.log(
                        f"[nfsu2-engine] HW retry probe ({gl_mode}): {gpu_info[:500]}",
                        xbmc.LOGINFO,
                    )
                except Exception as exc:
                    gpu_info = f"gpu-probe-failed:{exc}"
                adapter_ok = _adapter_ok(gpu_info)
                if desktop_hw and _is_software_renderer(gpu_info) and not _has_hw_gl(gpu_info):
                    adapter_ok = False
                elif desktop_hw and not adapter_ok:
                    if (
                        _has_hw_gl(gpu_info)
                        or gpu_info.startswith("gpu-probe-failed")
                        or not _probe_json(gpu_info)
                    ):
                        adapter_ok = True
                _log_gpu_verdict(gpu_info, ok=adapter_ok, note=f"after-retry-{gl_mode}")
                try:
                    engine.append_engine_log(
                        f"[nfsu2] gpu_probe_retry gl_mode={gl_mode} {(gpu_info or '')[:500]}"
                    )
                except Exception:
                    pass
                return adapter_ok

            # True software renderer on desktop → one alternate hardware GL mode, then fail loud.
            if (
                desktop_hw
                and _is_software_renderer(gpu_info)
                and not _has_hw_gl(gpu_info)
                and angle_mode in ("gl", "vulkan", "opengl")
                and len(gl_modes) > 1
                and gl_mode == gl_modes[0]
            ):
                if angle_mode == "vulkan":
                    angle_mode = "gl"
                _retry_hw_gl(gl_modes[1], "software-renderer")

            # Hardware path without adapter → retry GL only; SwiftShader only on soft hosts.
            if not adapter_ok and angle_mode != "swiftshader":
                force_chain = []
                if angle_mode == "vulkan":
                    force_chain = ["gl"] if desktop_hw else ["gl", "swiftshader"]
                elif angle_mode == "gl":
                    force_chain = [] if desktop_hw else ["swiftshader"]
                for next_angle in force_chain:
                    xbmc.log(
                        f"[nfsu2-engine] WebGPU adapter missing on {angle_mode} — "
                        f"force retry ANGLE={next_angle}",
                        xbmc.LOGWARNING,
                    )
                    try:
                        proc.terminate()
                        time.sleep(0.8)
                    except Exception:
                        pass
                    angle_mode = next_angle
                    if next_angle == "gl" and (desktop_hw or intel_hd_boot):
                        gl_modes = runtime.hardware_gl_modes(intel_hd=intel_hd_boot)
                        gl_mode = gl_modes[0] if gl_modes else "angle-gles"
                    args = runtime.build_launch_args(
                        backend,
                        url,
                        port=port,
                        kiosk=kiosk,
                        ozone=ozone,
                        angle=angle_mode,
                        gl_mode=gl_mode,
                    )
                    proc, fail = _start_and_check(args, f"{angle_mode}/{gl_mode or '-'}")
                    if fail:
                        if next_angle == force_chain[-1]:
                            return _fail_loud(fail + "\n\n" + _gpu_fail_pl(fail, angle_mode))
                        continue
                    try:
                        time.sleep(1.4)
                        gpu_info = cdp.probe_gpu(port, timeout=20.0)
                        xbmc.log(
                            f"[nfsu2-engine] force WebGPU probe ({angle_mode}): {gpu_info[:500]}",
                            xbmc.LOGINFO,
                        )
                    except Exception as exc:
                        gpu_info = f"gpu-probe-failed:{exc}"
                        xbmc.log(f"[nfsu2-engine] force probe: {exc}", xbmc.LOGWARNING)
                    adapter_ok = _adapter_ok(gpu_info)
                    if desktop_hw and _is_software_renderer(gpu_info) and not _has_hw_gl(gpu_info):
                        adapter_ok = False
                        if len(gl_modes) > 1 and gl_mode == gl_modes[0]:
                            _retry_hw_gl(gl_modes[1], "soft-after-angle-retry")
                    elif desktop_hw and not adapter_ok:
                        if _has_hw_gl(gpu_info) or not _probe_json(gpu_info):
                            adapter_ok = True
                    if adapter_ok:
                        break

            # Soft/Chromebook still no adapter → clear Polish error, never open lobby
            if not adapter_ok and soft_needed:
                try:
                    proc.terminate()
                except Exception:
                    pass
                return _fail_loud(_gpu_fail_pl(gpu_info, angle_mode))

            if not adapter_ok and desktop_hw:
                try:
                    proc.terminate()
                except Exception:
                    pass
                return _fail_loud(_gpu_fail_pl(gpu_info, angle_mode))

            if not adapter_ok:
                # Chromebook / no-DRM only — never on Fedora desktop Intel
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
                    return _fail_loud(_gpu_fail_pl(fail, angle_mode))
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
                    return _fail_loud(_gpu_fail_pl(gpu_info, angle_mode))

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
            _cover_tick = 0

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
                            or _localize(30322, "Freeroam did not start (inject timeout).")
                        )
                    _kill_chrome("no-freeroam")
                    break
                if time.time() > boot_deadline:
                    inject_error.append(
                        _localize(
                            30323,
                            "The browser hung while starting (Chromebook / SwiftShader).\n"
                            "Chrome was stopped — try again, or use Install / update runtime.",
                        )
                    )
                    _kill_chrome("boot-watchdog")
                    break
                # Cover top-ups: NEVER re-evaluate full _early_hide_js every tick —
                # CSS remount storms drop desktop freeroam to ~1 FPS. Light nuke only.
                _cover_tick += 1
                if _cover_tick == 1 or _cover_tick % 5 == 0:
                    try:
                        sess = cdp.CDPSession(port=port)
                        try:
                            sess.connect(timeout=1.5)
                            sess.evaluate(
                                "try{if(window.__nfsu2NukeSiteChrome)window.__nfsu2NukeSiteChrome();"
                                "else if(window.__nfsu2CoverUntilGame){"
                                "document.documentElement.classList.add('nfsu2-gameonly','nfsu2-cover');}"
                                "}catch(e){};'w'",
                                await_promise=False,
                                timeout=0.8,
                            )
                        finally:
                            sess.close()
                    except Exception:
                        pass
                time.sleep(1.4 if soft_host else 1.0)

            if inject_error and not playing:
                err = inject_error[0][:700]
                if re.search(
                    r"gpu-adapter|Graphics/WebGPU|Not ready|GPU-ADAPTER|zawiesi",
                    err,
                    re.I,
                ):
                    return False, _localize(
                        30324,
                        "The game did not start on this Chromebook / MX.\n\n"
                        "The plugin replaces the site lobby — you should not see nfsu2.xyz.\n"
                        "If Chrome hangs: set Desktop ANGLE to swiftshader, update the runtime, "
                        "then Play again.\n\nDetails: {0}",
                    ).replace("{0}", err[:360])
                return False, _localize(30325, "Game start failed:\n") + err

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
