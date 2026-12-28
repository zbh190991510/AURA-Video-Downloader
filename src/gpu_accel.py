"""Multi-GPU hardware encoder discovery (NVENC / AMF / QSV / CPU) for H.264 and HEVC (H.265)."""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .ffmpeg_utils import _win_subprocess_kwargs, locate_ffmpeg


@dataclass
class EncodeDevice:
    device_id: str        # "auto" | "nvenc" | "amf" | "qsv" | "cpu"
    display_name: str     # Label shown in the GPU dropdown
    short_label: str      # Compact badge for progress display
    vendor: str           # "nvenc" | "amf" | "qsv" | "cpu"
    gpu_name: str
    is_dedicated: bool
    supports_h264: bool = True
    supports_hevc: bool = True


def _list_windows_gpu_names() -> List[str]:
    """Read physical display adapter names instantaneously from Windows Registry."""
    names: List[str] = []
    if os.name != "nt":
        return names
    try:
        import winreg

        cls_key_path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls_key_path) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                if not sub_name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub_name) as sub:
                        desc, _ = winreg.QueryValueEx(sub, "DriverDesc")
                        if isinstance(desc, str) and desc.strip():
                            clean = desc.strip()
                            if clean not in names:
                                names.append(clean)
                except OSError:
                    continue
    except Exception:
        pass
    return names


def _match_gpu_name(gpu_list: List[str], keywords: tuple[str, ...], fallback: str) -> str:
    for name in gpu_list:
        lower = name.lower()
        if any(k in lower for k in ("virtual", "oray", "gameviewer", "mumu", "zako", "remote", "basic")):
            continue
        if any(kw in lower for kw in keywords):
            return name
    return fallback


def _compact_gpu_name(full_name: str) -> str:
    return (
        full_name.replace("NVIDIA GeForce ", "")
        .replace("AMD Radeon(TM) ", "Radeon ")
        .replace("AMD Radeon ", "Radeon ")
        .replace(" Laptop GPU", "")
        .strip()
    )


def _test_ffmpeg_encoder(ffmpeg_exe: str, encoder: str) -> bool:
    """Run a 1-frame 256x256 null encode to confirm hardware driver & encoder initialize cleanly."""
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=black:s=256x256:d=0.05",
        "-frames:v",
        "1",
        "-c:v",
        encoder,
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=6,
            **_win_subprocess_kwargs(),
        )
        return proc.returncode == 0
    except Exception:
        return False


_CACHE_LOCK = threading.Lock()
_CACHED_DEVICES: Optional[List[EncodeDevice]] = None


def list_available_encode_devices(force_refresh: bool = False) -> List[EncodeDevice]:
    """Probe and return all usable GPU hardware encoders + Auto + CPU on this machine."""
    global _CACHED_DEVICES
    with _CACHE_LOCK:
        if _CACHED_DEVICES is not None and not force_refresh:
            return list(_CACHED_DEVICES)

    hw_devices: List[EncodeDevice] = []
    try:
        ffmpeg_exe = locate_ffmpeg()
    except Exception:
        ffmpeg_exe = ""

    gpu_names = _list_windows_gpu_names()

    if ffmpeg_exe:
        # 1. Check NVIDIA NVENC
        nv_264 = _test_ffmpeg_encoder(ffmpeg_exe, "h264_nvenc")
        if nv_264:
            nv_265 = _test_ffmpeg_encoder(ffmpeg_exe, "hevc_nvenc")
            full_name = _match_gpu_name(
                gpu_names, ("nvidia", "geforce", "rtx", "gtx", "quadro"), "NVIDIA 独立显卡"
            )
            short = _compact_gpu_name(full_name)
            hw_devices.append(
                EncodeDevice(
                    device_id="nvenc",
                    display_name=f"独显 · {full_name} (NVENC)",
                    short_label=f"{short} (NVENC 独显)",
                    vendor="nvenc",
                    gpu_name=full_name,
                    is_dedicated=True,
                    supports_h264=True,
                    supports_hevc=nv_265,
                )
            )

        # 2. Check AMD AMF
        amf_264 = _test_ffmpeg_encoder(ffmpeg_exe, "h264_amf")
        if amf_264:
            amf_265 = _test_ffmpeg_encoder(ffmpeg_exe, "hevc_amf")
            full_name = _match_gpu_name(
                gpu_names, ("amd", "radeon", "rx "), "AMD Radeon 显卡"
            )
            is_dgpu = any(k in full_name.lower() for k in ("rx ", "xt", "pro ", "vii"))
            tag = "独显" if is_dgpu else "显卡"
            short = _compact_gpu_name(full_name)
            hw_devices.append(
                EncodeDevice(
                    device_id="amf",
                    display_name=f"{tag} · {full_name} (AMF)",
                    short_label=f"{short} (AMF {tag})",
                    vendor="amf",
                    gpu_name=full_name,
                    is_dedicated=is_dgpu,
                    supports_h264=True,
                    supports_hevc=amf_265,
                )
            )

        # 3. Check Intel QuickSync (QSV)
        qsv_264 = _test_ffmpeg_encoder(ffmpeg_exe, "h264_qsv")
        if qsv_264:
            qsv_265 = _test_ffmpeg_encoder(ffmpeg_exe, "hevc_qsv")
            full_name = _match_gpu_name(
                gpu_names, ("intel", "arc", "iris", "uhd"), "Intel Graphics"
            )
            is_arc = "arc" in full_name.lower()
            tag = "独显" if is_arc else "核显"
            short = _compact_gpu_name(full_name)
            hw_devices.append(
                EncodeDevice(
                    device_id="qsv",
                    display_name=f"{tag} · {full_name} (QSV)",
                    short_label=f"{short} (QSV {tag})",
                    vendor="qsv",
                    gpu_name=full_name,
                    is_dedicated=is_arc,
                    supports_h264=True,
                    supports_hevc=qsv_265,
                )
            )

    devices: List[EncodeDevice] = []

    # Build "Auto" option preferring dedicated GPU first
    preferred_hw: Optional[EncodeDevice] = None
    for d in hw_devices:
        if d.is_dedicated:
            preferred_hw = d
            break
    if preferred_hw is None and hw_devices:
        preferred_hw = hw_devices[0]

    if preferred_hw is not None:
        devices.append(
            EncodeDevice(
                device_id="auto",
                display_name=f"自动优选独显（当前: {preferred_hw.short_label}）",
                short_label=preferred_hw.short_label,
                vendor=preferred_hw.vendor,
                gpu_name=preferred_hw.gpu_name,
                is_dedicated=preferred_hw.is_dedicated,
                supports_h264=preferred_hw.supports_h264,
                supports_hevc=preferred_hw.supports_hevc,
            )
        )
    else:
        devices.append(
            EncodeDevice(
                device_id="auto",
                display_name="自动选择（当前无硬件编码显卡，使用 CPU）",
                short_label="CPU 软编",
                vendor="cpu",
                gpu_name="CPU",
                is_dedicated=False,
            )
        )

    devices.extend(hw_devices)
    devices.append(
        EncodeDevice(
            device_id="cpu",
            display_name="CPU 处理器软编（libx264 / libx265 · 不调用显卡）",
            short_label="CPU 软编",
            vendor="cpu",
            gpu_name="CPU",
            is_dedicated=False,
            supports_h264=True,
            supports_hevc=True,
        )
    )

    with _CACHE_LOCK:
        _CACHED_DEVICES = list(devices)
    return devices


