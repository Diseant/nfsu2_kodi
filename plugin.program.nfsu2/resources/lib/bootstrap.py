# -*- coding: utf-8 -*-
"""
Self-bootstrap for LibreELEC: materialize gbm-compat + chrome-deps into
addon_data on first Play (and whenever BOOTSTRAP_VERSION changes).
No manual SSH / copy required after zip install.
"""

from __future__ import annotations

import os
import shutil
import tarfile
from typing import List, Optional, Tuple

from . import profile as profile_mod

BOOTSTRAP_VERSION = "1.7.38"


def _addon_path() -> str:
    try:
        import xbmcaddon

        return xbmcaddon.Addon().getAddonInfo("path")
    except Exception:
        return ""


def bin_dir(addon_path: Optional[str] = None) -> str:
    return os.path.join(addon_path or _addon_path(), "resources", "bin")


def staged_root() -> str:
    path = os.path.join(profile_mod.addon_data_dir(), "bootstrap")
    os.makedirs(path, exist_ok=True)
    return path


def marker_path() -> str:
    return os.path.join(staged_root(), "VERSION")


def gbm_staging() -> str:
    return os.path.join(profile_mod.addon_data_dir(), "gbm-compat")


def chrome_deps_staging() -> str:
    return os.path.join(profile_mod.addon_data_dir(), "chrome-deps")


def vulkan_staging() -> str:
    """Mesa RADV (libvulkan_radeon) for LibreELEC — stock LE has no Vulkan ICD."""
    return os.path.join(profile_mod.addon_data_dir(), "vulkan-radeon")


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
            except OSError:
                pass


def _extract_tar(tar_path: str, dest_parent: str, expected_top: str) -> bool:
    if not os.path.isfile(tar_path):
        return False
    dest = os.path.join(dest_parent, expected_top)
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest_parent, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tf:
        tf.extractall(dest_parent)
    _chmod_tree(dest)
    return os.path.isdir(dest)


def _copy_tree(src: str, dest: str) -> bool:
    if not os.path.isdir(src):
        return False
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest)
    _chmod_tree(dest)
    return os.path.isdir(dest)


def needs_refresh() -> bool:
    mp = marker_path()
    if not os.path.isfile(mp):
        return True
    try:
        with open(mp, "r", encoding="utf-8") as fh:
            return fh.read().strip() != BOOTSTRAP_VERSION
    except OSError:
        return True


