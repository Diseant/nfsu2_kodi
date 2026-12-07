# -*- coding: utf-8 -*-
"""
Self-bootstrap for LibreELEC: materialize gbm-compat + chrome-deps into
addon_data on first Play (and whenever BOOTSTRAP_VERSION changes).
No manual SSH / copy required after zip install.

Universal: if bundled *.tar.gz are missing or are Git LFS pointer stubs
(e.g. source clone without `git lfs pull`), download real archives from
the Diseant GitHub release that matches this addon version.
"""

from __future__ import annotations

import os
import shutil
import tarfile
from typing import List, Optional, Tuple
from urllib.request import Request, urlopen

from . import profile as profile_mod

BOOTSTRAP_VERSION = "1.7.39"

# Official Diseant release assets (real gzip tarballs, not LFS pointers)
_BOOTSTRAP_RELEASE_TAG = f"v{BOOTSTRAP_VERSION}"
_BOOTSTRAP_DOWNLOAD_BASE = (
    f"https://github.com/Diseant/nfsu2_kodi/releases/download/{_BOOTSTRAP_RELEASE_TAG}"
)
# Fallback when a fresh tag is not published yet — last known full release
_BOOTSTRAP_FALLBACK_TAG = "v1.7.38"
_BOOTSTRAP_FALLBACK_BASE = (
    f"https://github.com/Diseant/nfsu2_kodi/releases/download/{_BOOTSTRAP_FALLBACK_TAG}"
)
_USER_AGENT = f"plugin.program.nfsu2/{BOOTSTRAP_VERSION}"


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


def is_lfs_pointer(path: str) -> bool:
    """True when path is a Git LFS pointer stub instead of a real binary archive."""
    if not path or not os.path.isfile(path):
        return False
    try:
        if os.path.getsize(path) > 1024:
            return False
        with open(path, "rb") as fh:
            head = fh.read(200)
    except OSError:
        return False
    return head.startswith(b"version https://git-lfs.github.com/spec/v1")


def is_usable_tarball(path: str) -> bool:
    """True when path looks like a real .tar.gz (not missing / LFS pointer / corrupt)."""
    if not path or not os.path.isfile(path) or is_lfs_pointer(path):
        return False
    try:
        if os.path.getsize(path) < 1024:
            return False
        with open(path, "rb") as fh:
            # gzip magic
            return fh.read(2) == b"\x1f\x8b"
    except OSError:
        return False