def build_video_encoder_args(
    device_id: str, target_family: str  # "h264" or "hevc"
) -> Tuple[List[str], str, bool]:
    """Return (ffmpeg_video_args, human_mode_label, is_hardware_gpu) for the chosen GPU & codec."""
    devices = list_available_encode_devices()
    by_id: Dict[str, EncodeDevice] = {d.device_id: d for d in devices}
    chosen = by_id.get(device_id) or by_id.get("auto") or devices[-1]

    is_hevc = target_family == "hevc"
    codec_tag = "HEVC/H.265" if is_hevc else "H.264"
    even_scale = ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]

    vendor = chosen.vendor
    if is_hevc and not chosen.supports_hevc:
        vendor = "cpu"

    if vendor == "nvenc":
        if is_hevc:
            args = [
                "-c:v", "hevc_nvenc",
                "-preset", "p4",
                "-rc", "vbr",
                "-cq", "24",
                "-b:v", "0",
                "-pix_fmt", "yuv420p",
                "-tag:v", "hvc1",
                *even_scale,
            ]
        else:
            args = [
                "-c:v", "h264_nvenc",
                "-preset", "p4",
                "-rc", "vbr",
                "-cq", "22",
                "-b:v", "0",
                "-pix_fmt", "yuv420p",
                *even_scale,
            ]
        return args, f"{chosen.short_label} → {codec_tag} 硬件加速", True

    if vendor == "amf":
        if is_hevc:
            args = [
                "-c:v", "hevc_amf",
                "-quality", "balanced",
                "-rc", "cqp",
                "-qp_i", "24",
                "-qp_p", "24",
                "-pix_fmt", "yuv420p",
                "-tag:v", "hvc1",
                *even_scale,
            ]
        else:
            args = [
                "-c:v", "h264_amf",
                "-quality", "balanced",
                "-rc", "cqp",
                "-qp_i", "22",
                "-qp_p", "22",
                "-pix_fmt", "yuv420p",
                *even_scale,
            ]
        return args, f"{chosen.short_label} → {codec_tag} 硬件加速", True

    if vendor == "qsv":
        if is_hevc:
            args = [
                "-c:v", "hevc_qsv",
                "-global_quality", "24",
                "-pix_fmt", "nv12",
                "-tag:v", "hvc1",
                *even_scale,
            ]
        else:
            args = [
                "-c:v", "h264_qsv",
                "-global_quality", "22",
                "-pix_fmt", "nv12",
                *even_scale,
            ]
        return args, f"{chosen.short_label} → {codec_tag} 硬件加速", True

    # CPU software encoding (libx264 / libx265)
    if is_hevc:
        args = [
            "-c:v", "libx265",
            "-preset", "fast",
            "-crf", "24",
            "-pix_fmt", "yuv420p",
            "-tag:v", "hvc1",
            *even_scale,
        ]
    else:
        args = [
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            *even_scale,
        ]
    return args, f"CPU 软编 → {codec_tag} 标准转码", False
