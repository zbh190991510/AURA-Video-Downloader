"""Core data models, cancellation primitives, and formatting utilities."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class DownloadCancelledError(Exception):
    """Raised when the user cancels an active download or conversion task."""


class ConvertMode(str, Enum):
    SMART = "smart"
    FORCE_H264 = "h264"
    FORCE_HEVC = "hevc"
    FAST_COPY = "copy"

    @classmethod
    def _missing_(cls, value: object) -> Optional["ConvertMode"]:
        # Backward compatibility for configs previously saved with "smart_hevc"
        if value == "smart_hevc":
            return cls.SMART
        return None

    @property
    def label(self) -> str:
        labels = {
            ConvertMode.SMART: "智能转换（推荐 · H.264/AVC/HEVC/H.265 自动秒封装，其余转 H.264）",
            ConvertMode.FORCE_H264: "强制重编码 H.264 / AVC（全设备最高兼容性）",
            ConvertMode.FORCE_HEVC: "强制重编码 HEVC / H.265（高画质高压缩 · 更小体积）",
            ConvertMode.FAST_COPY: "极速无损封装（仅转换 MP4 容器 · 不重编码）",
        }
        return labels[self]


class QualityChoice(str, Enum):
    BEST = "best"
    P1080 = "1080"
    P720 = "720"
    P480 = "480"

    @property
    def label(self) -> str:
        labels = {
            QualityChoice.BEST: "最高画质（原画 / 4K / 1080P）",
            QualityChoice.P1080: "1080P 超清",
            QualityChoice.P720: "720P 高清",
            QualityChoice.P480: "480P 标清",
        }
        return labels[self]

    @property
    def max_height(self) -> Optional[int]:
        if self == QualityChoice.BEST:
            return None
        return int(self.value)


@dataclass
class VideoQualityOption:
    """Represents a dynamically probed quality option from a target video webpage or stream."""

    label: str
    target_height: Optional[int] = None
    target_fps: Optional[int] = None
    bili_qn: Optional[int] = None
    specific_format_id: Optional[str] = None
    specific_stream_url: Optional[str] = None
    probed_source_url: str = ""

    @classmethod
    def default_auto_best(cls) -> "VideoQualityOption":
        return cls(label="自动最高画质（粘贴链接后自动获取源站画质）", target_height=None)

    @classmethod
    def from_legacy_choice(cls, choice: QualityChoice) -> "VideoQualityOption":
        return cls(label=choice.label, target_height=choice.max_height)


class TaskStage(str, Enum):
    WAITING = "等待中"
    SNIFFING = "正在解析网页"
    DOWNLOADING = "正在下载视频"
    CONVERTING = "正在转换 MP4"
    COMPLETED = "已完成"
    FAILED = "失败"
    CANCELLED = "已取消"


@dataclass
class DownloadProgress:
    percent: float
    downloaded_bytes: int = 0
    total_bytes: Optional[int] = None
    speed_bps: Optional[float] = None
    eta_seconds: Optional[int] = None
    detail: str = ""


@dataclass
class ConvertProgress:
    percent: float
    processed_seconds: float = 0.0
    total_seconds: Optional[float] = None
    speed_text: str = ""
    detail: str = ""


@dataclass
class VideoTask:
    index: int
    url: str
    title: str = ""
    stage: TaskStage = TaskStage.WAITING
    download_percent: float = 0.0
    convert_percent: float = 0.0
    output_path: Optional[str] = None
    error_message: str = ""
    extractor_name: str = ""


class CancelToken:
    """Thread-safe cancellation token capable of aborting active subprocesses."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._processes: List[subprocess.Popen] = []

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            procs = list(self._processes)
        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise DownloadCancelledError("任务已被用户取消")

    def register_process(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._processes.append(proc)
        if self._event.is_set():
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass

    def unregister_process(self, proc: subprocess.Popen) -> None:
        with self._lock:
            if proc in self._processes:
                self._processes.remove(proc)


def format_bytes(num_bytes: Optional[float]) -> str:
    if num_bytes is None or num_bytes < 0:
        return "--"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


def format_speed(bps: Optional[float]) -> str:
    if bps is None or bps <= 0:
        return "--/s"
    return f"{format_bytes(bps)}/s"


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE_COLLAPSE = re.compile(r"\s+")


def _repair_latin1_mojibake(text: str) -> str:
    """Repair UTF-8 bytes misdecoded as ISO-8859-1 (common on HTML pages missing HTTP charset header)."""
    if not text:
        return text
    if any(ord(ch) >= 128 for ch in text) and all(ord(ch) <= 255 for ch in text):
        try:
            return text.encode("latin-1").decode("utf-8")
        except UnicodeDecodeError:
            if any(0x80 <= ord(ch) <= 0x9F for ch in text):
                try:
                    return text.encode("latin-1").decode("gb18030")
                except UnicodeDecodeError:
                    pass
    return text


def sanitize_filename(name: str, fallback: str = "video") -> str:
    repaired = _repair_latin1_mojibake((name or "").strip())
    cleaned = _INVALID_FILENAME_CHARS.sub("_", repaired)
    cleaned = _WHITESPACE_COLLAPSE.sub(" ", cleaned).strip(" .")
    if len(cleaned) > 120:
        cleaned = cleaned[:120].rstrip(" .")
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if not cleaned or cleaned.upper() in reserved:
        cleaned = fallback
    return cleaned


def resolve_unique_mp4_path(output_dir: str, title: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    base = sanitize_filename(title)
    candidate = os.path.join(output_dir, f"{base}.mp4")
    counter = 1
    while os.path.exists(candidate):
        candidate = os.path.join(output_dir, f"{base} ({counter}).mp4")
        counter += 1
    return candidate
