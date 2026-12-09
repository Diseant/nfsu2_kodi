# -*- coding: utf-8 -*-
"""
GBM compat for LibreELEC Generic: after Kodi releases DRM, cage owns the
display and hosts the WebGPU game runtime (ozone-wayland) for nfsu2.xyz.
"""

from __future__ import annotations

import os
import platform
import shutil
import stat
import subprocess
import tarfile
import time
from typing import List, Optional, Tuple

from . import profile as profile_mod


def _addon_path_guess() -> str:
    try:
        import xbmcaddon

        return xbmcaddon.Addon().getAddonInfo("path")
    except Exception:
        return ""


def bundled_root(addon_path: str) -> str:
    return os.path.join(addon_path, "resources", "bin", "gbm-compat")


def bundled_tarball(addon_path: str) -> str:
    return os.path.join(addon_path, "resources", "bin", "gbm-compat-x86_64.tar.gz")


def staging_root() -> str:
    path = os.path.join(profile_mod.addon_data_dir(), "gbm-compat")
    os.makedirs(path, exist_ok=True)
    return path


def is_supported_arch() -> bool:
    return platform.machine().lower() in ("x86_64", "amd64")


def _chmod_tree(root: str) -> None:
    if not os.path.isdir(root):
        return
    for dirpath, _, files in os.walk(root):
        try:
            os.chmod(dirpath, 0o755)
        except OSError:
            pass
        for name in files:
            path = os.path.join(dirpath, name)
            try:
                if name == "cage" or ".so" in name:
                    os.chmod(path, 0o755)
                else:
                    mode = os.stat(path).st_mode
                    if mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
                        os.chmod(path, mode | 0o111)
            except OSError:
                pass


def _find_cage_in(root: str) -> Optional[str]:
    for path in (
        os.path.join(root, "bin", "cage"),
        os.path.join(root, "cage"),
        os.path.join(root, "usr", "bin", "cage"),
    ):
        if os.path.isfile(path):
            try:
                os.chmod(path, 0o755)
            except OSError:
                pass
            return path
    return None


def _copy_bundled(addon_path: str, dest: str) -> bool:
    src = bundled_root(addon_path)
    if not _find_cage_in(src):
        _chmod_tree(src)
    if not _find_cage_in(src):
        return False
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest)
    _chmod_tree(dest)
    return _find_cage_in(dest) is not None


def _extract_tarball(addon_path: str, dest: str) -> bool:
    tar_path = bundled_tarball(addon_path)
    try:
        from . import bootstrap

        tar_path = bootstrap.resolve_tarball(
            os.path.join(addon_path, "resources", "bin"),
            os.path.basename(tar_path) or "gbm-compat-x86_64.tar.gz",
        )
        if not bootstrap.is_usable_tarball(tar_path):
            return False
    except Exception:
        if not os.path.isfile(tar_path):
            return False
    parent = os.path.dirname(dest.rstrip(os.sep))
    os.makedirs(parent, exist_ok=True)
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            tf.extractall(parent)
    except (tarfile.TarError, OSError, EOFError):
        return False
    _chmod_tree(dest)
    return _find_cage_in(dest) is not None


def ensure(addon_path: Optional[str] = None) -> Tuple[bool, str]:
    """
    Locate cage for LibreELEC GBM handoff.
    On non-x86_64, soft-fail with a clear reason so desktop/CFT paths can continue
    (universal plugin — never hard-crash the menu because cage is LE x86_64 only).
    """
    addon_path = addon_path or _addon_path_guess()
    if not is_supported_arch():
        # Soft result — callers that need GBM treat ok=False; desktop ignores cage.
        return False, f"arch-unsupported:{platform.machine()}"

    # Prefer versioned bootstrap (extracts tarballs into addon_data)
    try:
        from . import bootstrap

        bootstrap.ensure_bootstrap(addon_path)
    except Exception:
        pass

    staged = staging_root()
    cage = _find_cage_in(staged)
    if cage:
        _chmod_tree(staged)
        return True, cage

    if addon_path and _copy_bundled(addon_path, staged):
        cage = _find_cage_in(staged)
        if cage:
            return True, cage

    if addon_path and _extract_tarball(addon_path, staged):
        cage = _find_cage_in(staged)
        if cage:
            return True, cage

    if addon_path:
        bundled = bundled_root(addon_path)
        _chmod_tree(bundled)
        cage = _find_cage_in(bundled)
        if cage:
            return True, cage

    which = shutil.which("cage")
    if which:
        return True, which

    return False, "no-cage"


