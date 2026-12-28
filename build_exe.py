"""Build standalone Qt 6 Windows EXE with custom Win32 App Icon and bundled FFmpeg using PyInstaller."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import imageio_ffmpeg


def build() -> None:
    project_root = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(project_root)

    ffmpeg_src = imageio_ffmpeg.get_ffmpeg_exe()
    if not ffmpeg_src or not os.path.isfile(ffmpeg_src):
        raise RuntimeError("Could not find ffmpeg binary from imageio-ffmpeg")

    staging_dir = os.path.join(project_root, "build", "bundled_bins")
    os.makedirs(staging_dir, exist_ok=True)
    staged_ffmpeg = os.path.join(staging_dir, "ffmpeg.exe")
    shutil.copy2(ffmpeg_src, staged_ffmpeg)
    print(f"[BUILD] Staged FFmpeg binary: {staged_ffmpeg}")

    assets_dir = os.path.join(project_root, "assets")
    ico_path = os.path.join(assets_dir, "app_icon.ico")
    if not os.path.isfile(ico_path):
        raise RuntimeError(f"Missing application icon at {ico_path}")

    exe_name = "AURA视频下载器"
    dist_dir = os.path.join(project_root, "dist")
    dist_exe = os.path.join(dist_dir, f"{exe_name}.exe")

    if os.path.isdir(dist_dir):
        for fn in os.listdir(dist_dir):
            if ".old" in fn and fn.endswith(".exe"):
                try:
                    os.remove(os.path.join(dist_dir, fn))
                except OSError:
                    pass
    if os.path.isfile(dist_exe):
        try:
            os.remove(dist_exe)
        except PermissionError:
            backup_exe = os.path.join(dist_dir, f"{exe_name}.old_{int(time.time())}.exe")
            os.rename(dist_exe, backup_exe)
            print(f"[BUILD] Existing EXE is currently open; moved running binary aside to {backup_exe}")

    excluded_modules = [
        "imageio_ffmpeg",
        "tkinter",
        "_tkinter",
        "customtkinter",
        "PySide6.QtNetwork",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtXml",
        "PySide6.QtDBus",
        "PySide6.QtDesigner",
        "PySide6.QtUiTools",
        "PySide6.QtPrintSupport",
    ]

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--noconsole",
        "--name",
        exe_name,
        "--icon",
        ico_path,
        "--add-binary",
        f"{staged_ffmpeg};.",
        "--add-data",
        f"{assets_dir};assets",
        "--collect-data",
        "certifi",
        "--hidden-import",
        "Cryptodome.Cipher.AES",
    ]
    for mod in excluded_modules:
        cmd.extend(["--exclude-module", mod])
    cmd.append("main.py")

    print("[BUILD] Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, check=True)

    if not os.path.isfile(dist_exe):
        raise RuntimeError(f"Expected EXE not found at {dist_exe}")

    size_mb = os.path.getsize(dist_exe) / (1024 * 1024)
    print(f"[BUILD] Standalone EXE built successfully: {dist_exe} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    build()
