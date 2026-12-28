"""FFmpeg binary locator, media stream prober, and real-time progress MP4 converter."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .models import CancelToken, ConvertMode, ConvertProgress, DownloadCancelledError

ConvertProgressCallback = Callable[[ConvertProgress], None]
LogCallback = Callable[[str], None]


@dataclass
class MediaProbeInfo:
    filepath: str
    duration: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None

    @property
    def has_video(self) -> bool:
        return bool(self.video_codec)

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_codec)


def _win_subprocess_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def locate_ffmpeg() -> str:
    """Locate bundled or installed ffmpeg executable."""
    candidates: List[str] = []

    # 1. PyInstaller bundle (_MEIPASS or alongside frozen executable)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "ffmpeg.exe"))
        candidates.append(os.path.join(meipass, "ffmpeg"))

    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "ffmpeg.exe"))
        candidates.append(os.path.join(exe_dir, "_internal", "ffmpeg.exe"))

    for path in candidates:
        if path and os.path.isfile(path):
            return path

    # 2. imageio-ffmpeg wheel binary
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass

    # 3. System PATH
    which_ff = shutil.which("ffmpeg")
    if which_ff:
        return which_ff

    raise RuntimeError("未找到 FFmpeg 组件，无法执行 MP4 视频转换。")


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\d+:\d+.*?Video:\s*([a-zA-Z0-9_]+)")
_VIDEO_LINE_RE = re.compile(r"Stream #\d+:\d+.*?Video:([^\r\n]+)")
_RES_RE = re.compile(r"\b(\d{2,5})x(\d{2,5})\b")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps\b")
_TBR_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*tbr\b")
_AUDIO_RE = re.compile(r"Stream #\d+:\d+.*?Audio:\s*([a-zA-Z0-9_]+)")
_OUT_TIME_RE = re.compile(r"^(\d+):(\d+):(\d+(?:\.\d+)?)$")


def _hms_to_seconds(hours: str, mins: str, secs: str) -> float:
    return int(hours) * 3600.0 + int(mins) * 60.0 + float(secs)


def probe_media_info(filepath: str, ffmpeg_path: Optional[str] = None) -> MediaProbeInfo:
    """Probe duration, video codec, and audio codec using ffmpeg -i stderr output."""
    ff = ffmpeg_path or locate_ffmpeg()
    cmd = [ff, "-hide_banner", "-i", filepath]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        **_win_subprocess_kwargs(),
    )
    stderr = proc.stderr or ""

    duration: Optional[float] = None
    dm = _DURATION_RE.search(stderr)
    if dm:
        duration = _hms_to_seconds(dm.group(1), dm.group(2), dm.group(3))

    vm = _VIDEO_RE.search(stderr)
    video_codec = vm.group(1).lower() if vm else None

    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    vline = _VIDEO_LINE_RE.search(stderr)
    if vline:
        vtext = vline.group(1)
        rm = _RES_RE.search(vtext)
        if rm:
            width, height = int(rm.group(1)), int(rm.group(2))
        fm = _FPS_RE.search(vtext) or _TBR_FPS_RE.search(vtext)
        if fm:
            try:
                val = float(fm.group(1))
                if 1.0 <= val <= 240.0:
                    fps = val
            except ValueError:
                pass

    am = _AUDIO_RE.search(stderr)
    audio_codec = am.group(1).lower() if am else None

    return MediaProbeInfo(
        filepath=filepath,
        duration=duration,
        video_codec=video_codec,
        audio_codec=audio_codec,
        width=width,
        height=height,
        fps=fps,
    )


def _run_ffmpeg_with_progress(
    cmd: List[str],
    total_duration: Optional[float],
    detail_label: str,
    cancel_token: CancelToken,
    progress_cb: Optional[ConvertProgressCallback] = None,
) -> Tuple[int, str]:
    """Execute FFmpeg with -progress pipe:1 and emit real-time progress updates."""
    cancel_token.raise_if_cancelled()

    if progress_cb:
        progress_cb(
            ConvertProgress(
                percent=0.0,
                processed_seconds=0.0,
                total_seconds=total_duration,
                speed_text="",
                detail=detail_label,
            )
        )

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **_win_subprocess_kwargs(),
    )
    cancel_token.register_process(proc)

    stderr_lines: List[str] = []

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        try:
            for ln in proc.stderr:
                stderr_lines.append(ln)
                if len(stderr_lines) > 80:
                    stderr_lines.pop(0)
        except Exception:
            pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    out_seconds = 0.0
    speed_text = ""
    last_emit = 0.0

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if cancel_token.is_cancelled:
                try:
                    proc.terminate()
                except Exception:
                    pass
                raise DownloadCancelledError("MP4 转换已被用户取消")

            line = raw_line.strip()
            if not line or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()

            if key == "out_time":
                m = _OUT_TIME_RE.match(val)
                if m:
                    out_seconds = _hms_to_seconds(m.group(1), m.group(2), m.group(3))
            elif key == "out_time_us" and val.lstrip("-").isdigit():
                us = int(val)
                if us > 0:
                    out_seconds = max(out_seconds, us / 1_000_000.0)
            elif key == "speed" and val and val != "N/A":
                speed_text = val
            elif key == "progress":
                now = time.monotonic()
                if val == "end":
                    if progress_cb:
                        final_dur = total_duration or out_seconds
                        progress_cb(
                            ConvertProgress(
                                percent=100.0,
                                processed_seconds=final_dur,
                                total_seconds=final_dur,
                                speed_text=speed_text,
                                detail=detail_label,
                            )
                        )
                elif progress_cb and (now - last_emit >= 0.06):
                    if total_duration and total_duration > 0:
                        pct = min(99.5, max(0.0, (out_seconds / total_duration) * 100.0))
                    else:
                        # Unknown total duration: asymptotic visual progress up to 95%
                        pct = min(95.0, (1.0 - (1.0 / (1.0 + out_seconds / 30.0))) * 95.0)
                    progress_cb(
                        ConvertProgress(
                            percent=pct,
                            processed_seconds=out_seconds,
                            total_seconds=total_duration,
                            speed_text=speed_text,
                            detail=detail_label,
                        )
                    )
                    last_emit = now

        returncode = proc.wait()
        err_thread.join(timeout=2.0)
        cancel_token.raise_if_cancelled()
        return returncode, "".join(stderr_lines).strip()
    finally:
        cancel_token.unregister_process(proc)
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass


def convert_to_mp4(
    input_files: List[str],
    output_mp4_path: str,
    mode: ConvertMode,
    cancel_token: CancelToken,
    known_duration: Optional[float] = None,
    gpu_device: str = "auto",
    progress_cb: Optional[ConvertProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
) -> str:
    """Merge and/or convert downloaded media stream(s) into a standard MP4 file with live progress."""
    if not input_files:
        raise RuntimeError("没有可供转换的视频源文件")
    for path in input_files:
        if not os.path.isfile(path):
            raise RuntimeError(f"找不到待转换的临时媒体文件: {path}")

    ffmpeg_exe = locate_ffmpeg()
    probes = [probe_media_info(p, ffmpeg_exe) for p in input_files]

    probed_durations = [p.duration for p in probes if p.duration and p.duration > 0]
    total_duration = max(probed_durations) if probed_durations else known_duration

    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    video_idx: Optional[int] = None
    audio_idx: Optional[int] = None

    for idx, p in enumerate(probes):
        if video_idx is None and p.has_video:
            video_idx = idx
            video_codec = p.video_codec
        if audio_idx is None and p.has_audio:
            audio_idx = idx
            audio_codec = p.audio_codec

    if log_cb:
        v_desc = video_codec or "无视频轨"
        a_desc = audio_codec or "无音频轨"
        dur_desc = f"{total_duration:.1f}s" if total_duration else "未知时长"
        log_cb(f"[MP4 转换] 源编码检测: 视频={v_desc}, 音频={a_desc}, 时长={dur_desc}")

    os.makedirs(os.path.dirname(os.path.abspath(output_mp4_path)), exist_ok=True)
    temp_out = f"{output_mp4_path}.converting.mp4"

    # Decide target codec family ("h264" or "hevc") & stream-copy eligibility
    smart_h264_codecs = {"h264", "avc", "avc1"}
    smart_hevc_codecs = {"hevc", "h265", "hev1", "hvc1"}
    smart_remux_video_codecs = smart_h264_codecs | smart_hevc_codecs

    mp4_copy_video_codecs = smart_remux_video_codecs | {"mpeg4", "av1"}
    mp4_copy_audio_codecs = {"aac", "mp3", "ac3", "eac3"}

    target_family = "hevc" if mode == ConvertMode.FORCE_HEVC else "h264"

    if mode in (ConvertMode.FORCE_H264, ConvertMode.FORCE_HEVC):
        copy_video = False
        copy_audio = False
    elif mode == ConvertMode.FAST_COPY:
        copy_video = (video_codec in mp4_copy_video_codecs) if video_codec else True
        copy_audio = (audio_codec in mp4_copy_audio_codecs) if audio_codec else True
    else:
        # ConvertMode.SMART:
        # Automatically detect H.264 / AVC / HEVC / H.265 and directly instant-remux (秒封装);
        # if the source video is any other codec (e.g. VP9, AV1, FLV, MPEG-2), convert to H.264.
        copy_video = video_codec in smart_remux_video_codecs
        if copy_video:
            copy_audio = (audio_codec in mp4_copy_audio_codecs) if audio_codec else True
        else:
            copy_audio = audio_codec == "aac"

    from .gpu_accel import build_video_encoder_args

    def build_command(
        use_v_copy: bool,
        use_a_copy: bool,
        active_device_id: str,
        omit_hvc1_tag: bool = False,
    ) -> Tuple[List[str], str, bool]:
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-stats_period",
            "0.1",
            "-progress",
            "pipe:1",
            "-nostats",
        ]
        for path in input_files:
            cmd.extend(["-i", path])

        if len(input_files) >= 2:
            if video_idx is not None:
                cmd.extend(["-map", f"{video_idx}:v:0"])
            if audio_idx is not None:
                cmd.extend(["-map", f"{audio_idx}:a:0"])

        used_hw = False
        enc_label = ""
        if video_idx is not None:
            if use_v_copy:
                cmd.extend(["-c:v", "copy"])
                if video_codec in smart_hevc_codecs:
                    if omit_hvc1_tag:
                        cmd.extend(["-strict", "unofficial"])
                    else:
                        cmd.extend(["-tag:v", "hvc1"])
            else:
                v_args, enc_label, used_hw = build_video_encoder_args(
                    active_device_id, target_family
                )
                cmd.extend(v_args)

        if audio_idx is not None:
            if use_a_copy:
                cmd.extend(["-c:a", "copy"])
                src_ext = os.path.splitext(input_files[audio_idx])[1].lower()
                if audio_codec == "aac" and src_ext in (".ts", ".aac"):
                    cmd.extend(["-bsf:a", "aac_adtstoasc"])
            else:
                cmd.extend(["-c:a", "aac", "-b:a", "192k"])

        cmd.extend(["-movflags", "+faststart", temp_out])

        if use_v_copy and use_a_copy:
            if video_codec in smart_hevc_codecs:
                v_tag = "HEVC/H.265"
            elif video_codec in smart_h264_codecs:
                v_tag = "H.264/AVC"
            else:
                v_tag = (video_codec or "MP4").upper()
            label = f"智能识别 {v_tag} · 极速秒封装"
        elif use_v_copy and not use_a_copy:
            v_tag = (
                "HEVC/H.265"
                if video_codec in smart_hevc_codecs
                else ("H.264/AVC" if video_codec in smart_h264_codecs else (video_codec or "视频").upper())
            )
            label = f"智能识别 {v_tag} 无损秒封装 + AAC 音频转换"
        else:
            label = enc_label or "标准 MP4 转码"
        return cmd, label, used_hw

    try:
        cmd, detail_label, used_hw = build_command(copy_video, copy_audio, gpu_device)
        if log_cb:
            log_cb(f"[MP4 转换] 执行方案: {detail_label}")

        rc, err_msg = _run_ffmpeg_with_progress(
            cmd=cmd,
            total_duration=total_duration,
            detail_label=detail_label,
            cancel_token=cancel_token,
            progress_cb=progress_cb,
        )

        # Fallback 0: For Dolby Vision / special HEVC tags where forcing -tag:v hvc1 is rejected,
        # retry lossless stream copy once while preserving the native HEVC tag before re-encoding.
        if rc != 0 and copy_video and video_codec in smart_hevc_codecs:
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            cmd, detail_label, used_hw = build_command(
                copy_video, copy_audio, gpu_device, omit_hvc1_tag=True
            )
            rc, err_msg = _run_ffmpeg_with_progress(
                cmd=cmd,
                total_duration=total_duration,
                detail_label=detail_label,
                cancel_token=cancel_token,
                progress_cb=progress_cb,
            )

        # Fallback 1: If stream-copy muxing failed, retry with full transcoding on chosen GPU/CPU
        if rc != 0 and (copy_video or copy_audio):
            if log_cb:
                log_cb("[MP4 转换] 直接封装遇到时间戳/编码兼容问题，自动切换为完整重编码...")
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            cmd, detail_label, used_hw = build_command(False, False, gpu_device)
            if log_cb:
                log_cb(f"[MP4 转换] 执行方案: {detail_label}")
            rc, err_msg = _run_ffmpeg_with_progress(
                cmd=cmd,
                total_duration=total_duration,
                detail_label=detail_label,
                cancel_token=cancel_token,
                progress_cb=progress_cb,
            )

        # Fallback 2: If GPU hardware encoder failed on an unusual stream format, fall back cleanly to CPU
        if rc != 0 and used_hw:
            if log_cb:
                log_cb("[显卡加速回退] 硬件编码器遇到特殊像素格式，自动回退至 CPU 完成转码...")
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            cmd, detail_label, _ = build_command(False, False, "cpu")
            rc, err_msg = _run_ffmpeg_with_progress(
                cmd=cmd,
                total_duration=total_duration,
                detail_label=detail_label,
                cancel_token=cancel_token,
                progress_cb=progress_cb,
            )

        if rc != 0 or not os.path.isfile(temp_out):
            raise RuntimeError(f"FFmpeg 转换 MP4 失败 (退出码 {rc}): {err_msg or '未知错误'}")

        os.replace(temp_out, output_mp4_path)
        if progress_cb:
            progress_cb(
                ConvertProgress(
                    percent=100.0,
                    processed_seconds=total_duration or 0.0,
                    total_seconds=total_duration,
                    speed_text="",
                    detail="MP4 转换完成",
                )
            )
        if log_cb:
            size_mb = os.path.getsize(output_mp4_path) / (1024 * 1024)
            log_cb(f"[MP4 转换] 转换成功: {output_mp4_path} ({size_mb:.2f} MB)")
        return output_mp4_path
    finally:
        if os.path.exists(temp_out):
            try:
                os.remove(temp_out)
            except OSError:
                pass