def ensure_bootstrap(addon_path: Optional[str] = None) -> Tuple[bool, str]:
    """
    Materialize gbm-compat + chrome-deps under addon_data.
    Returns (ok, message).
    """
    addon_path = addon_path or _addon_path()
    bdir = bin_dir(addon_path)
    refresh = needs_refresh()

    gbm_ok = os.path.isfile(os.path.join(gbm_staging(), "bin", "cage"))
    deps_ok = os.path.isdir(chrome_deps_staging()) and any(
        n.endswith(".so") or ".so." in n for n in os.listdir(chrome_deps_staging())
    )
    vk_lib = os.path.join(vulkan_staging(), "lib", "libvulkan_radeon.so")
    vk_ok = os.path.isfile(vk_lib)

    # Arch-aware tarball names (x86_64 shipped; aarch64 optional if added later)
    try:
        import platform as _plat

        _mach = _plat.machine().lower()
    except Exception:
        _mach = "x86_64"
    if _mach in ("aarch64", "arm64"):
        _arch = "aarch64"
    elif _mach.startswith("arm"):
        _arch = "armv7"
    else:
        _arch = "x86_64"

    if refresh or not gbm_ok:
        tar = os.path.join(bdir, f"gbm-compat-{_arch}.tar.gz")
        if not os.path.isfile(tar):
            tar = os.path.join(bdir, "gbm-compat-x86_64.tar.gz")
        src = os.path.join(bdir, "gbm-compat")
        parent = profile_mod.addon_data_dir()
        if not _extract_tar(tar, parent, "gbm-compat"):
            if not _copy_tree(src, gbm_staging()):
                if _arch != "x86_64":
                    # ARM appliances: cage tarball may be absent — soft until desktop
                    gbm_ok = False
                else:
                    return False, f"gbm-compat missing (no tarball at {tar})"
        cage = os.path.join(gbm_staging(), "bin", "cage")
        if os.path.isfile(cage):
            try:
                os.chmod(cage, 0o755)
            except OSError:
                pass
        gbm_ok = os.path.isfile(cage)

    if refresh or not deps_ok:
        tar = os.path.join(bdir, f"chrome-deps-{_arch}.tar.gz")
        if not os.path.isfile(tar):
            tar = os.path.join(bdir, "chrome-deps-x86_64.tar.gz")
        src = os.path.join(bdir, "chrome-deps")
        parent = profile_mod.addon_data_dir()
        # Only extract x86_64 deps on x86_64 — wrong-arch .so breaks CFT
        if _arch == "x86_64" or os.path.isfile(os.path.join(bdir, f"chrome-deps-{_arch}.tar.gz")):
            if not _extract_tar(tar, parent, "chrome-deps"):
                if not _copy_tree(src, chrome_deps_staging()):
                    deps_ok = False
                else:
                    deps_ok = True
            else:
                deps_ok = True
        else:
            deps_ok = False  # ARM: rely on system libs / CFT bundled

    if refresh or not vk_ok:
        tar = os.path.join(bdir, f"vulkan-radeon-{_arch}.tar.gz")
        if not os.path.isfile(tar):
            tar = os.path.join(bdir, "vulkan-radeon-x86_64.tar.gz")
        parent = profile_mod.addon_data_dir()
        # Only ship RADV on matching arch
        use_vk = _arch == "x86_64" or os.path.isfile(
            os.path.join(bdir, f"vulkan-radeon-{_arch}.tar.gz")
        )
        if use_vk and os.path.isfile(tar):
            dest = vulkan_staging()
            if os.path.isdir(dest):
                shutil.rmtree(dest, ignore_errors=True)
            os.makedirs(dest, exist_ok=True)
            try:
                with tarfile.open(tar, "r:gz") as tf:
                    tf.extractall(dest)
                _chmod_tree(dest)
            except OSError as exc:
                return False, f"vulkan-radeon extract failed: {exc}"
            # Rewrite ICD library_path to absolute so the loader finds RADV
            icd = os.path.join(dest, "icd.d", "radeon_icd.json")
            lib = os.path.join(dest, "lib", "libvulkan_radeon.so")
            if os.path.isfile(icd) and os.path.isfile(lib):
                try:
                    import json

                    with open(icd, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    data.setdefault("ICD", {})["library_path"] = lib
                    with open(icd, "w", encoding="utf-8") as fh:
                        json.dump(data, fh)
                except Exception:
                    pass
            vk_ok = os.path.isfile(lib)

    try:
        with open(marker_path(), "w", encoding="utf-8") as fh:
            fh.write(BOOTSTRAP_VERSION + "\n")
    except OSError:
        pass

    # Desktop (MX/X11/Wayland): cage is LE-only — missing cage is OK when a display exists
    try:
        from . import runtime as runtime_mod

        desktop = runtime_mod.has_display() and not (
            os.path.isdir("/storage/.kodi") and not runtime_mod.has_x11() and not runtime_mod.has_wayland()
        )
    except Exception:
        desktop = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

    if not gbm_ok and not desktop:
        return False, "cage binary missing after bootstrap (LibreELEC GBM needs gbm-compat)"
    return True, (
        f"bootstrap {BOOTSTRAP_VERSION} gbm={gbm_ok} chrome_deps={deps_ok} "
        f"vulkan_radeon={vk_ok} desktop={desktop}"
    )


def library_paths(addon_path: Optional[str] = None, chrome_binary: Optional[str] = None) -> List[str]:
    """Ordered LD_LIBRARY_PATH parts for cage + chrome on LibreELEC."""
    addon_path = addon_path or _addon_path()
    parts: List[str] = []
    if chrome_binary:
        cdir = os.path.dirname(os.path.abspath(chrome_binary))
        if os.path.isdir(cdir):
            parts.append(cdir)
    for p in (
        os.path.join(vulkan_staging(), "lib"),
        chrome_deps_staging(),
        os.path.join(bin_dir(addon_path), "chrome-deps"),
        os.path.join(gbm_staging(), "lib"),
        os.path.join(bin_dir(addon_path), "gbm-compat", "lib"),
        "/usr/lib",
        "/usr/lib64",
        "/lib",
        "/lib64",
    ):
        if p and os.path.isdir(p) and p not in parts:
            parts.append(p)
    return parts


def apply_ld_path(
    env: dict,
    addon_path: Optional[str] = None,
    chrome_binary: Optional[str] = None,
    *,
    prefer_swiftshader: bool = False,
) -> dict:
    parts = library_paths(addon_path, chrome_binary)
    prev = env.get("LD_LIBRARY_PATH", "")
    if prev:
        for p in prev.split(":"):
            if p and p not in parts:
                parts.append(p)
    env["LD_LIBRARY_PATH"] = ":".join(parts)
    if prefer_swiftshader:
        # Chromebook / software path — CFT SwiftShader ICD, not RADV
        try:
            from . import runtime as runtime_mod

            soft = runtime_mod.swiftshader_icd_path(chrome_binary)
            if soft:
                env["VK_ICD_FILENAMES"] = soft
                env["VK_DRIVER_FILES"] = soft
                return env
        except Exception:
            pass
    # Mesa RADV ICD for WebGPU (LibreELEC Generic has none)
    icd = os.path.join(vulkan_staging(), "icd.d", "radeon_icd.json")
    if os.path.isfile(icd):
        env["VK_ICD_FILENAMES"] = icd
        # Prefer our RADV over Chrome's bundled SwiftShader
        env["VK_DRIVER_FILES"] = icd
    return env
