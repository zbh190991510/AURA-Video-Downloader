"""Unified video download, dynamic site quality probing & MP4 conversion orchestrator."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import yt_dlp

from .bilibili_auth import get_active_bilibili_cookiefile
from .douyin_extractor import (
    download_douyin_stream,
    is_douyin_url,
    probe_douyin_qualities,
)
from .ffmpeg_utils import convert_to_mp4, locate_ffmpeg
from .models import (
    CancelToken,
    ConvertMode,
    ConvertProgress,
    DownloadCancelledError,
    DownloadProgress,
    QualityChoice,
    TaskStage,
    VideoQualityOption,
    format_bytes,
    resolve_unique_mp4_path,
    sanitize_filename,
)
from .sniffer import (
    DEFAULT_USER_AGENT,
    DIRECT_VIDEO_EXTENSIONS,
    download_direct_stream,
    download_m3u8_stream,
    probe_direct_stream_quality,
    probe_m3u8_variants,
    sniff_video_source,
)

StageCallback = Callable[[TaskStage, str], None]
DownloadProgressCallback = Callable[[DownloadProgress], None]
ConvertProgressCallback = Callable[[ConvertProgress], None]
LogCallback = Callable[[str], None]

_URL_EXTRACT_RE = re.compile(
    r"https?://[^\s\"'<>，。！？；：、【】（）《》“”‘’]+", re.IGNORECASE
)
_TRAILING_PUNCT = "，。！？；：、）】》”’',.;!?)>"

_STATIC_IMAGE_EXTS = {
    "jpg", "jpeg", "png", "webp", "gif", "bmp", "svg", "ico", "avif", "jfif", "mhtml"
}
_STATIC_IMAGE_VCODECS = {"mjpeg", "png", "webp", "gif", "bmp", "tiff"}

_NON_IMAGE_FMT_FILTER = (
    "[ext!=jpg][ext!=jpeg][ext!=png][ext!=webp][ext!=gif][ext!=bmp][ext!=svg][ext!=ico][ext!=avif][ext!=mhtml]"
)


def parse_url_lines(raw_text: str) -> List[str]:
    """Extract clean HTTP/HTTPS URLs from multi-line input (supports pasted share text)."""
    urls: List[str] = []
    seen = set()
    for line in (raw_text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        matches = _URL_EXTRACT_RE.findall(stripped)
        for m in matches:
            cleaned = m.rstrip(_TRAILING_PUNCT)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                urls.append(cleaned)
    return urls


def _is_bilibili_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(d in host for d in ("bilibili.com", "b23.tv", "bilivideo.com", "hdslb.com"))


def _apply_site_auth_opts(url: str, ydl_opts: dict) -> None:
    """Attach saved Bilibili cookies & referer headers when accessing Bilibili URLs."""
    headers = dict(ydl_opts.get("http_headers") or {"User-Agent": DEFAULT_USER_AGENT})
    if _is_bilibili_url(url):
        headers["Referer"] = "https://www.bilibili.com/"
        cookie_path = get_active_bilibili_cookiefile()
        if cookie_path:
            ydl_opts["cookiefile"] = cookie_path
    ydl_opts["http_headers"] = headers


@dataclass
class ProbeQualitiesResult:
    source_url: str
    title: str
    site_name: str
    options: List[VideoQualityOption] = field(default_factory=list)
    hint: str = ""


def _short_vcodec_name(vcodec: str) -> str:
    vc = (vcodec or "").lower()
    if vc.startswith(("avc", "h264")):
        return "H.264"
    if vc.startswith(("hev", "hvc", "h265")):
        return "HEVC"
    if vc.startswith("av01") or vc == "av1":
        return "AV1"
    if vc.startswith("vp9") or vc.startswith("vp09"):
        return "VP9"
    return ""


# Official Bilibili player quality (qn) tier names matching Bilibili Web UI
_BILIBILI_QN_LABELS: Dict[int, str] = {
    127: "8K 超清",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "4K 超清",
    116: "1080P 60帧",
    112: "1080P 高码率",
    80: "1080P 高清",
    74: "720P 60帧",
    64: "720P 高清",
    32: "480P 清晰",
    16: "360P 流畅",
    6: "240P 极速",
}


def _format_fps_display(fps_raw: Optional[float]) -> Tuple[Optional[int], str]:
    """Convert raw float fps (e.g. 59.938, 29.97, 23.976, 30.0) into (rounded_int, '60帧')."""
    if not isinstance(fps_raw, (int, float)) or fps_raw <= 0:
        return None, "帧率未知"
    fps_int = int(round(float(fps_raw)))
    return fps_int, f"{fps_int}帧"


def _extract_raw_tier_title(fmt: dict, is_bili: bool) -> Tuple[Optional[int], str]:
    """Extract Bilibili qn & official tier title (e.g. '4K 超清', '1080P 60帧', '1080P 高码率') or platform note."""
    q_val = fmt.get("quality")
    qn_int = int(q_val) if isinstance(q_val, int) or (isinstance(q_val, float) and q_val.is_integer()) else None

    if is_bili and qn_int in _BILIBILI_QN_LABELS:
        return qn_int, _BILIBILI_QN_LABELS[qn_int]

    # Check format_note first, then format description (stripping leading "format_id - WxH " prefix if added by yt-dlp)
    note = str(fmt.get("format_note") or "").strip()
    if note.lower() in ("none", "dash video", "video only", "default"):
        note = ""

    fmt_desc = str(fmt.get("format") or "").strip()
    fmt_id = str(fmt.get("format_id") or "")
    if fmt_id and fmt_desc.startswith(f"{fmt_id} - "):
        fmt_desc = fmt_desc[len(fmt_id) + 3 :].strip()
        # Extract parenthesized note if yt-dlp formatted as "1920x1080 (1080P 高码率)"
        m = re.search(r"\(([^()]+)\)\s*$", fmt_desc)
        if m:
            fmt_desc = m.group(1).strip()
        elif re.fullmatch(r"\d+x\d+", fmt_desc):
            fmt_desc = ""

    if is_bili and fmt_desc:
        # Normalize yt-dlp's "4K 超高清" / "720P 准高清" to Bilibili Web UI's "4K 超清" / "720P 高清"
        normalized = fmt_desc.replace("4K 超高清", "4K 超清").replace("8K 超高清", "8K 超清")
        return qn_int, normalized

    return qn_int, (note or fmt_desc)


def _build_options_from_ytdlp_info(info: dict, source_url: str) -> List[VideoQualityOption]:
    formats = info.get("formats") or []
    extractor_key = str(info.get("extractor_key") or info.get("extractor") or "").lower()
    is_bili = ("bilibili" in extractor_key) or _is_bilibili_url(source_url)

    best_audio_bytes = 0
    for f in formats:
        if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none"):
            sz = f.get("filesize") or f.get("filesize_approx") or 0
            if isinstance(sz, (int, float)) and sz > best_audio_bytes:
                best_audio_bytes = int(sz)

    video_candidates: List[Tuple[Tuple[int, int, int, float, int], VideoQualityOption]] = []
    seen_tier_keys = set()

    # Sort raw formats so within each quality tier we pick the cleanest, best-performing stream first:
    # - For 2K/4K (>=1440p) or Bilibili high-bitrate/60fps/4K tiers (qn >= 112), strongly prefer HEVC (H.265)
    #   over legacy H.264/AVC (Bilibili's 4K AVC track suffers from fixed-GOP scene-cut macroblocking & ~70% bloat,
    #   while HEVC is crystal-clean and still instant-remuxes losslessly in our unified Smart Convert mode).
    # - For standard <=1080p tiers, keep H.264 preferred for universal legacy compatibility.
    def _raw_sort_key(fmt: dict) -> Tuple[int, int, int, int, float]:
        q_val = fmt.get("quality")
        qn = int(q_val) if isinstance(q_val, (int, float)) and is_bili else 0
        h = int(fmt.get("height") or 0)
        fps = int(round(float(fmt.get("fps") or 0.0)))
        vc = _short_vcodec_name(str(fmt.get("vcodec") or ""))
        prefer_hevc = (h >= 1440) or (is_bili and qn >= 112)
        if prefer_hevc:
            codec_pref = 4 if vc == "HEVC" else (3 if vc == "H.264" else (2 if vc == "AV1" else 1))
        else:
            codec_pref = 3 if vc == "H.264" else (2 if vc == "HEVC" else 1)
        tbr = float(fmt.get("tbr") or fmt.get("vbr") or 0.0)
        return (qn, h, fps, codec_pref, tbr)

    for fmt in sorted(formats, key=_raw_sort_key, reverse=True):
        ext = str(fmt.get("ext") or "").lower().lstrip(".")
        vcodec = str(fmt.get("vcodec") or "").lower()
        if vcodec in ("", "none") or ext in _STATIC_IMAGE_EXTS:
            continue
        if vcodec in _STATIC_IMAGE_VCODECS and not info.get("duration"):
            continue
        if "storyboard" in str(fmt.get("format_note") or "").lower():
            continue

        fmt_id = str(fmt.get("format_id") or "")
        height = int(fmt.get("height") or 0)
        width = int(fmt.get("width") or 0)
        fps_int, fps_label = _format_fps_display(fmt.get("fps"))
        tbr = float(fmt.get("tbr") or fmt.get("vbr") or 0.0)
        vc_tag = _short_vcodec_name(vcodec)

        qn_int, tier_title = _extract_raw_tier_title(fmt, is_bili)

        # Group duplicate codec variants (H.264 / HEVC / AV1) of the SAME quality tier into one clean option,
        # while strictly keeping distinct tiers (e.g. B站 4K 超清 qn=120, 1080P 60帧 qn=116, 1080P 高码率 qn=112, 1080P 高清 qn=80)!
        if is_bili and qn_int is not None:
            tier_key: tuple = ("bili_qn", qn_int)
        else:
            norm_note = re.sub(r"\s+", " ", tier_title).lower()
            tier_key = ("generic", height, fps_int or 0, norm_note or f"{height}p")

        if tier_key in seen_tier_keys:
            continue
        seen_tier_keys.add(tier_key)

        # Build primary quality title
        if tier_title:
            primary = tier_title
            if (
                not is_bili
                and height > 0
                and str(height) not in primary
                and not any(k in primary.lower() for k in ("4k", "8k", "2k"))
            ):
                primary = f"{primary} ({height}P)"
        elif height >= 4320:
            primary = "8K 超清"
        elif height >= 2160:
            primary = "4K 超清"
        elif height >= 1440:
            primary = f"2K 超清 ({height}P)"
        elif height == 1080 and fps_int and fps_int >= 50:
            primary = "1080P 60帧" if 55 <= fps_int <= 65 else f"1080P {fps_int}帧"
        elif height > 0:
            primary = f"{height}P 高清" if height >= 720 else f"{height}P 标清"
        else:
            primary = f"源站原画 ({fmt_id or ext})"

        # Always display frame rate (帧率) & video codec clearly after every quality option!
        meta_parts: List[str] = [fps_label]
        if width > 0 and height > 0:
            meta_parts.append(f"{width}×{height}")
        if vc_tag:
            meta_parts.append(vc_tag)

        v_size = fmt.get("filesize") or fmt.get("filesize_approx")
        duration = info.get("duration")
        if isinstance(v_size, (int, float)) and v_size > 0:
            est_total = int(v_size) + (best_audio_bytes if fmt.get("acodec") == "none" else 0)
            meta_parts.append(f"约 {format_bytes(est_total)}")
        elif tbr > 0 and isinstance(duration, (int, float)) and duration > 0:
            est_bytes = int((tbr * 1000.0 / 8.0) * float(duration)) + best_audio_bytes
            meta_parts.append(f"约 {format_bytes(est_bytes)}")

        label = f"{primary}  ({' · '.join(meta_parts)})"
        opt = VideoQualityOption(
            label=label,
            target_height=height if height > 0 else None,
            target_fps=fps_int,
            bili_qn=qn_int if is_bili else None,
            specific_format_id=fmt_id or None,
            probed_source_url=source_url,
        )
        sort_tuple = (
            qn_int if (is_bili and qn_int is not None) else 0,
            height,
            fps_int or 0,
            tbr,
            1 if vc_tag == "H.264" else 0,
        )
        video_candidates.append((sort_tuple, opt))

    video_candidates.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in video_candidates]


def probe_url_qualities(
    url: str,
    cancel_token: Optional[CancelToken] = None,
) -> ProbeQualitiesResult:
    """Probe the target URL and return the exact video quality options offered by that website."""
    token = cancel_token or CancelToken()
    token.raise_if_cancelled()

    if is_douyin_url(url):
        meta, dy_opts = probe_douyin_qualities(url, cancel_token=token)
        return ProbeQualitiesResult(
            source_url=url,
            title=meta.title,
            site_name="抖音无水印直连",
            options=dy_opts,
        )

    if not _is_explicit_stream_url(url):
        ydl_opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 15,
            "logger": _YtDlpLogger(None, token),
        }
        _apply_site_auth_opts(url, ydl_opts)

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if info and isinstance(info, dict):
                    if "entries" in info and info["entries"]:
                        first_entry = next((e for e in info["entries"] if isinstance(e, dict)), None)
                        if first_entry:
                            info = first_entry
                    options = _build_options_from_ytdlp_info(info, url)
                    if options:
                        title = sanitize_filename(str(info.get("title") or "视频"))
                        site = str(info.get("extractor_key") or info.get("extractor") or "平台解析")
                        hint = ""
                        if _is_bilibili_url(url) and not get_active_bilibili_cookiefile():
                            hint = "未登录 B 站账号，点击右上角「B站扫码登录」可解锁 1080P高码率 / 60帧 / 4K 超清"
                        return ProbeQualitiesResult(
                            source_url=url,
                            title=title,
                            site_name=site,
                            options=options,
                            hint=hint,
                        )
        except DownloadCancelledError:
            raise
        except Exception:
            pass

    # Fallback: Deep HTML webpage & HLS (.m3u8) / Direct stream sniffer
    token.raise_if_cancelled()
    sniffed = sniff_video_source(url, cancel_token=token, log_cb=None)
    clean_title = sanitize_filename(sniffed.title)
    if sniffed.media_kind == "m3u8":
        opts = probe_m3u8_variants(
            m3u8_url=sniffed.media_url,
            referer=sniffed.referer,
            source_page_url=url,
        )
        return ProbeQualitiesResult(
            source_url=url,
            title=clean_title,
            site_name="HLS 流媒体",
            options=opts,
        )
    else:
        opt = probe_direct_stream_quality(
            stream_url=sniffed.media_url,
            referer=sniffed.referer,
            source_page_url=url,
        )
        return ProbeQualitiesResult(
            source_url=url,
            title=clean_title,
            site_name="网页直链",
            options=[opt],
        )


@dataclass
class _CapturedYtDlpItem:
    title: str
    raw_files: List[str]
    duration: Optional[float]
    extractor: str


class _RawDownloadYoutubeDL(yt_dlp.YoutubeDL):
    """YoutubeDL subclass that downloads raw stream(s) and defers merging/conversion to our MP4 engine."""

    def __init__(self, params: Optional[dict] = None, auto_init: bool = True) -> None:
        super().__init__(params=params, auto_init=auto_init)
        self.captured_items: List[_CapturedYtDlpItem] = []

    def process_info(self, info_dict: dict) -> None:
        ext = str(info_dict.get("ext") or "").lower().lstrip(".")
        media_url_path = urlparse(str(info_dict.get("url") or "")).path.lower()
        vcodec = str(info_dict.get("vcodec") or "").lower()
        acodec = str(info_dict.get("acodec") or "").lower()
        duration = info_dict.get("duration")

        if ext in _STATIC_IMAGE_EXTS or any(
            media_url_path.endswith(f".{img_ext}") for img_ext in _STATIC_IMAGE_EXTS
        ):
            raise yt_dlp.utils.DownloadError(
                f"跳过静态图片资源 ({ext or os.path.splitext(media_url_path)[1]})，非有效视频流"
            )
        if vcodec in _STATIC_IMAGE_VCODECS and not duration and acodec in ("", "none"):
            raise yt_dlp.utils.DownloadError(f"跳过单帧图片编码 ({vcodec})，非有效视频流")

        super().process_info(info_dict)

    def post_process(self, filename: str, info: dict, files_to_move: Optional[dict] = None) -> dict:
        info["filepath"] = filename
        merge_list = info.get("__files_to_merge")
        if merge_list:
            raw_files = [p for p in merge_list if p and os.path.isfile(p)]
        else:
            raw_files = [filename] if filename and os.path.isfile(filename) else []

        if not raw_files and files_to_move:
            for src_path in files_to_move.keys():
                if src_path and os.path.isfile(src_path):
                    raw_files.append(src_path)

        title = info.get("title") or info.get("id") or "video"
        duration = info.get("duration")
        extractor = info.get("extractor_key") or info.get("extractor") or "yt-dlp"
        self.captured_items.append(
            _CapturedYtDlpItem(
                title=str(title),
                raw_files=raw_files,
                duration=float(duration) if isinstance(duration, (int, float)) else None,
                extractor=str(extractor),
            )
        )
        return info


class _YtDlpLogger:
    def __init__(self, log_cb: Optional[LogCallback], cancel_token: CancelToken) -> None:
        self._log_cb = log_cb
        self._cancel = cancel_token

    def debug(self, msg: str) -> None:
        self._cancel.raise_if_cancelled()
        if msg.startswith("[debug] "):
            return
        if self._log_cb and any(
            msg.startswith(prefix) for prefix in ("[info]", "[download] Destination:")
        ):
            self._log_cb(f"[解析器] {msg}")

    def info(self, msg: str) -> None:
        self._cancel.raise_if_cancelled()

    def warning(self, msg: str) -> None:
        self._cancel.raise_if_cancelled()
        if self._log_cb and "Falling back on generic" not in msg:
            self._log_cb(f"[提示] {msg}")

    def error(self, msg: str) -> None:
        if self._log_cb:
            self._log_cb(f"[解析提示] {msg}")


def _normalize_quality_opt(quality: QualityChoice | VideoQualityOption) -> VideoQualityOption:
    if isinstance(quality, VideoQualityOption):
        return quality
    return VideoQualityOption.from_legacy_choice(quality)


def _build_ytdlp_format(url: str, quality_opt: VideoQualityOption) -> str:
    """Build yt-dlp format selector supporting exact probed format_id, Bilibili qn tiers, & batch fallback."""
    f = _NON_IMAGE_FMT_FILTER
    selectors: List[str] = []

    # 1. Exact format_id match when downloading the exact URL that was probed
    if (
        quality_opt.specific_format_id
        and quality_opt.probed_source_url
        and quality_opt.probed_source_url == url
    ):
        fid = quality_opt.specific_format_id
        selectors.append(f"{fid}+bestaudio/{fid}")

    # 2. Exact Bilibili qn tier match + closest-lower qn fallback across multi-video Bilibili queues
    #    For high tiers (qn >= 112: 1080P高码率 / 1080P60 / 4K / HDR / 8K), prefer clean HEVC over legacy AVC.
    if quality_opt.bili_qn is not None and _is_bilibili_url(url):
        qn = quality_opt.bili_qn
        if qn >= 112:
            selectors.append(f"bestvideo[quality={qn}][vcodec^=hvc]{f}+bestaudio/bestvideo[quality={qn}][vcodec^=hev]{f}+bestaudio")
        selectors.append(f"bestvideo[quality={qn}]{f}+bestaudio/best[quality={qn}]{f}")
        selectors.append(f"bestvideo[quality<={qn}]{f}+bestaudio/best[quality<={qn}]{f}")

    # 3. Resolution + FPS tier match with automatic closest-highest fallback for batch queues
    max_h = quality_opt.target_height
    max_fps = quality_opt.target_fps
    if max_h is not None:
        if max_h >= 1440:
            selectors.append(
                f"bestvideo[height<={max_h}][height>=1440][vcodec^=hvc]{f}+bestaudio/"
                f"bestvideo[height<={max_h}][height>=1440][vcodec^=hev]{f}+bestaudio"
            )
        if max_fps and max_fps < 50:
            selectors.append(
                f"bestvideo[height<={max_h}][fps<=35]{f}+bestaudio/best[height<={max_h}][fps<=35]{f}"
            )
        selectors.append(
            f"bestvideo[height<={max_h}]{f}+bestaudio/best[height<={max_h}]{f}"
        )
    else:
        # Auto-best: prefer clean HEVC for 2K/4K+ or Bilibili high-bitrate tiers before generic bestvideo
        if _is_bilibili_url(url):
            selectors.append(
                f"bestvideo[quality>=112][vcodec^=hvc]{f}+bestaudio/"
                f"bestvideo[quality>=112][vcodec^=hev]{f}+bestaudio"
            )
        selectors.append(
            f"bestvideo[height>=1440][vcodec^=hvc]{f}+bestaudio/"
            f"bestvideo[height>=1440][vcodec^=hev]{f}+bestaudio"
        )

    # 4. Universal highest-available fallback so batch items without lower tiers never fail
    selectors.append(f"bestvideo{f}+bestaudio/best{f}")
    return "/".join(selectors)


def _is_explicit_stream_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    query = urlparse(url).query.lower()
    if path.endswith(".m3u8") or ".m3u8" in path or "m3u8" in query:
        return True
    return any(path.endswith(ext) for ext in DIRECT_VIDEO_EXTENSIONS)


def _download_via_ytdlp(
    url: str,
    temp_dir: str,
    quality: VideoQualityOption,
    cancel_token: CancelToken,
    stage_cb: Optional[StageCallback],
    download_cb: Optional[DownloadProgressCallback],
    log_cb: Optional[LogCallback],
) -> _CapturedYtDlpItem:
    cancel_token.raise_if_cancelled()
    ffmpeg_exe = locate_ffmpeg()

    seen_files: List[str] = []
    expected_streams = 1

    def _progress_hook(d: dict) -> None:
        nonlocal expected_streams
        cancel_token.raise_if_cancelled()
        status = d.get("status")
        info_dict = d.get("info_dict") or {}

        req_fmts = info_dict.get("requested_formats")
        if isinstance(req_fmts, list) and len(req_fmts) > 1:
            expected_streams = len(req_fmts)

        fn = d.get("filename") or d.get("tmpfilename") or ""
        if fn and fn not in seen_files:
            seen_files.append(fn)
        stream_idx = max(1, len(seen_files))
        total_streams = max(expected_streams, stream_idx)

        if status == "downloading":
            if stage_cb:
                title = info_dict.get("title") or ""
                stage_cb(TaskStage.DOWNLOADING, str(title))

            downloaded = int(d.get("downloaded_bytes") or 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            total_int = int(total) if isinstance(total, (int, float)) and total > 0 else None
            speed = d.get("speed")
            speed_f = float(speed) if isinstance(speed, (int, float)) and speed > 0 else None
            eta = d.get("eta")
            eta_i = int(eta) if isinstance(eta, (int, float)) and eta >= 0 else None

            if total_int:
                stream_pct = min(100.0, (downloaded / total_int) * 100.0)
            elif d.get("fragment_count") and d.get("fragment_index") is not None:
                fc = max(1, int(d["fragment_count"]))
                fi = min(fc, int(d["fragment_index"]))
                stream_pct = (fi / fc) * 100.0
            else:
                stream_pct = 0.0

            if total_streams == 2:
                if stream_idx == 1:
                    overall_pct = stream_pct * 0.86
                    label = "视频流 1/2"
                else:
                    overall_pct = 86.0 + stream_pct * 0.14
                    label = "音频流 2/2"
            elif total_streams > 2:
                span = 100.0 / total_streams
                overall_pct = (stream_idx - 1) * span + (stream_pct / 100.0) * span
                label = f"媒体流 {stream_idx}/{total_streams}"
            else:
                overall_pct = stream_pct
                frag_c = d.get("fragment_count")
                frag_i = d.get("fragment_index")
                if frag_c and frag_i is not None:
                    label = f"分片 {min(int(frag_c), int(frag_i))}/{int(frag_c)}"
                else:
                    label = "主视频流"

            if download_cb:
                download_cb(
                    DownloadProgress(
                        percent=min(99.9, max(0.0, overall_pct)),
                        downloaded_bytes=downloaded,
                        total_bytes=total_int,
                        speed_bps=speed_f,
                        eta_seconds=eta_i,
                        detail=label,
                    )
                )
        elif status == "finished":
            if download_cb and stream_idx >= total_streams:
                downloaded = int(d.get("downloaded_bytes") or d.get("total_bytes") or 0)
                download_cb(
                    DownloadProgress(
                        percent=100.0,
                        downloaded_bytes=downloaded,
                        total_bytes=downloaded or None,
                        speed_bps=None,
                        eta_seconds=0,
                        detail="原始流下载完成",
                    )
                )

    outtmpl = os.path.join(temp_dir, "raw_%(id)s_%(format_id)s.%(ext)s")
    ydl_opts: dict = {
        "format": _build_ytdlp_format(url, quality),
        "outtmpl": outtmpl,
        "noplaylist": True,
        "ffmpeg_location": ffmpeg_exe,
        "fixup": "never",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "concurrent_fragment_downloads": 6,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 20,
        "progress_hooks": [_progress_hook],
        "logger": _YtDlpLogger(log_cb, cancel_token),
    }
    # Prefer HEVC over bloated legacy AVC on 2K/4K & Bilibili high-tier auto-selection
    if not (quality.specific_format_id and quality.probed_source_url == url):
        if (
            quality.target_height is None
            or quality.target_height >= 1440
            or (quality.bili_qn is not None and quality.bili_qn >= 112)
        ):
            ydl_opts["format_sort"] = ["res", "fps", "vcodec:h265"]
    _apply_site_auth_opts(url, ydl_opts)

    if log_cb:
        auth_note = " (已携带 B站登录态 Cookie)" if ydl_opts.get("cookiefile") else ""
        log_cb(f"[视频引擎] 正在通过多平台解析引擎提取{auth_note}: {url}")

    with _RawDownloadYoutubeDL(ydl_opts) as ydl:
        ydl.download([url])
        if not ydl.captured_items:
            found = [
                os.path.join(temp_dir, f)
                for f in os.listdir(temp_dir)
                if os.path.isfile(os.path.join(temp_dir, f)) and not f.endswith(".part")
            ]
            if not found:
                raise RuntimeError("未获取到任何已下载的视频流文件")
            item = _CapturedYtDlpItem(
                title="video",
                raw_files=found,
                duration=None,
                extractor="yt-dlp",
            )
        else:
            item = ydl.captured_items[0]

        valid_raw = [
            p
            for p in item.raw_files
            if os.path.splitext(p)[1].lower().lstrip(".") not in _STATIC_IMAGE_EXTS
        ]
        if not valid_raw:
            raise RuntimeError("提取结果仅包含静态图片，无有效视频轨道")
        item.raw_files = valid_raw
        return item


def _download_via_sniffer(
    url: str,
    temp_dir: str,
    quality: VideoQualityOption,
    cancel_token: CancelToken,
    stage_cb: Optional[StageCallback],
    download_cb: Optional[DownloadProgressCallback],
    log_cb: Optional[LogCallback],
) -> _CapturedYtDlpItem:
    sniffed = sniff_video_source(url, cancel_token=cancel_token, log_cb=log_cb)
    if stage_cb:
        stage_cb(TaskStage.DOWNLOADING, sniffed.title)

    if sniffed.media_kind == "m3u8":
        raw_path, duration = download_m3u8_stream(
            m3u8_url=sniffed.media_url,
            dest_dir=temp_dir,
            referer=sniffed.referer,
            quality=quality,
            cancel_token=cancel_token,
            progress_cb=download_cb,
            log_cb=log_cb,
        )
        return _CapturedYtDlpItem(
            title=sniffed.title,
            raw_files=[raw_path],
            duration=duration,
            extractor="HLS/m3u8 爬虫",
        )
    else:
        raw_path = download_direct_stream(
            url=sniffed.media_url,
            dest_dir=temp_dir,
            referer=sniffed.referer,
            cancel_token=cancel_token,
            progress_cb=download_cb,
            log_cb=log_cb,
        )
        return _CapturedYtDlpItem(
            title=sniffed.title,
            raw_files=[raw_path],
            duration=None,
            extractor="网页直链爬虫",
        )


def download_and_convert_video(
    url: str,
    output_dir: str,
    quality: QualityChoice | VideoQualityOption,
    convert_mode: ConvertMode,
    cancel_token: CancelToken,
    gpu_device: str = "auto",
    stage_cb: Optional[StageCallback] = None,
    download_cb: Optional[DownloadProgressCallback] = None,
    convert_cb: Optional[ConvertProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
) -> Tuple[str, str]:
    """Full 2-stage pipeline for one URL:
    1. Crawl/sniff & download raw video/audio stream(s) with real-time progress
    2. Merge & convert to standard MP4 (H.264 or HEVC/H.265) on selected GPU/CPU with real-time progress
    """
    os.makedirs(output_dir, exist_ok=True)
    cache_root = os.path.join(output_dir, ".vdl_temp")
    os.makedirs(cache_root, exist_ok=True)
    temp_dir = tempfile.mkdtemp(prefix=f"task_{uuid.uuid4().hex[:8]}_", dir=cache_root)
    q_opt = _normalize_quality_opt(quality)

    try:
        if stage_cb:
            stage_cb(TaskStage.SNIFFING, "")

        captured: Optional[_CapturedYtDlpItem] = None
        if is_douyin_url(url):
            if log_cb:
                log_cb(f"[抖音引擎] 正在解析抖音分享链接与无水印源流: {url}")
            raw_path, dy_title, dy_dur = download_douyin_stream(
                url=url,
                dest_dir=temp_dir,
                quality=q_opt,
                cancel_token=cancel_token,
                stage_cb=stage_cb,
                progress_cb=download_cb,
                log_cb=log_cb,
            )
            captured = _CapturedYtDlpItem(
                title=dy_title,
                raw_files=[raw_path],
                duration=dy_dur,
                extractor="抖音无水印引擎",
            )
        elif _is_explicit_stream_url(url):
            try:
                captured = _download_via_sniffer(
                    url=url,
                    temp_dir=temp_dir,
                    quality=q_opt,
                    cancel_token=cancel_token,
                    stage_cb=stage_cb,
                    download_cb=download_cb,
                    log_cb=log_cb,
                )
            except DownloadCancelledError:
                raise
            except Exception as sniff_err:
                if log_cb:
                    log_cb(f"[引擎切换] 直链下载尝试切换至 yt-dlp 引擎 ({sniff_err})")
                captured = _download_via_ytdlp(
                    url=url,
                    temp_dir=temp_dir,
                    quality=q_opt,
                    cancel_token=cancel_token,
                    stage_cb=stage_cb,
                    download_cb=download_cb,
                    log_cb=log_cb,
                )
        else:
            try:
                captured = _download_via_ytdlp(
                    url=url,
                    temp_dir=temp_dir,
                    quality=q_opt,
                    cancel_token=cancel_token,
                    stage_cb=stage_cb,
                    download_cb=download_cb,
                    log_cb=log_cb,
                )
            except DownloadCancelledError:
                raise
            except Exception as ytdlp_err:
                if log_cb:
                    log_cb("[引擎切换] 平台规则未命中，自动启动深度网页爬虫嗅探...")
                try:
                    captured = _download_via_sniffer(
                        url=url,
                        temp_dir=temp_dir,
                        quality=q_opt,
                        cancel_token=cancel_token,
                        stage_cb=stage_cb,
                        download_cb=download_cb,
                        log_cb=log_cb,
                    )
                except DownloadCancelledError:
                    raise
                except Exception as sniff_err:
                    raise RuntimeError(
                        f"无法从该链接提取视频。\n• 平台解析: {ytdlp_err}\n• 网页嗅探: {sniff_err}"
                    ) from sniff_err

        cancel_token.raise_if_cancelled()
        clean_title = sanitize_filename(captured.title)
        target_mp4 = resolve_unique_mp4_path(output_dir, clean_title)

        if stage_cb:
            stage_cb(TaskStage.CONVERTING, clean_title)

        final_mp4 = convert_to_mp4(
            input_files=captured.raw_files,
            output_mp4_path=target_mp4,
            mode=convert_mode,
            cancel_token=cancel_token,
            known_duration=captured.duration,
            gpu_device=gpu_device,
            progress_cb=convert_cb,
            log_cb=log_cb,
        )

        if stage_cb:
            stage_cb(TaskStage.COMPLETED, clean_title)

        return final_mp4, clean_title
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        try:
            if os.path.isdir(cache_root) and not os.listdir(cache_root):
                os.rmdir(cache_root)
        except OSError:
            pass