def available(addon_path: str) -> Tuple[bool, str]:
    return ensure(addon_path)


def cage_binary(addon_path: str) -> Optional[str]:
    ok, detail = ensure(addon_path)
    return detail if ok else None


def lib_dir_for(cage: str) -> Optional[str]:
    root = os.path.dirname(os.path.dirname(os.path.abspath(cage)))
    lib = os.path.join(root, "lib")
    return lib if os.path.isdir(lib) else None


def prepare_env(
    addon_path: str,
    base: Optional[dict] = None,
    cage: Optional[str] = None,
    chrome_binary: Optional[str] = None,
) -> dict:
    env = dict(base or os.environ)
    if not cage:
        ok, c = ensure(addon_path)
        cage = c if ok else None
    # Self-bootstrap libs (gbm-compat + chrome-deps) then build LD_LIBRARY_PATH
    try:
        from . import bootstrap

        bootstrap.ensure_bootstrap(addon_path)
        env = bootstrap.apply_ld_path(env, addon_path, chrome_binary)
    except Exception:
        libs = lib_dir_for(cage) if cage else None
        if libs:
            prev = env.get("LD_LIBRARY_PATH", "")
            parts = [libs]
            for syslib in ("/usr/lib", "/usr/lib64", "/lib", "/lib64"):
                if os.path.isdir(syslib):
                    parts.append(syslib)
            if prev:
                parts.append(prev)
            env["LD_LIBRARY_PATH"] = ":".join(parts)

    # Dedicated runtime dir — /var/run is shared and a poor Wayland socket home.
    xdg = env.get("XDG_RUNTIME_DIR")
    if not xdg or xdg in ("/var/run", "/run", "/tmp") or not os.path.isdir(xdg):
        for candidate in ("/run/user/0", "/tmp/nfsu2-runtime"):
            if candidate == "/tmp/nfsu2-runtime" or (
                os.path.isdir(candidate) and os.access(candidate, os.W_OK)
            ):
                os.makedirs(candidate, mode=0o700, exist_ok=True)
                try:
                    os.chmod(candidate, 0o700)
                except OSError:
                    pass
                env["XDG_RUNTIME_DIR"] = candidate
                break

    env.setdefault("WLR_RENDERER", "gles2")
    env.setdefault("WLR_LIBINPUT_NO_DEVICES", "0")
    # LibreELEC has no seatd and no logind user session after kodi kill.
    # libseat "builtin" embeds seatd and can open /dev/dri as root.
    if shutil.which("seatd") or os.path.exists("/run/seatd.sock"):
        env["LIBSEAT_BACKEND"] = "seatd"
    else:
        env["LIBSEAT_BACKEND"] = "builtin"

    # Mesa RADV from plugin bootstrap (LibreELEC AMD only — never pin on Intel/NVIDIA).
    try:
        from . import bootstrap as _bootstrap

        env = _bootstrap.apply_ld_path(env, addon_path, chrome_binary)
    except Exception:
        pass
    # Prefer host Vulkan when the autodetection profile allows it; else GL.
    # Intel HD: never pin ANV — cage uses ANGLE GLES + Dawn OpenGLES WebGPU.
    if os.path.exists("/dev/dri/renderD128"):
        try:
            from . import runtime as runtime_mod

            vendor = runtime_mod.primary_gpu_vendor()
            angle = runtime_mod.preferred_angle()
            has_vk = runtime_mod.has_usable_vulkan()
            host_icd = runtime_mod.preferred_host_vulkan_icd()
            host_prof = runtime_mod.detect_host_profile()
            intel_hd = host_prof.name in ("intel_hd", "libreelec_intel_hd") or (
                not host_prof.enable_vulkan and vendor == "intel"
            )
        except Exception:
            vendor = ""
            angle = "vulkan"
            has_vk = True
            host_icd = None
            intel_hd = False
            host_prof = None
        if angle == "swiftshader":
            env["ANGLE_DEFAULT_PLATFORM"] = "swiftshader"
        elif intel_hd or angle == "gl" or not has_vk:
            env["ANGLE_DEFAULT_PLATFORM"] = "gl"
            if intel_hd:
                for key in ("VK_ICD_FILENAMES", "VK_DRIVER_FILES", "MESA_VK_DEVICE_SELECT"):
                    env.pop(key, None)
                host_icd = None
        else:
            env["ANGLE_DEFAULT_PLATFORM"] = "vulkan"
        if host_icd and angle != "swiftshader" and not intel_hd:
            env["VK_ICD_FILENAMES"] = host_icd
            env["VK_DRIVER_FILES"] = host_icd
        if intel_hd:
            env.pop("MESA_VK_DEVICE_SELECT", None)
        elif vendor == "amd" or (
            not vendor
            and (
                "radeon_icd" in (env.get("VK_ICD_FILENAMES") or "")
                or "vulkan-radeon" in (env.get("VK_ICD_FILENAMES") or "")
            )
        ):
            env.setdefault("MESA_VK_DEVICE_SELECT", "1002:*")
        elif vendor == "intel":
            env["MESA_VK_DEVICE_SELECT"] = "8086:*"
        else:
            env.pop("MESA_VK_DEVICE_SELECT", None)

    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    try:
        from . import runtime as runtime_mod

        env = runtime_mod.apply_cursor_hide_env(env)
    except Exception:
        env["WLR_NO_HARDWARE_CURSORS"] = "1"
        env["XCURSOR_THEME"] = "nfsu2-blank"
        env["XCURSOR_SIZE"] = "32"
    env["HOME"] = env.get("HOME") or (
        "/storage" if os.path.isdir("/storage") else os.path.expanduser("~")
    )
    return env