def _download_url_to(url: str, dest: str) -> bool:
    tmp = dest + ".part"
    try:
        req = Request(url, headers={"User-Agent": _USER_AGENT})
        with urlopen(req, timeout=180) as resp:
            with open(tmp, "wb") as out:
                shutil.copyfileobj(resp, out)
        os.replace(tmp, dest)
        return True
    except Exception:
        try:
            if os.path.isfile(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return False


def _extract_tarball_from_plugin_zip(name: str, dest: str) -> bool:
    """Pull one resources/bin/*.tar.gz out of the published plugin release zip."""
    import zipfile

    zip_names = [
        f"plugin.program.nfsu2-{BOOTSTRAP_VERSION}.zip",
        f"plugin.program.nfsu2-{_BOOTSTRAP_FALLBACK_TAG.lstrip('v')}.zip",
    ]
    bases = [_BOOTSTRAP_DOWNLOAD_BASE, _BOOTSTRAP_FALLBACK_BASE]
    cache_dir = os.path.join(staged_root(), "cache")
    os.makedirs(cache_dir, exist_ok=True)
    member = f"plugin.program.nfsu2/resources/bin/{name}"
    for base in bases:
        for zname in zip_names:
            url = f"{base}/{zname}"
            zpath = os.path.join(cache_dir, zname)
            if not os.path.isfile(zpath) or os.path.getsize(zpath) < 1024 * 1024:
                if not _download_url_to(url, zpath):
                    continue
            try:
                with zipfile.ZipFile(zpath, "r") as zf:
                    if member not in zf.namelist():
                        continue
                    with zf.open(member) as src, open(dest + ".part", "wb") as out:
                        shutil.copyfileobj(src, out)
                os.replace(dest + ".part", dest)
                if is_usable_tarball(dest):
                    return True
            except Exception:
                try:
                    if os.path.isfile(dest + ".part"):
                        os.unlink(dest + ".part")
                except OSError:
                    pass
                continue
    return False


def _download_bootstrap_tarball(name: str, dest: str) -> bool:
    """
    Download one bootstrap archive into dest.
    Tries current/fallback release assets, then extracts from the plugin zip.
    """
    urls = [
        f"{_BOOTSTRAP_DOWNLOAD_BASE}/{name}",
        f"{_BOOTSTRAP_FALLBACK_BASE}/{name}",
    ]
    # Deduplicate while preserving order
    seen = set()
    ordered = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            ordered.append(u)

    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    for url in ordered:
        tmp = dest + ".part"
        if not _download_url_to(url, tmp):
            continue
        if not is_usable_tarball(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
            continue
        os.replace(tmp, dest)
        return True
    return _extract_tarball_from_plugin_zip(name, dest)


def resolve_tarball(bdir: str, filename: str) -> str:
    """
    Return a usable local path for filename under bdir.
    Downloads into addon_data/bootstrap/cache when the bundled copy is unusable.
    """
    bundled = os.path.join(bdir, filename)
    if is_usable_tarball(bundled):
        return bundled
    cache_dir = os.path.join(staged_root(), "cache")
    os.makedirs(cache_dir, exist_ok=True)
    cached = os.path.join(cache_dir, filename)
    if is_usable_tarball(cached):
        return cached
    if _download_bootstrap_tarball(filename, cached) and is_usable_tarball(cached):
        return cached
    return bundled  # may still fail later with a clear extract error


def _extract_tar(tar_path: str, dest_parent: str, expected_top: str) -> bool:
    if not is_usable_tarball(tar_path):
        return False
    dest = os.path.join(dest_parent, expected_top)
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest_parent, exist_ok=True)
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            tf.extractall(dest_parent)
    except (tarfile.TarError, OSError, EOFError):
        return False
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
        preferred = f"gbm-compat-{_arch}.tar.gz"
        fallback = "gbm-compat-x86_64.tar.gz"
        tar = resolve_tarball(bdir, preferred)
        if not is_usable_tarball(tar) and preferred != fallback:
            tar = resolve_tarball(bdir, fallback)
        src = os.path.join(bdir, "gbm-compat")
        parent = profile_mod.addon_data_dir()
        if not _extract_tar(tar, parent, "gbm-compat"):
            if not _copy_tree(src, gbm_staging()):
                if _arch != "x86_64":
                    # ARM appliances: cage tarball may be absent — soft until desktop
                    gbm_ok = False
                else:
                    hint = ""
                    if is_lfs_pointer(os.path.join(bdir, fallback)):
                        hint = (
                            " Bundled archive is a Git LFS pointer — install the "
                            "release zip from GitHub or allow network download."
                        )
                    return False, f"gbm-compat missing (no usable tarball at {tar}).{hint}"
        cage = os.path.join(gbm_staging(), "bin", "cage")
        if os.path.isfile(cage):
            try:
                os.chmod(cage, 0o755)
            except OSError:
                pass
        gbm_ok = os.path.isfile(cage)

    if refresh or not deps_ok:
        preferred = f"chrome-deps-{_arch}.tar.gz"
        fallback = "chrome-deps-x86_64.tar.gz"
        tar = resolve_tarball(bdir, preferred)
        if not is_usable_tarball(tar) and preferred != fallback:
            tar = resolve_tarball(bdir, fallback)
        src = os.path.join(bdir, "chrome-deps")
        parent = profile_mod.addon_data_dir()
        # Only extract matching-arch deps — wrong-arch .so breaks CFT
        arch_tar = os.path.join(bdir, preferred)
        if _arch == "x86_64" or is_usable_tarball(arch_tar) or is_usable_tarball(tar):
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
        preferred = f"vulkan-radeon-{_arch}.tar.gz"
        fallback = "vulkan-radeon-x86_64.tar.gz"
        tar = resolve_tarball(bdir, preferred)
        if not is_usable_tarball(tar) and preferred != fallback:
            tar = resolve_tarball(bdir, fallback)
        parent = profile_mod.addon_data_dir()
        # Only ship RADV on matching arch
        use_vk = _arch == "x86_64" or is_usable_tarball(tar)
        if use_vk and is_usable_tarball(tar):
            dest = vulkan_staging()
            if os.path.isdir(dest):
                shutil.rmtree(dest, ignore_errors=True)
            os.makedirs(dest, exist_ok=True)
            try:
                with tarfile.open(tar, "r:gz") as tf:
                    tf.extractall(dest)
                _chmod_tree(dest)
            except (OSError, tarfile.TarError, EOFError) as exc:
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
