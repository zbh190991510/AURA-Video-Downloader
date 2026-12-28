"""Build the bilingual (Simplified Chinese & English) graphical Setup.exe installer for AURA视频下载器.

Pipeline:
1. Build the fast-startup directory-mode (--onedir) PySide6 application bundle with bundled FFmpeg 9.0.2 and Win32 icon.
2. Compile the bilingual WPF Uninstaller (Uninstall.exe) using Windows' built-in .NET Framework 4.x csc.exe and place it inside the app bundle.
3. Compress the clean application bundle (with zero personal UserData/Cookies) into an optimized Deflate ZIP payload.
4. Compile the bilingual WPF Fluent Setup Wizard stub (SetupStub.exe) and append the ZIP payload + 16-byte footer ("AVD3PK01") to produce the single-file installer: dist\\AURA视频下载器_Setup.exe.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import time
import zipfile

import imageio_ffmpeg

FOOTER_MAGIC = b"AVD3PK01"


def _find_csc_compiler() -> str:
    candidates = [
        r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
        r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise RuntimeError("未找到系统内置 C# 编译器 (csc.exe)")


def _compile_wpf_exe(
    csc_exe: str,
    cs_source: str,
    output_exe: str,
    ico_path: str,
    png_logo_path: str,
    manifest_path: str,
) -> None:
    fw_dir = os.path.dirname(csc_exe)
    wpf_dir = os.path.join(fw_dir, "WPF")

    refs = [
        "System.dll",
        "System.Core.dll",
        "System.Xaml.dll",
        "System.Windows.Forms.dll",
        "System.IO.Compression.dll",
        os.path.join(wpf_dir, "WindowsBase.dll"),
        os.path.join(wpf_dir, "PresentationCore.dll"),
        os.path.join(wpf_dir, "PresentationFramework.dll"),
    ]

    os.makedirs(os.path.dirname(os.path.abspath(output_exe)), exist_ok=True)
    cmd = [
        csc_exe,
        "/nologo",
        "/utf8output",
        "/codepage:65001",
        "/optimize+",
        "/target:winexe",
        f"/out:{os.path.normpath(output_exe)}",
        f"/win32icon:{os.path.normpath(ico_path)}",
        f"/win32manifest:{os.path.normpath(manifest_path)}",
        f"/resource:{os.path.normpath(png_logo_path)},app_icon.png",
    ]
    for r in refs:
        cmd.append(f"/reference:{os.path.normpath(r) if os.path.isabs(r) else r}")
    cmd.append(os.path.normpath(cs_source))

    print(f"[INSTALLER] Compiling {os.path.basename(output_exe)}...")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(
            f"Failed compiling {cs_source} (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
        )


def _build_onedir_app(project_root: str, ico_path: str) -> str:
    ffmpeg_src = imageio_ffmpeg.get_ffmpeg_exe()
    if not ffmpeg_src or not os.path.isfile(ffmpeg_src):
        raise RuntimeError("Could not find ffmpeg binary from imageio-ffmpeg")

    staging_bins = os.path.join(project_root, "build", "bundled_bins")
    os.makedirs(staging_bins, exist_ok=True)
    staged_ffmpeg = os.path.join(staging_bins, "ffmpeg.exe")
    shutil.copy2(ffmpeg_src, staged_ffmpeg)

    assets_dir = os.path.join(project_root, "assets")
    onedir_dist_root = os.path.join(project_root, "build", "onedir_dist")
    onedir_work_root = os.path.join(project_root, "build", "onedir_work")
    if os.path.isdir(onedir_dist_root):
        shutil.rmtree(onedir_dist_root)

    app_exe_name = "AURA视频下载器"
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
        "--onedir",
        "--noconsole",
        "--distpath",
        onedir_dist_root,
        "--workpath",
        onedir_work_root,
        "--specpath",
        onedir_work_root,
        "--name",
        app_exe_name,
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
    cmd.append(os.path.join(project_root, "main.py"))

    print("[INSTALLER] Building fast-startup --onedir application package...")
    subprocess.run(cmd, check=True)

    bundle_dir = os.path.join(onedir_dist_root, app_exe_name)
    main_exe = os.path.join(bundle_dir, f"{app_exe_name}.exe")
    if not os.path.isfile(main_exe):
        raise RuntimeError(f"Expected --onedir executable not found at {main_exe}")

    # Ensure zero UserData or Downloads folders exist in the clean distribution bundle
    for forbidden in ("UserData", "Downloads"):
        p = os.path.join(bundle_dir, forbidden)
        if os.path.exists(p):
            shutil.rmtree(p)

    return bundle_dir


def _pack_bundle_to_zip(bundle_dir: str, zip_path: str) -> int:
    print("[INSTALLER] Compressing application bundle into installer payload...")
    if os.path.isfile(zip_path):
        os.remove(zip_path)

    file_count = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, dirs, files in os.walk(bundle_dir):
            # Strictly exclude any accidental user data directory
            dirs[:] = [d for d in dirs if d.lower() not in ("userdata", "downloads", "__pycache__")]
            for fn in files:
                abs_path = os.path.join(root, fn)
                rel_path = os.path.relpath(abs_path, bundle_dir).replace("\\", "/")
                zf.write(abs_path, rel_path)
                file_count += 1
    print(f"[INSTALLER] Packed {file_count} clean application files into payload archive.")
    return file_count


def build_installer() -> str:
    project_root = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(project_root)

    csc_exe = _find_csc_compiler()
    ico_path = os.path.join(project_root, "assets", "app_icon.ico")
    png_path = os.path.join(project_root, "assets", "app_icon.png")
    manifest_path = os.path.join(project_root, "installer", "admin.manifest")
    uninstall_cs = os.path.join(project_root, "installer", "UninstallProgram.cs")
    setup_cs = os.path.join(project_root, "installer", "SetupProgram.cs")

    for req in (ico_path, png_path, manifest_path, uninstall_cs, setup_cs):
        if not os.path.isfile(req):
            raise RuntimeError(f"Missing required installer build file: {req}")

    # 1. Build clean --onedir application package
    bundle_dir = _build_onedir_app(project_root, ico_path)

    # 2. Compile bilingual Uninstall.exe directly into the --onedir bundle
    uninstall_exe = os.path.join(bundle_dir, "Uninstall.exe")
    _compile_wpf_exe(csc_exe, uninstall_cs, uninstall_exe, ico_path, png_path, manifest_path)

    # 3. Compress bundle into payload.zip
    installer_work = os.path.join(project_root, "build", "installer_stage")
    os.makedirs(installer_work, exist_ok=True)
    payload_zip = os.path.join(installer_work, "payload.zip")
    _pack_bundle_to_zip(bundle_dir, payload_zip)

    # 4. Compile bilingual SetupStub.exe
    setup_stub = os.path.join(installer_work, "SetupStub.exe")
    _compile_wpf_exe(csc_exe, setup_cs, setup_stub, ico_path, png_path, manifest_path)

    # 5. Assemble single-file Setup.exe = [SetupStub.exe][payload.zip][int64 zipStartOffset][8-byte MAGIC]
    dist_dir = os.path.join(project_root, "dist")
    os.makedirs(dist_dir, exist_ok=True)
    final_setup_exe = os.path.join(dist_dir, "AURA视频下载器_Setup.exe")

    if os.path.isfile(final_setup_exe):
        try:
            os.remove(final_setup_exe)
        except PermissionError:
            backup = os.path.join(dist_dir, f"AURA视频下载器_Setup.old_{int(time.time())}.exe")
            os.rename(final_setup_exe, backup)

    with open(setup_stub, "rb") as stub_fp:
        stub_bytes = stub_fp.read()

    zip_start_offset = len(stub_bytes)
    with open(final_setup_exe, "wb") as out_fp:
        out_fp.write(stub_bytes)
        with open(payload_zip, "rb") as zip_fp:
            shutil.copyfileobj(zip_fp, out_fp, length=1024 * 1024)
        out_fp.write(struct.pack("<q", zip_start_offset))
        out_fp.write(FOOTER_MAGIC)

    size_mb = os.path.getsize(final_setup_exe) / (1024 * 1024)
    print(f"[INSTALLER] SUCCESS! Single-file bilingual installer ready: {final_setup_exe} ({size_mb:.2f} MB)")
    return final_setup_exe


if __name__ == "__main__":
    build_installer()