def build_cage_command(cage: str, chrome_args: List[str]) -> List[str]:
    return [cage, "-d", "--"] + list(chrome_args)


def ensure_executable(path: str) -> None:
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass


def run_cage_with_retry(
    cage: str,
    chrome_args: List[str],
    env: dict,
    *,
    attempts: int = 3,
    delay_s: float = 2.0,
) -> Tuple[subprocess.Popen, List[str]]:
    """
    Start cage+runtime. If DRM is still busy, wait and retry.
    Returns (proc, cmd). Caller waits on proc.
    """
    cmd = build_cage_command(cage, chrome_args)
    last_err = b""
    for i in range(1, attempts + 1):
        print(f"[compat] cage attempt {i}/{attempts}: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=env,
        )
        # Brief settle — if cage dies immediately, DRM was likely busy
        time.sleep(1.2)
        code = proc.poll()
        if code is None:
            return proc, cmd
        last_err = b""
        if proc.stderr:
            try:
                last_err = proc.stderr.read() or b""
            except Exception:
                pass
        msg = last_err.decode("utf-8", errors="replace")[-800:]
        print(f"[compat] cage exited early code={code}\n{msg}")
        if i < attempts:
            time.sleep(delay_s)
    # Return the last (failed) process so caller can still wait/log
    return proc, cmd


