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

# Fallback when a fresh tag is not published yet — last known full release
# (must include chrome-deps / gbm-compat / vulkan-radeon tarballs)
_BOOTSTRAP_FALLBACK_TAG = "v1.7.46"  # last full bootstrap tarball release

# Minimum chrome-deps markers — LibreELEC has none of these for stock CFT.
# libbz2: bundled freertype needs Debian SONAME libbz2.so.1.0 (Fedora only ships .1).
_CHROME_DEPS_MARKERS = (
    "libnss3.so",
    "libgtk-3.so.0",
    "libX11.so.6",
    "libbz2.so.1",
)


def _addon_path() -> str:
    try:
        import xbmcaddon

        return xbmcaddon.Addon().getAddonInfo("path")
    except Exception:
        return ""


def bin_dir(addon_path: Optional[str] = None) -> str:
    return os.path.join(addon_path or _addon_path(), "resources", "bin")


def _read_bundled_bootstrap_version(addon_path: Optional[str] = None) -> str:
    """Prefer resources/bin/BOOTSTRAP_VERSION so pack + runtime stay aligned."""
    try:
        path = os.path.join(bin_dir(addon_path), "BOOTSTRAP_VERSION")
        with open(path, "r", encoding="utf-8") as fh:
            ver = fh.read().strip()
        if ver and ver[0].isdigit():
            return ver
    except Exception:
        pass
    try:
        import xbmcaddon

        ver = (xbmcaddon.Addon().getAddonInfo("version") or "").strip()
        if ver and ver[0].isdigit():
            return ver
    except Exception:
        pass
    return "1.7.49"


BOOTSTRAP_VERSION = _read_bundled_bootstrap_version()
_BOOTSTRAP_RELEASE_TAG = f"v{BOOTSTRAP_VERSION}"
_BOOTSTRAP_DOWNLOAD_BASE = (
    f"https://github.com/Diseant/nfsu2_kodi/releases/download/{_BOOTSTRAP_RELEASE_TAG}"
)
_BOOTSTRAP_FALLBACK_BASE = (
    f"https://github.com/Diseant/nfsu2_kodi/releases/download/{_BOOTSTRAP_FALLBACK_TAG}"
)
_USER_AGENT = f"plugin.program.nfsu2/{BOOTSTRAP_VERSION}"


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


def _refresh_version(addon_path: Optional[str] = None) -> str:
    """Re-read version + download bases (import-time path may lack xbmc addon path)."""
    global BOOTSTRAP_VERSION, _BOOTSTRAP_RELEASE_TAG, _BOOTSTRAP_DOWNLOAD_BASE, _USER_AGENT
    BOOTSTRAP_VERSION = _read_bundled_bootstrap_version(addon_path)
    _BOOTSTRAP_RELEASE_TAG = f"v{BOOTSTRAP_VERSION}"
    _BOOTSTRAP_DOWNLOAD_BASE = (
        f"https://github.com/Diseant/nfsu2_kodi/releases/download/{_BOOTSTRAP_RELEASE_TAG}"
    )
    _USER_AGENT = f"plugin.program.nfsu2/{BOOTSTRAP_VERSION}"
    return BOOTSTRAP_VERSION


