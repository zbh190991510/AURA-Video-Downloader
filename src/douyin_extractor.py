"""Douyin (抖音) watermark-free video resolver, multi-tier quality prober, and stream downloader.

Supports all common Douyin URL formats without requiring user cookies:
- Short mobile share URLs & pasted share text: https://v.douyin.com/xxxxxx/
- Desktop video & note pages: https://www.douyin.com/video/<aweme_id>
- Desktop feed / discover / profile modal links: https://www.douyin.com/jingxuan?modal_id=<aweme_id>
- Mobile share pages: https://www.iesdouyin.com/share/video/<aweme_id>/
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import requests

from .models import (
    CancelToken,
    DownloadProgress,
    TaskStage,
    VideoQualityOption,
    format_bytes,
    sanitize_filename,
)
from .sniffer import _probe_stream_sample_fps_and_res, download_direct_stream

LogCallback = Callable[[str], None]
StageCallback = Callable[[TaskStage, str], None]
DownloadProgressCallback = Callable[[DownloadProgress], None]

DOUYIN_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.4 Mobile/15E148 Safari/604.1"
)

_AWEME_PATH_ID_RE = re.compile(r"/(?:video|note|slides)/(\d{15,22})")
_ROUTER_DATA_PREFIX_RE = re.compile(r"window\._ROUTER_DATA\s*=\s*")


@dataclass
class DouyinVideoMeta:
    aweme_id: str
    title: str
    author: str
    video_uri: str
    width: int = 0
    height: int = 0
    duration_seconds: Optional[float] = None
    fallback_urls: List[str] = field(default_factory=list)
    share_referer: str = "https://www.iesdouyin.com/"


def is_douyin_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(d in host for d in ("douyin.com", "iesdouyin.com"))


def _extract_aweme_id_from_url(url: str) -> Optional[str]:
    parsed = urlparse(url)
    m = _AWEME_PATH_ID_RE.search(parsed.path or "")
    if m:
        return m.group(1)
    qs = parse_qs(parsed.query or "")
    for key in ("modal_id", "vid", "aweme_id", "item_ids"):
        vals = qs.get(key)
        if vals:
            first = str(vals[0]).split(",")[0].strip()
            if first.isdigit() and 15 <= len(first) <= 22:
                return first
    return None


def _extract_router_data_json(html_text: str) -> Optional[dict]:
    m = _ROUTER_DATA_PREFIX_RE.search(html_text)
    if not m:
        return None
    idx = html_text.find("{", m.end())
    if idx < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html_text, idx)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _find_first_aweme_item(router_data: dict) -> Optional[dict]:
    loader = router_data.get("loaderData")
    if not isinstance(loader, dict):
        return None
    for val in loader.values():
        if not isinstance(val, dict):
            continue
        vres = val.get("videoInfoRes")
        if isinstance(vres, dict):
            item_list = vres.get("item_list")
            if isinstance(item_list, list) and item_list and isinstance(item_list[0], dict):
                return item_list[0]
    return None


def resolve_douyin_video(
    url: str,
    cancel_token: Optional[CancelToken] = None,
    timeout: int = 15,
) -> DouyinVideoMeta:
    """Resolve any Douyin URL into clean watermark-free video metadata via SSR share endpoint."""
    token = cancel_token or CancelToken()
    token.raise_if_cancelled()

    headers = {
        "User-Agent": DOUYIN_MOBILE_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }

    session = requests.Session()
    aweme_id = _extract_aweme_id_from_url(url)
    html_text = ""
    final_url = url

    if aweme_id:
        share_url = f"https://www.iesdouyin.com/share/video/{aweme_id}/"
        resp = session.get(share_url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        final_url = resp.url
        html_text = resp.text
    else:
        resp = session.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        final_url = resp.url
        html_text = resp.text
        aweme_id = _extract_aweme_id_from_url(final_url)
        if "_ROUTER_DATA" not in html_text and aweme_id:
            token.raise_if_cancelled()
            share_url = f"https://www.iesdouyin.com/share/video/{aweme_id}/"
            resp2 = session.get(share_url, headers=headers, timeout=timeout, allow_redirects=True)
            resp2.raise_for_status()
            final_url = resp2.url
            html_text = resp2.text

    router_data = _extract_router_data_json(html_text)
    if not router_data:
        raise RuntimeError("未能从抖音分享页提取到视频元数据 (_ROUTER_DATA)")

    item = _find_first_aweme_item(router_data)
    if not item:
        raise RuntimeError("该抖音分享链接未返回有效视频条目（作品可能已删除或设为私密）")

    aweme_id = str(item.get("aweme_id") or aweme_id or "")
    video = item.get("video") or {}
    play_addr = video.get("play_addr") or {}
    video_uri = str(play_addr.get("uri") or "").strip()
    raw_urls = [str(u) for u in (play_addr.get("url_list") or []) if u]

    images = item.get("images")
    if isinstance(images, list) and len(images) > 0:
        if not video_uri or video_uri.startswith("http") or any(".mp3" in u.lower() for u in raw_urls):
            raise RuntimeError("该抖音链接为图文图集作品，不包含可下载的视频流")

    clean_fallbacks = [u.replace("/playwm/", "/play/") for u in raw_urls]
    if not video_uri and not clean_fallbacks:
        raise RuntimeError("未能在抖音作品数据中找到可播放的视频源地址")

    desc = str(item.get("desc") or "").strip()
    author = str((item.get("author") or {}).get("nickname") or "").strip()
    if desc:
        raw_title = desc
    elif author and aweme_id:
        raw_title = f"{author}_{aweme_id}"
    elif author:
        raw_title = f"{author}_抖音视频"
    else:
        raw_title = f"抖音视频_{aweme_id or 'clip'}"

    dur_raw = video.get("duration")
    dur_sec: Optional[float] = None
    if isinstance(dur_raw, (int, float)) and dur_raw > 0:
        dur_sec = float(dur_raw) / 1000.0 if dur_raw > 300 else float(dur_raw)

    return DouyinVideoMeta(
        aweme_id=aweme_id,
        title=sanitize_filename(raw_title),
        author=author,
        video_uri=video_uri,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        duration_seconds=dur_sec,
        fallback_urls=clean_fallbacks,
        share_referer=final_url or "https://www.iesdouyin.com/",
    )


def build_douyin_play_url(video_uri: str, ratio: str = "1080p") -> str:
    return f"https://aweme.snssdk.com/aweme/v1/play/?video_id={video_uri}&ratio={ratio}&line=0"


def _probe_single_ratio_tier(
    play_url: str,
    tier_height_hint: int,
    tier_title: str,
    timeout: int = 10,
) -> Optional[Tuple[int, Optional[int], Optional[int], Optional[int], Optional[int], str]]:
    """Probe one Douyin ratio URL for (short_side, width, height, fps_int, total_bytes, play_url)."""
    headers = {
        "User-Agent": DOUYIN_MOBILE_UA,
        "Referer": "https://www.iesdouyin.com/",
        "Range": "bytes=0-327679",
    }
    try:
        with requests.get(
            play_url, headers=headers, stream=True, timeout=timeout, allow_redirects=True
        ) as resp:
            if resp.status_code not in (200, 206):
                return None
            total_bytes: Optional[int] = None
            cr = resp.headers.get("Content-Range") or ""
            if "/" in cr:
                tail = cr.rsplit("/", 1)[-1].strip()
                if tail.isdigit():
                    total_bytes = int(tail)
            if total_bytes is None:
                cl = resp.headers.get("Content-Length") or ""
                if cl.isdigit():
                    total_bytes = int(cl)

            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    buf.extend(chunk)
                if len(buf) >= 327680:
                    break
        if len(buf) < 1024:
            return None
        w, h, fps = _probe_stream_sample_fps_and_res(bytes(buf), suffix=".mp4")
        fps_int = int(round(fps)) if (fps and fps > 0) else None
        short_side = min(w, h) if (w and h) else tier_height_hint
        return (short_side, w, h, fps_int, total_bytes, play_url)
    except Exception:
        return None


def probe_douyin_qualities(
    url: str,
    cancel_token: Optional[CancelToken] = None,
) -> Tuple[DouyinVideoMeta, List[VideoQualityOption]]:
    """Probe real watermark-free resolution tiers & frame rates offered by Douyin for this video."""
    token = cancel_token or CancelToken()
    meta = resolve_douyin_video(url, cancel_token=token)
    token.raise_if_cancelled()

    if not meta.video_uri:
        fallback = meta.fallback_urls[0]
        opt = VideoQualityOption(
            label="抖音无水印原画  (30帧 · MP4)",
            target_height=min(meta.width, meta.height) if (meta.width and meta.height) else None,
            target_fps=30,
            specific_stream_url=fallback,
            probed_source_url=url,
        )
        return meta, [opt]

    ratio_specs = [
        ("1080p", 1080, "1080P 无水印原画"),
        ("720p", 720, "720P 高清"),
        ("540p", 540, "540P 标清"),
    ]

    probed_rows = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            (
                ratio_name,
                default_title,
                pool.submit(
                    _probe_single_ratio_tier,
                    build_douyin_play_url(meta.video_uri, ratio_name),
                    hint_h,
                    default_title,
                ),
            )
            for ratio_name, hint_h, default_title in ratio_specs
        ]
        for ratio_name, default_title, fut in futs:
            token.raise_if_cancelled()
            res = fut.result()
            if res is not None:
                probed_rows.append((ratio_name, default_title, res))

    options: List[VideoQualityOption] = []
    seen_signatures = set()

    for _ratio_name, default_title, (short_side, w, h, fps_int, total_bytes, play_url) in probed_rows:
        # Deduplicate identical streams when Douyin serves the same native file for 1080p & 720p
        sig = (total_bytes, w, h) if total_bytes else (w, h, _ratio_name)
        if sig in seen_signatures:
            continue
        seen_signatures.add(sig)

        if short_side >= 1000:
            title = "1080P 60帧 无水印" if (fps_int and fps_int >= 50) else "1080P 无水印原画"
        elif short_side >= 700:
            title = "720P 60帧 高清" if (fps_int and fps_int >= 50) else "720P 高清"
        elif short_side > 0:
            title = f"{short_side}P 标清" if short_side not in (540, 576) else "540P 标清"
        else:
            title = default_title

        fps_str = f"{fps_int}帧" if fps_int else "30帧"
        parts = [fps_str]
        if w and h:
            parts.append(f"{w}×{h}")
        if total_bytes and total_bytes > 0:
            parts.append(format_bytes(total_bytes))

        options.append(
            VideoQualityOption(
                label=f"{title}  ({' · '.join(parts)})",
                target_height=short_side if short_side > 0 else None,
                target_fps=fps_int or 30,
                specific_stream_url=play_url,
                probed_source_url=url,
            )
        )

    if not options:
        best_url = build_douyin_play_url(meta.video_uri, "1080p")
        short_s = min(meta.width, meta.height) if (meta.width and meta.height) else 1080
        res_part = f" · {meta.width}×{meta.height}" if (meta.width and meta.height) else ""
        options.append(
            VideoQualityOption(
                label=f"{short_s}P 无水印原画  (30帧{res_part})",
                target_height=short_s,
                target_fps=30,
                specific_stream_url=best_url,
                probed_source_url=url,
            )
        )

    return meta, options


def download_douyin_stream(
    url: str,
    dest_dir: str,
    quality: VideoQualityOption,
    cancel_token: CancelToken,
    stage_cb: Optional[StageCallback] = None,
    progress_cb: Optional[DownloadProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
) -> Tuple[str, str, Optional[float]]:
    """Resolve & download watermark-free Douyin video stream into dest_dir.

    Returns (downloaded_raw_filepath, clean_title, duration_seconds).
    """
    meta = resolve_douyin_video(url, cancel_token=cancel_token)
    if stage_cb:
        stage_cb(TaskStage.DOWNLOADING, meta.title)

    if (
        quality.specific_stream_url
        and quality.probed_source_url
        and quality.probed_source_url == url
    ):
        candidates = [quality.specific_stream_url]
    elif meta.video_uri:
        th = quality.target_height
        if th is not None and th < 650:
            ratios = ["540p", "720p", "1080p"]
        elif th is not None and th < 950:
            ratios = ["720p", "1080p", "540p"]
        else:
            ratios = ["1080p", "720p", "540p"]
        candidates = [build_douyin_play_url(meta.video_uri, r) for r in ratios]
    else:
        candidates = []

    for fb in meta.fallback_urls:
        if fb not in candidates:
            candidates.append(fb)

    if log_cb:
        author_tag = f" (@{meta.author})" if meta.author else ""
        log_cb(f"[抖音引擎] 已解析无水印视频《{meta.title}》{author_tag}")

    last_err: Optional[Exception] = None
    for stream_url in candidates:
        cancel_token.raise_if_cancelled()
        try:
            raw_path = download_direct_stream(
                url=stream_url,
                dest_dir=dest_dir,
                referer=meta.share_referer,
                cancel_token=cancel_token,
                progress_cb=progress_cb,
                log_cb=log_cb,
            )
            return raw_path, meta.title, meta.duration_seconds
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(f"抖音无水印视频流下载失败: {last_err}")