def write_session_script(
    *,
    dest: str,
    cage: str,
    chrome_args: List[str],
    addon_path: str,
) -> str:
    """Shell fallback: stop kodi → cage retry loop → start kodi."""
    # Infer chrome binary from args if present
    chrome_bin = None
    for a in chrome_args:
        if a.endswith("/chrome") or a.endswith("chrome"):
            chrome_bin = a
            break
    env = prepare_env(addon_path, {}, cage=cage, chrome_binary=chrome_bin)
    try:
        from . import runtime as runtime_mod

        env = runtime_mod.apply_cursor_hide_env(env)
    except Exception:
        pass
    ld = env.get("LD_LIBRARY_PATH", "")
    xdg = env.get("XDG_RUNTIME_DIR", "/tmp")
    wlr = env.get("WLR_RENDERER", "gles2")
    seat = env.get("LIBSEAT_BACKEND", "builtin")
    home = env.get("HOME", "/storage")
    xcursor_theme = env.get("XCURSOR_THEME", "nfsu2-blank")
    xcursor_path = env.get("XCURSOR_PATH", "/tmp/nfsu2-cursors")
    xcursor_size = env.get("XCURSOR_SIZE", "32")

    def q(s: str) -> str:
        return "'" + s.replace("'", "'\"'\"'") + "'"

    inner = " ".join(q(a) for a in build_cage_command(cage, chrome_args))
    log = os.path.join(profile_mod.addon_data_dir(), "engine", "engine.log")
    errf = os.path.join(profile_mod.addon_data_dir(), "engine", "last_error.txt")
    script = f"""#!/bin/sh
# nfsu2 LE Generic — DRM handoff game session
set +e
export HOME={q(home)}
export XDG_RUNTIME_DIR={q(xdg)}
export LD_LIBRARY_PATH={q(ld)}
export WLR_RENDERER={q(wlr)}
export WLR_LIBINPUT_NO_DEVICES=0
export LIBSEAT_BACKEND={q(seat)}
export WLR_NO_HARDWARE_CURSORS=1
export XCURSOR_THEME={q(xcursor_theme)}
export XCURSOR_PATH={q(xcursor_path)}
export XCURSOR_SIZE={q(xcursor_size)}
export PULSE_LATENCY_MSEC=60
export PIPEWIRE_LATENCY=2880/48000
unset DISPLAY
unset WAYLAND_DISPLAY

LOG={q(log)}
ERR={q(errf)}
mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1
echo "[compat] session start $(date -Iseconds 2>/dev/null || date)"
echo "[compat] cage={cage}"

restore_kodi() {{
  echo "[compat] restore_kodi" >>"$LOG"
  if command -v systemctl >/dev/null 2>&1; then
    systemctl start kodi >/dev/null 2>&1 || true
  fi
}}
trap restore_kodi EXIT INT TERM HUP

if command -v systemctl >/dev/null 2>&1; then
  systemctl stop kodi >/dev/null 2>&1
  # DRM release — Kodi may hold the device briefly
  sleep 4
fi

CODE=1
i=1
while [ "$i" -le 3 ]; do
  echo "[compat] cage try $i/3"
  {inner}
  CODE=$?
  echo "[compat] cage try $i exit $CODE"
  if [ "$CODE" -eq 0 ]; then
    break
  fi
  i=$((i+1))
  sleep 2
done

if [ "$CODE" -ne 0 ]; then
  echo "cage/runtime failed (exit $CODE). See engine.log" >"$ERR"
else
  rm -f "$ERR"
fi

# trap EXIT starts kodi
exit $CODE
"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(script)
    os.chmod(dest, 0o755)
    return dest


def diagnose(addon_path: Optional[str] = None) -> str:
    addon_path = addon_path or _addon_path_guess()
    ok, detail = ensure(addon_path)
    return (
        f"arch={platform.machine()} storage={os.path.isdir('/storage')} "
        f"compat_ok={ok} cage={detail}"
    )