def chrome_deps_ready(staging: Optional[str] = None) -> bool:
    """True when chrome-deps has the NSS/GTK/X11 libs CFT needs on LibreELEC."""
    root = staging or chrome_deps_staging()
    if not os.path.isdir(root):
        return False
    try:
        names = set(os.listdir(root))
    except OSError:
        return False
    for marker in _CHROME_DEPS_MARKERS:
        if marker in names:
            continue
        # Accept soname variants (libnss3.so.2 etc.)
        base = marker.split(".so")[0] + ".so"
        if not any(n == marker or n.startswith(base) for n in names):
            return False
    return True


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
    _refresh_version(os.path.dirname(os.path.dirname(bdir)) if bdir else None)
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
    Materialize gbm-compat + chrome-deps + vulkan-radeon under addon_data.
    Returns (ok, message).

    Hard requirements (LibreELEC / CoreELEC GBM x86_64 only):
      - chrome-deps (NSS/GTK/X11) — CFT has none stock on LE
      - gbm-compat/cage — DRM handoff
      - vulkan-radeon — ONLY when an AMD GPU is present (Intel/NVIDIA soft-skip)

    Desktop Fedora/X11/Wayland: never hard-fail on RADV / cage; system GL/Vulkan
    or ANGLE fallbacks are enough. chrome-deps still extract when present (libbz2).
    """
    addon_path = addon_path or _addon_path()
    _refresh_version(addon_path)
    bdir = bin_dir(addon_path)
    refresh = needs_refresh()

    gbm_ok = os.path.isfile(os.path.join(gbm_staging(), "bin", "cage"))
    deps_ok = chrome_deps_ready()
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

    def _lfs_hint(name: str) -> str:
        path = os.path.join(bdir, name)
        if is_lfs_pointer(path):
            return (
                " Bundled archive is a Git LFS pointer — install the release zip "
                "from GitHub Releases (not a raw git clone) or allow network download."
            )
        if not is_usable_tarball(path):
            return f" No usable bundled tarball at {path}."
        return ""

    # Resolve display vs appliance early — gates RADV extract + hard requirements
    gpu_vendor = ""
    try:
        from . import runtime as runtime_mod

        desktop = runtime_mod.is_desktop_host() or (
            runtime_mod.has_display()
            and not runtime_mod.is_gbm_only()
        )
        linux_host = runtime_mod.host_os() == "linux"
        appliance = runtime_mod.is_appliance_os() or runtime_mod.is_gbm_only()
        gpu_vendor = runtime_mod.primary_gpu_vendor()
        want_bundled_radv = runtime_mod.should_use_bundled_radv()
    except Exception:
        desktop = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        linux_host = True
        appliance = os.path.isdir("/storage/.kodi") or (linux_host and not desktop)
        want_bundled_radv = appliance and not desktop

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
                if _arch != "x86_64" or desktop:
                    # ARM / desktop: cage tarball may be absent — soft
                    gbm_ok = False
                else:
                    return False, (
                        f"gbm-compat missing (no usable tarball at {tar})."
                        f"{_lfs_hint(fallback)}"
                    )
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
                    deps_ok = chrome_deps_ready()
            else:
                deps_ok = chrome_deps_ready()
        else:
            deps_ok = False  # ARM: rely on system libs / CFT bundled

    # Extract RADV when useful (LE AMD) or soft-attempt on unknown LE GPU.
    # Skip extract work on desktop Intel/NVIDIA — never pin AMD-only ICD there.
    if want_bundled_radv and (refresh or not vk_ok):
        preferred = f"vulkan-radeon-{_arch}.tar.gz"
        fallback = "vulkan-radeon-x86_64.tar.gz"
        tar = resolve_tarball(bdir, preferred)
        if not is_usable_tarball(tar) and preferred != fallback:
            tar = resolve_tarball(bdir, fallback)
        parent = profile_mod.addon_data_dir()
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
                # Soft on non-AMD; hard path reports below only for AMD LE
                if gpu_vendor == "amd" and not desktop:
                    return False, f"vulkan-radeon extract failed: {exc}"
                vk_ok = False
            else:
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
    elif desktop or gpu_vendor in ("intel", "nvidia"):
        # Keep any previously staged RADV on disk but do not require / refresh it
        vk_ok = os.path.isfile(vk_lib)

    missing: List[str] = []
    if not gbm_ok and not desktop and appliance:
        missing.append("gbm-compat/cage")
    if linux_host and _arch == "x86_64" and not deps_ok and not desktop:
        # CFT on LibreELEC / slim appliance needs GTK/NSS from chrome-deps.
        # Desktop Fedora/Ubuntu already have system GTK — soft.
        missing.append("chrome-deps (NSS/GTK/X11)")
    # RADV hard-require ONLY for LibreELEC GBM + AMD GPU (not Intel/NVIDIA/desktop)
    if (
        appliance
        and not desktop
        and _arch == "x86_64"
        and gpu_vendor == "amd"
        and not vk_ok
    ):
        missing.append("vulkan-radeon ICD")

    status = (
        f"bootstrap {BOOTSTRAP_VERSION} gbm={gbm_ok} chrome_deps={deps_ok} "
        f"vulkan_radeon={vk_ok} desktop={desktop} gpu={gpu_vendor or 'unknown'}"
    )

    if missing:
        # Do NOT write VERSION marker — allow retry next Play
        hint = ""
        if any("chrome-deps" in m for m in missing):
            hint = _lfs_hint("chrome-deps-x86_64.tar.gz")
        elif any("gbm-compat" in m for m in missing):
            hint = _lfs_hint("gbm-compat-x86_64.tar.gz")
        elif any("vulkan" in m for m in missing):
            hint = _lfs_hint("vulkan-radeon-x86_64.tar.gz")
        return False, (
            f"Missing game dependencies: {', '.join(missing)}.\n"
            f"{status}.{hint}\n"
            "Install plugin.program.nfsu2 from GitHub Releases (full zip) "
            "or ensure network access to download bootstrap archives."
        )

    try:
        with open(marker_path(), "w", encoding="utf-8") as fh:
            fh.write(BOOTSTRAP_VERSION + "\n")
    except OSError:
        pass

    return True, status


def library_paths(addon_path: Optional[str] = None, chrome_binary: Optional[str] = None) -> List[str]:
    """Ordered LD_LIBRARY_PATH parts for cage + chrome (LE + desktop Fedora)."""
    addon_path = addon_path or _addon_path()
    parts: List[str] = []
    # Bundled RADV lib/ only when we intend to use it — otherwise AMD .so on
    # LD_LIBRARY_PATH can confuse Intel/NVIDIA desktops.
    include_radv_lib = False
    desktop_host = False
    system_chrome = False
    try:
        from . import runtime as runtime_mod

        include_radv_lib = runtime_mod.should_use_bundled_radv()
        desktop_host = bool(
            runtime_mod.is_desktop_host()
            or runtime_mod.has_x11()
            or runtime_mod.has_wayland()
        ) and not (runtime_mod.is_appliance_os() or runtime_mod.is_gbm_only())
        if chrome_binary:
            system_chrome = not runtime_mod.is_bundled_cft(chrome_binary)
    except Exception:
        include_radv_lib = False
        desktop_host = False
        system_chrome = False

    system_libs = (
        "/usr/lib64",
        "/usr/lib",
        "/usr/lib/x86_64-linux-gnu",
        "/lib64",
        "/lib",
        "/lib/x86_64-linux-gnu",
    )
    chrome_dir = ""
    if chrome_binary:
        cdir = os.path.dirname(os.path.abspath(chrome_binary))
        if os.path.isdir(cdir) and cdir not in ("/usr/bin", "/bin", "/usr/local/bin"):
            chrome_dir = cdir

    # Desktop (system Chrome OR CFT): never inject chrome-deps — Debian shims
    # shadow host Mesa i965/iris and force soft/crippled GL. Host libs only;
    # CFT may still see its own binary dir after /usr/lib64.
    if desktop_host:
        for p in system_libs:
            if p and os.path.isdir(p) and p not in parts:
                parts.append(p)
        if chrome_dir and not system_chrome and chrome_dir not in parts:
            parts.append(chrome_dir)
        return parts

    bundled = []
    if include_radv_lib:
        bundled.append(os.path.join(vulkan_staging(), "lib"))
    bundled.extend(
        (
            chrome_deps_staging(),
            os.path.join(bin_dir(addon_path), "chrome-deps"),
            os.path.join(gbm_staging(), "lib"),
            os.path.join(bin_dir(addon_path), "gbm-compat", "lib"),
        )
    )
    # LibreELEC/appliance: chrome-deps first (stock image has no GTK/NSS/Mesa VK).
    candidates = []
    if chrome_dir:
        candidates.append(chrome_dir)
    candidates.extend(bundled)
    candidates.extend(system_libs)
    for p in candidates:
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
    # Desktop: prefer a clean host loader — drop inherited chrome-deps / soft
    # pins entirely so Mesa i965/iris wins (system Chrome and desktop CFT).
    desktop_clean = False
    try:
        from . import runtime as runtime_mod

        desktop_clean = bool(
            runtime_mod.is_desktop_host()
            or runtime_mod.has_x11()
            or runtime_mod.has_wayland()
        ) and not (
            runtime_mod.is_appliance_os()
            or runtime_mod.is_gbm_only()
            or runtime_mod.needs_software_gpu()
        )
    except Exception:
        desktop_clean = False
    if desktop_clean:
        # Only host (+ optional CFT binary dir) — never inherit chrome-deps.
        cleaned = []
        for p in parts:
            low = (p or "").lower()
            if "chrome-deps" in low or "swiftshader" in low:
                continue
            if p and p not in cleaned:
                cleaned.append(p)
        if cleaned:
            env["LD_LIBRARY_PATH"] = ":".join(cleaned)
        else:
            env.pop("LD_LIBRARY_PATH", None)
    else:
        prev = env.get("LD_LIBRARY_PATH", "")
        if prev:
            for p in prev.split(":"):
                if p and p not in parts:
                    # Skip stale chrome-deps / CFT swiftshader dirs on desktop
                    low = p.lower()
                    if "chrome-deps" in low or "swiftshader" in low:
                        continue
                    parts.append(p)
        if parts:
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

    use_radv = False
    try:
        from . import runtime as runtime_mod

        use_radv = runtime_mod.should_use_bundled_radv()
    except Exception:
        use_radv = False

    if use_radv:
        # Mesa RADV ICD for WebGPU on LibreELEC Generic AMD (stock LE has none)
        icd = os.path.join(vulkan_staging(), "icd.d", "radeon_icd.json")
        if os.path.isfile(icd):
            env["VK_ICD_FILENAMES"] = icd
            env["VK_DRIVER_FILES"] = icd
            return env

    # Desktop / Intel / NVIDIA: prefer host ICD (ANV/RADV/NVIDIA); drop stale pins.
    try:
        from . import runtime as runtime_mod

        host_icd = runtime_mod.preferred_host_vulkan_icd()
        if host_icd:
            env["VK_ICD_FILENAMES"] = host_icd
            env["VK_DRIVER_FILES"] = host_icd
            return env
    except Exception:
        pass
    for key in ("VK_ICD_FILENAMES", "VK_DRIVER_FILES"):
        val = env.get(key) or ""
        low = val.lower()
        if "radeon_icd" in low or "vulkan-radeon" in low or "swiftshader" in low:
            env.pop(key, None)
    return env
