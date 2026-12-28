"""Persistent user configuration, local UserData / Downloads directory resolver & Bilibili session paths."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional

_RESOLVED_DIRS_LOCK = threading.Lock()
_CACHED_CONFIG_DIR: Optional[str] = None
_CACHED_DOWNLOADS_DIR: Optional[str] = None


def _is_dir_writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe_file = os.path.join(path, ".write_probe.tmp")
        with open(probe_file, "w", encoding="utf-8") as fp:
            fp.write("ok")
        os.remove(probe_file)
        return True
    except Exception:
        return False


def _resolve_storage_dirs() -> tuple[str, str]:
    """Resolve (userdata_dir, default_downloads_dir).

    Priority:
    1. Explicit env override AURORA_USERDATA_DIR (used for isolated automated installer tests).
    2. Installed / directory-mode location: <InstallDir>\\UserData and <InstallDir>\\Downloads
       automatically created by Setup.exe inside the user's chosen installation folder.
    3. Fallback for standalone single-file EXE in read-only locations: %APPDATA%\\AuroraVideoDownloader.
    """
    global _CACHED_CONFIG_DIR, _CACHED_DOWNLOADS_DIR

    env_ud = os.environ.get("AURORA_USERDATA_DIR", "").strip()
    if env_ud:
        os.makedirs(env_ud, exist_ok=True)
        env_dl = os.environ.get("AURORA_DOWNLOADS_DIR", "").strip() or os.path.join(
            os.path.dirname(os.path.abspath(env_ud)), "Downloads"
        )
        os.makedirs(env_dl, exist_ok=True)
        return env_ud, env_dl

    with _RESOLVED_DIRS_LOCK:
        if _CACHED_CONFIG_DIR and _CACHED_DOWNLOADS_DIR:
            return _CACHED_CONFIG_DIR, _CACHED_DOWNLOADS_DIR

        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            local_ud = os.path.join(exe_dir, "UserData")
            local_dl = os.path.join(exe_dir, "Downloads")
            is_installed_dir = os.path.isdir(local_ud) or os.path.isdir(
                os.path.join(exe_dir, "_internal")
            )
            if is_installed_dir and _is_dir_writable(local_ud):
                if not _is_dir_writable(local_dl):
                    local_dl = os.path.join(local_ud, "Downloads")
                    os.makedirs(local_dl, exist_ok=True)
                _CACHED_CONFIG_DIR = local_ud
                _CACHED_DOWNLOADS_DIR = local_dl
                return local_ud, local_dl

        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        cfg_dir = os.path.join(base, "AURAVideoDownloader")
        legacy_cfg_dir = os.path.join(base, "AuroraVideoDownloader")
        if not os.path.isdir(cfg_dir) and os.path.isdir(legacy_cfg_dir):
            cfg_dir = legacy_cfg_dir
        os.makedirs(cfg_dir, exist_ok=True)
        dl_dir = os.path.join(os.path.expanduser("~"), "Videos", "VideoDownloader")
        _CACHED_CONFIG_DIR = cfg_dir
        _CACHED_DOWNLOADS_DIR = dl_dir
        return cfg_dir, dl_dir


def get_config_dir() -> str:
    """Return active UserData configuration directory."""
    return _resolve_storage_dirs()[0]


def get_default_downloads_dir() -> str:
    """Return default MP4 video downloads directory."""
    return _resolve_storage_dirs()[1]


def get_settings_path() -> str:
    return os.path.join(get_config_dir(), "settings.json")


def get_bilibili_cookie_path() -> str:
    return os.path.join(get_config_dir(), "bilibili_cookies.txt")


def get_bilibili_avatar_path() -> str:
    return os.path.join(get_config_dir(), "bili_avatar.png")


def get_wallpapers_cache_dir() -> str:
    wp_dir = os.path.join(get_config_dir(), "wallpapers")
    os.makedirs(wp_dir, exist_ok=True)
    return wp_dir


def import_wallpaper_to_userdata(source_path: str) -> str:
    """Copy a user-selected wallpaper image into UserData\\wallpapers so user data stays self-contained."""
    clean = (source_path or "").strip()
    if not clean or not os.path.isfile(clean):
        return ""
    wp_dir = os.path.realpath(get_wallpapers_cache_dir())
    src_real = os.path.realpath(clean)
    if os.path.dirname(src_real).lower() == wp_dir.lower():
        return clean

    ext = os.path.splitext(clean)[1].lower() or ".png"
    base_name = os.path.basename(clean)
    dest_path = os.path.join(wp_dir, base_name)
    try:
        # Clean previous cached wallpaper files before storing the newly selected one
        for fn in os.listdir(wp_dir):
            old_p = os.path.join(wp_dir, fn)
            if os.path.isfile(old_p) and os.path.realpath(old_p).lower() != src_real.lower():
                try:
                    os.remove(old_p)
                except OSError:
                    pass
        shutil.copy2(clean, dest_path)
        return dest_path
    except Exception:
        return clean


def clear_cached_wallpapers() -> None:
    wp_dir = os.path.join(get_config_dir(), "wallpapers")
    if not os.path.isdir(wp_dir):
        return
    for fn in os.listdir(wp_dir):
        p = os.path.join(wp_dir, fn)
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass


@dataclass
class AppSettings:
    # Theme: "dark" or "light" — persisted across launches!
    theme: str = "dark"

    # Download & conversion settings
    output_dir: str = field(default_factory=get_default_downloads_dir)
    convert_mode: str = "smart"  # "smart" | "h264" | "hevc" | "copy"
    gpu_device: str = "auto"     # "auto" | "nvenc" | "amf" | "qsv" | "cpu"
    gpu_accel: bool = True       # Legacy flag kept for backward compatibility

    # Custom background wallpaper & frosted glass settings
    bg_image_path: str = ""
    bg_brightness: int = 72      # 15..130 (100 = original brightness, <100 = darkened for contrast)
    card_opacity: int = 62       # 15..95  (% opacity of frosted glass cards over wallpaper)
    glass_blur: int = 20         # 0..45   (Gaussian blur radius of frosted glass backdrop)

    # Cached Bilibili user profile summary (verified via cookies on startup)
    bili_user: Optional[Dict[str, Any]] = None


class ConfigManager:
    """Thread-safe JSON configuration loader and saver."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.settings: AppSettings = self.load()

    def load(self) -> AppSettings:
        path = get_settings_path()
        defaults = AppSettings()
        if not os.path.isfile(path):
            return defaults
        try:
            with open(path, "r", encoding="utf-8") as fp:
                raw = json.load(fp)
            if not isinstance(raw, dict):
                return defaults
            valid_keys = set(asdict(defaults).keys())
            filtered = {k: v for k, v in raw.items() if k in valid_keys}
            loaded = AppSettings(**filtered)
            if loaded.theme not in ("dark", "light"):
                loaded.theme = "dark"
            if loaded.convert_mode not in ("smart", "h264", "hevc", "copy"):
                loaded.convert_mode = "smart"
            loaded.bg_brightness = max(15, min(130, int(loaded.bg_brightness)))
            loaded.card_opacity = max(15, min(95, int(loaded.card_opacity)))
            loaded.glass_blur = max(0, min(45, int(loaded.glass_blur)))
            return loaded
        except Exception:
            return defaults

    def save(self) -> None:
        path = get_settings_path()
        tmp_path = f"{path}.tmp"
        with self._lock:
            payload = asdict(self.settings)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(tmp_path, "w", encoding="utf-8") as fp:
                    json.dump(payload, fp, ensure_ascii=False, indent=2)
                os.replace(tmp_path, path)
            except Exception:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass

    def update(self, **kwargs: Any) -> None:
        changed = False
        for key, val in kwargs.items():
            if hasattr(self.settings, key) and getattr(self.settings, key) != val:
                setattr(self.settings, key, val)
                changed = True
        if changed:
            self.save()
