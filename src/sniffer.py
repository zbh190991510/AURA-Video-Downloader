"""Webpage video crawler, stream sniffer (.m3u8 / direct video), and segment downloader."""

from __future__ import annotations

import base64
import html
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from Cryptodome.Cipher import AES

from .models import (
    CancelToken,
    DownloadCancelledError,
    DownloadProgress,
    QualityChoice,
    VideoQualityOption,
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DIRECT_VIDEO_EXTENSIONS = (
    ".mp4", ".flv", ".webm", ".mkv", ".mov", ".m4v", ".avi", ".ts", ".mpg", ".mpeg"
)

STATIC_NON_VIDEO_EXTENSIONS = (
    ".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".jfif", ".gif", ".svg",
    ".webp", ".avif", ".bmp", ".ico", ".woff", ".woff2", ".ttf", ".eot",
    ".vtt", ".srt", ".ass", ".map"
)

_JS_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_JS_HEX_ESCAPE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")
_UNSAFE_URL_DELIMS = {'"', "'", "`", "<", ">", "\\", " "}


def _unescape_js_and_html(text: str) -> str:
    """Decode JS string escapes (\\/ \\u0026 \\x26 etc.) and HTML entities without breaking quotes."""
    if not text:
        return ""
    s = text.replace(r"\/", "/")

    def _replace_code(match: re.Match) -> str:
        code = int(match.group(1), 16)
        if 0x21 <= code <= 0x7E:
            ch = chr(code)
            if ch not in _UNSAFE_URL_DELIMS:
                return ch
        return match.group(0)

    s = _JS_UNICODE_ESCAPE_RE.sub(_replace_code, s)
    s = _JS_HEX_ESCAPE_RE.sub(_replace_code, s)
    return html.unescape(s)

ProgressCallback = Callable[[DownloadProgress], None]
LogCallback = Callable[[str], None]


@dataclass
class SniffResult:
    title: str
    media_url: str
    media_kind: str  # "m3u8" or "direct"
    referer: str
    candidates: List[str] = field(default_factory=list)


@dataclass
class _HlsSegment:
    index: int
    url: str
    duration: float
    key_url: Optional[str] = None
    iv: Optional[bytes] = None
    sequence_number: int = 0
    byte_range: Optional[Tuple[int, int]] = None  # (start, end_inclusive)


def _build_headers(referer: Optional[str] = None) -> Dict[str, str]:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def _origin_referer(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/"
    return url


def _url_path_lower(url: str) -> str:
    return urlparse(url).path.lower()


def _looks_like_m3u8_url(url: str) -> bool:
    path = _url_path_lower(url)
    query = urlparse(url).query.lower()
    return path.endswith(".m3u8") or ".m3u8" in path or "m3u8" in query


def _looks_like_direct_video_url(url: str) -> bool:
    path = _url_path_lower(url)
    return any(path.endswith(ext) for ext in DIRECT_VIDEO_EXTENSIONS)


def _guess_title_from_url(url: str) -> str:
    path = unquote(urlparse(url).path or "")
    basename = os.path.basename(path.rstrip("/"))
    if basename:
        stem, _ = os.path.splitext(basename)
        if stem and stem.lower() not in ("index", "playlist", "master", "video", "play"):
            return stem
    host = urlparse(url).netloc or "video"
    return f"{host}_{int(time.time())}"


def _decode_response_text(resp: requests.Response, raw_bytes: bytes) -> str:
    encodings = []
    if resp.encoding and resp.encoding.lower() != "iso-8859-1":
        encodings.append(resp.encoding)
    head_ascii = raw_bytes[:4096].decode("ascii", errors="ignore")
    m = re.search(r'charset=["\']?\s*([A-Za-z0-9_-]+)', head_ascii, re.IGNORECASE)
    if m:
        encodings.append(m.group(1))
    encodings.extend(["utf-8", "gb18030", "gbk"])
    for enc in encodings:
        try:
            return raw_bytes.decode(enc)
        except Exception:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _extract_title_from_soup(soup: BeautifulSoup, fallback_url: str) -> str:
    for prop in ("og:title", "twitter:title"):
        meta = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if meta and meta.get("content"):
            val = meta["content"].strip()
            if val:
                return val
    if soup.title and soup.title.string:
        val = soup.title.string.strip()
        if val:
            return re.split(r"\s*[-_|–—]\s*", val)[0].strip() or val
    h1 = soup.find("h1")
    if h1:
        val = h1.get_text(" ", strip=True)
        if val:
            return val
    return _guess_title_from_url(fallback_url)


def _try_decode_obfuscated_url(raw_val: str, base_url: str) -> Optional[str]:
    val = (raw_val or "").strip().strip("\"'")
    if not val:
        return None
    val = _unescape_js_and_html(val)

    # 1. URL-encoded http/https
    if "%3A%2F%2F" in val or "%3a%2f%2f" in val or "%2F" in val:
        unquoted = unquote(val)
        if unquoted.startswith(("http://", "https://", "/")):
            val = unquoted

    # 2. Base64-encoded http/https (aHR0c...)
    if not val.startswith(("http://", "https://", "//", "/")) and re.fullmatch(
        r"[A-Za-z0-9+/=%_-]{16,}", val
    ):
        try:
            b64_input = unquote(val)
            pad = (-len(b64_input)) % 4
            decoded = base64.b64decode(b64_input + ("=" * pad)).decode("utf-8", errors="ignore")
            decoded = unquote(decoded).strip()
            if decoded.startswith(("http://", "https://", "//", "/")):
                val = decoded
        except Exception:
            pass

    if val.startswith("//"):
        scheme = urlparse(base_url).scheme or "https"
        return f"{scheme}:{val}"
    if val.startswith(("http://", "https://")):
        return val
    if val.startswith("/") and (_looks_like_m3u8_url(val) or _looks_like_direct_video_url(val)):
        return urljoin(base_url, val)
    return None


def _extract_media_candidates_from_html(
    html_text: str, page_url: str
) -> Tuple[str, List[str], List[str]]:
    """Return (page_title, ordered_media_urls, iframe_urls)."""
    soup = BeautifulSoup(html_text, "html.parser")
    title = _extract_title_from_soup(soup, page_url)

    candidates: List[str] = []
    seen = set()

    def add_candidate(raw: Optional[str]) -> None:
        if not raw:
            return
        resolved = _try_decode_obfuscated_url(raw, page_url)
        if not resolved:
            if raw.startswith(("http://", "https://", "//", "/")):
                resolved = urljoin(page_url, raw)
            else:
                return
        lower = resolved.lower()
        path_lower = _url_path_lower(resolved)
        if any(path_lower.endswith(ext) for ext in STATIC_NON_VIDEO_EXTENSIONS):
            return
        # Avoid mistaking TypeScript .ts files in scripts unless clearly a stream
        if path_lower.endswith(".ts") and "m3u8" not in lower and "seg" not in lower and "hls" not in lower:
            return
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(resolved)

    # 1. <video> and <source> tags
    for tag in soup.find_all(["video", "source", "embed"]):
        for attr in ("src", "data-src", "data-url", "data-video"):
            val = tag.get(attr)
            if val and not val.startswith("blob:"):
                add_candidate(val)

    # 2. OpenGraph & Twitter video meta tags
    for prop in (
        "og:video:secure_url",
        "og:video:url",
        "og:video",
        "twitter:player:stream",
    ):
        for meta in soup.find_all("meta", attrs={"property": prop}) + soup.find_all(
            "meta", attrs={"name": prop}
        ):
            content = meta.get("content", "")
            if _looks_like_m3u8_url(content) or _looks_like_direct_video_url(content):
                add_candidate(content)

    # 3. JSON-LD VideoObject contentUrl
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        text = script.string or script.get_text() or ""
        for m in re.finditer(r'"contentUrl"\s*:\s*"([^"]+)"', text):
            add_candidate(m.group(1))

    # 4. Common CMS & JS player configs (player_aaaa / player_data / hlsUrl / videoUrl / playUrl)
    unescaped = _unescape_js_and_html(html_text)

    for m in re.finditer(
        r"player_(?:aaaa|data)\s*=\s*(\{.*?\})\s*[;<]", unescaped, flags=re.DOTALL
    ):
        blob = m.group(1)
        try:
            obj = json.loads(blob)
            if isinstance(obj, dict):
                for key in ("url", "url_next", "play_url"):
                    raw_u = obj.get(key)
                    if isinstance(raw_u, str):
                        decoded = _try_decode_obfuscated_url(raw_u, page_url)
                        if decoded and (_looks_like_m3u8_url(decoded) or _looks_like_direct_video_url(decoded)):
                            add_candidate(decoded)
        except Exception:
            for um in re.finditer(r'"url"\s*:\s*"([^"]+)"', blob):
                decoded = _try_decode_obfuscated_url(um.group(1), page_url)
                if decoded and (_looks_like_m3u8_url(decoded) or _looks_like_direct_video_url(decoded)):
                    add_candidate(decoded)

    for vm in re.finditer(
        r"""(?:hlsUrl|m3u8Url|m3u8_url|videoUrl|video_url|playUrl|play_url|streamUrl)\s*[:=]\s*["']([^"']+)["']""",
        unescaped,
        flags=re.IGNORECASE,
    ):
        decoded = _try_decode_obfuscated_url(vm.group(1), page_url)
        if decoded and (_looks_like_m3u8_url(decoded) or _looks_like_direct_video_url(decoded)):
            add_candidate(decoded)

    # 5. Regex scan for explicit .m3u8 and direct video URLs in scripts/HTML
    abs_pattern = re.compile(
        r"""https?://[^\s"'<>\\`]+?\.(?:m3u8|mp4|flv|webm|mkv|mov|m4v)(?:\?[^\s"'<>\\`;)\]}]*)?""",
        re.IGNORECASE,
    )
    for m in abs_pattern.finditer(unescaped):
        add_candidate(m.group(0))

    rel_pattern = re.compile(
        r"""["'](/[^"'<>\\\s]+?\.(?:m3u8|mp4|flv|webm|mkv|mov|m4v)(?:\?[^"'<>\\\s;)\]}]*)?)["']""",
        re.IGNORECASE,
    )
    for m in rel_pattern.finditer(unescaped):
        add_candidate(m.group(1))

    # Rank candidates: prefer .m3u8 and .mp4 over preview/ads
    def rank_key(u: str) -> Tuple[int, int]:
        lu = u.lower()
        is_ad = 1 if any(k in lu for k in ("ad_", "/ads/", "preview", "trailer_tiny")) else 0
        if _looks_like_m3u8_url(lu):
            priority = 0
        elif ".mp4" in lu:
            priority = 1
        else:
            priority = 2
        return (is_ad, priority)

    ranked = sorted(candidates, key=rank_key)

    iframes: List[str] = []
    for iframe in soup.find_all("iframe"):
        src = (iframe.get("src") or iframe.get("data-src") or "").strip()
        if src and not src.startswith(("javascript:", "about:")):
            iframes.append(urljoin(page_url, src))

    return title, ranked, iframes


def sniff_video_source(
    url: str,
    cancel_token: CancelToken,
    log_cb: Optional[LogCallback] = None,
    timeout: int = 20,
) -> SniffResult:
    """Inspect a URL (either a direct stream or an HTML webpage) and locate downloadable video."""
    cancel_token.raise_if_cancelled()
    session = requests.Session()

    if log_cb:
        log_cb(f"[爬虫嗅探] 正在请求并分析地址: {url}")

    resp = session.get(
        url,
        headers=_build_headers(_origin_referer(url)),
        stream=True,
        timeout=timeout,
        allow_redirects=True,
    )
    resp.raise_for_status()
    final_url = resp.url
    content_type = (resp.headers.get("Content-Type") or "").lower()

    # Peek at first 4 KB to check for #EXTM3U or HTML without downloading huge binaries
    iterator = resp.iter_content(chunk_size=4096)
    first_chunk = next(iterator, b"")

    # Case 1: Direct M3U8 playlist
    if (
        first_chunk.lstrip().startswith(b"#EXTM3U")
        or "mpegurl" in content_type
        or (_looks_like_m3u8_url(final_url) and "text/html" not in content_type)
    ):
        resp.close()
        title = _guess_title_from_url(final_url)
        if log_cb:
            log_cb(f"[爬虫嗅探] 识别为 HLS (m3u8) 视频流: {final_url}")
        return SniffResult(
            title=title,
            media_url=final_url,
            media_kind="m3u8",
            referer=_origin_referer(final_url),
            candidates=[final_url],
        )

    # Case 2: Direct binary video stream
    if (
        content_type.startswith("video/")
        or (
            "text/html" not in content_type
            and "application/json" not in content_type
            and _looks_like_direct_video_url(final_url)
        )
    ):
        resp.close()
        title = _guess_title_from_url(final_url)
        if log_cb:
            log_cb(f"[爬虫嗅探] 识别为直链视频流 ({content_type or 'video'}): {final_url}")
        return SniffResult(
            title=title,
            media_url=final_url,
            media_kind="direct",
            referer=_origin_referer(final_url),
            candidates=[final_url],
        )

    # Case 3: HTML Webpage — read up to 4 MB of HTML and sniff video streams
    chunks = [first_chunk]
    total_read = len(first_chunk)
    max_html_bytes = 4 * 1024 * 1024
    for chunk in iterator:
        cancel_token.raise_if_cancelled()
        chunks.append(chunk)
        total_read += len(chunk)
        if total_read >= max_html_bytes:
            break
    resp.close()

    html_text = _decode_response_text(resp, b"".join(chunks))
    title, candidates, iframes = _extract_media_candidates_from_html(html_text, final_url)

    # Follow single-hop player iframes if outer page had no direct media URL
    if not candidates and iframes:
        for iframe_url in iframes[:3]:
            cancel_token.raise_if_cancelled()
            if log_cb:
                log_cb(f"[爬虫嗅探] 正在深入解析内嵌播放器 iframe: {iframe_url}")
            try:
                sub_resp = session.get(
                    iframe_url,
                    headers=_build_headers(final_url),
                    timeout=timeout,
                )
                sub_resp.raise_for_status()
                sub_ct = (sub_resp.headers.get("Content-Type") or "").lower()
                if sub_resp.content.lstrip().startswith(b"#EXTM3U") or "mpegurl" in sub_ct:
                    candidates.append(sub_resp.url)
                    break
                if sub_ct.startswith("video/"):
                    candidates.append(sub_resp.url)
                    break
                sub_html = _decode_response_text(sub_resp, sub_resp.content)
                _, sub_candidates, _ = _extract_media_candidates_from_html(sub_html, sub_resp.url)
                if sub_candidates:
                    candidates.extend(sub_candidates)
                    break
            except Exception as exc:
                if log_cb:
                    log_cb(f"[爬虫嗅探] iframe 解析跳过: {exc}")

    if not candidates:
        raise RuntimeError(
            "未能在该网页中嗅探到可下载的视频直链或 m3u8 流（可能受登录权限或动态加密保护）"
        )

    chosen = candidates[0]
    kind = "m3u8" if _looks_like_m3u8_url(chosen) else "direct"

    # Quick header check if extension is ambiguous
    if kind == "direct" and not _looks_like_direct_video_url(chosen):
        try:
            probe = session.get(
                chosen, headers=_build_headers(final_url), stream=True, timeout=10
            )
            head_bytes = next(probe.iter_content(chunk_size=256), b"")
            probe_ct = (probe.headers.get("Content-Type") or "").lower()
            probe.close()
            if head_bytes.lstrip().startswith(b"#EXTM3U") or "mpegurl" in probe_ct:
                kind = "m3u8"
        except Exception:
            pass

    if log_cb:
        log_cb(
            f"[爬虫嗅探] 成功提取视频《{title}》，共发现 {len(candidates)} 个候选源，选用 ({kind}): {chosen}"
        )
    return SniffResult(
        title=title,
        media_url=chosen,
        media_kind=kind,
        referer=final_url,
        candidates=candidates,
    )


def download_direct_stream(
    url: str,
    dest_dir: str,
    referer: str,
    cancel_token: CancelToken,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    timeout: int = 25,
) -> str:
    """Download a direct HTTP video file with resume retries and real-time progress."""
    os.makedirs(dest_dir, exist_ok=True)
    path_ext = os.path.splitext(_url_path_lower(url))[1]
    if path_ext not in DIRECT_VIDEO_EXTENSIONS:
        path_ext = ".mp4"
    out_path = os.path.join(dest_dir, f"raw_direct{path_ext}")

    downloaded = 0
    total_bytes: Optional[int] = None
    start_ts = time.monotonic()
    last_emit = 0.0

    max_retries = 3
    attempt = 0
    while attempt <= max_retries:
        cancel_token.raise_if_cancelled()
        headers = _build_headers(referer)
        if downloaded > 0:
            headers["Range"] = f"bytes={downloaded}-"

        try:
            with requests.get(
                url, headers=headers, stream=True, timeout=timeout
            ) as resp:
                if downloaded > 0 and resp.status_code == 200:
                    # Server ignored Range header; restart from 0
                    downloaded = 0
                resp.raise_for_status()

                if total_bytes is None:
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit():
                        total_bytes = int(cl) + downloaded

                mode = "ab" if downloaded > 0 else "wb"
                with open(out_path, mode) as fp:
                    for chunk in resp.iter_content(chunk_size=65536):
                        cancel_token.raise_if_cancelled()
                        if not chunk:
                            continue
                        fp.write(chunk)
                        downloaded += len(chunk)

                        now = time.monotonic()
                        if progress_cb and (now - last_emit >= 0.08):
                            elapsed = max(now - start_ts, 0.001)
                            speed = downloaded / elapsed
                            if total_bytes and total_bytes > 0:
                                pct = min(99.9, (downloaded / total_bytes) * 100.0)
                                rem = max(0, total_bytes - downloaded)
                                eta = int(rem / speed) if speed > 0 else None
                            else:
                                pct = 0.0
                                eta = None
                            progress_cb(
                                DownloadProgress(
                                    percent=pct,
                                    downloaded_bytes=downloaded,
                                    total_bytes=total_bytes,
                                    speed_bps=speed,
                                    eta_seconds=eta,
                                    detail="直链视频流",
                                )
                            )
                            last_emit = now
            break
        except DownloadCancelledError:
            raise
        except Exception as exc:
            attempt += 1
            if attempt > max_retries:
                raise RuntimeError(f"直链视频下载失败: {exc}") from exc
            if log_cb:
                log_cb(f"[下载重试] 网络波动，正在第 {attempt}/{max_retries} 次续传重试: {exc}")
            time.sleep(1.2 * attempt)

    if progress_cb:
        elapsed = max(time.monotonic() - start_ts, 0.001)
        progress_cb(
            DownloadProgress(
                percent=100.0,
                downloaded_bytes=downloaded,
                total_bytes=total_bytes or downloaded,
                speed_bps=downloaded / elapsed,
                eta_seconds=0,
                detail="直链下载完成",
            )
        )
    return out_path


def _parse_m3u8_attributes(attr_line: str) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    for match in re.finditer(r'([A-Z0-9-]+)=(?:"([^"]*)"|([^,]*))', attr_line):
        key = match.group(1)
        val = match.group(2) if match.group(2) is not None else match.group(3)
        attrs[key] = val.strip()
    return attrs


def _probe_stream_sample_fps_and_res(
    sample_data: bytes, suffix: str = ".ts"
) -> Tuple[Optional[int], Optional[int], Optional[float]]:
    """Probe width, height, and fps from a small in-memory media header/segment sample via FFmpeg."""
    if not sample_data or len(sample_data) < 1024:
        return None, None, None
    import tempfile
    from .ffmpeg_utils import probe_media_info

    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="vdl_probe_", suffix=suffix)
        with os.fdopen(fd, "wb") as fp:
            fp.write(sample_data)
        info = probe_media_info(tmp_path)
        return info.width, info.height, info.fps
    except Exception:
        return None, None, None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _format_fps_tag(fps: Optional[float]) -> str:
    if not fps or fps <= 0:
        return "帧率未知"
    rounded = int(round(fps))
    return f"{rounded}帧"


def probe_direct_stream_quality(
    stream_url: str,
    referer: str,
    source_page_url: str,
    timeout: int = 10,
) -> VideoQualityOption:
    """Probe resolution & frame rate of a direct video URL by fetching its first 512 KB."""
    ext_tag = os.path.splitext(urlparse(stream_url).path)[1].upper().lstrip(".") or "MP4"
    width, height, fps = None, None, None
    try:
        headers = _build_headers(referer)
        headers["Range"] = "bytes=0-524287"
        with requests.get(stream_url, headers=headers, stream=True, timeout=timeout) as r:
            r.raise_for_status()
            buf = bytearray()
            for chunk in r.iter_content(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) >= 524288:
                    break
        suffix = f".{ext_tag.lower()}" if ext_tag.isalnum() else ".mp4"
        width, height, fps = _probe_stream_sample_fps_and_res(bytes(buf), suffix=suffix)
    except Exception:
        pass

    fps_str = _format_fps_tag(fps)
    if height:
        res_part = f"{width}×{height} · " if width else ""
        lbl = f"{height}P 原画  ({res_part}{fps_str} · {ext_tag})"
    else:
        lbl = f"源站原画直出  ({fps_str} · {ext_tag})"

    return VideoQualityOption(
        label=lbl,
        target_height=height,
        target_fps=int(round(fps)) if fps else None,
        specific_stream_url=stream_url,
        probed_source_url=source_page_url,
    )


def _probe_single_m3u8_media_fps_res(
    playlist_text: str, base_url: str, referer: str, timeout: int = 10
) -> Tuple[Optional[int], Optional[int], Optional[float]]:
    """Fetch first 256 KB of segment #0 (decrypting AES-128 if needed) to detect exact resolution & fps."""
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    key_url: Optional[str] = None
    iv_bytes: Optional[bytes] = None
    media_seq = 0
    seg0_url: Optional[str] = None

    for ln in lines:
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_seq = int(ln.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif ln.startswith("#EXT-X-KEY:"):
            attrs = _parse_m3u8_attributes(ln.split(":", 1)[1])
            if attrs.get("METHOD", "").upper() == "AES-128" and attrs.get("URI"):
                key_url = urljoin(base_url, attrs["URI"])
                iv_hex = attrs.get("IV", "")
                if iv_hex.lower().startswith("0x"):
                    iv_hex = iv_hex[2:]
                if iv_hex:
                    iv_bytes = bytes.fromhex(iv_hex.zfill(32)[-32:])
        elif not ln.startswith("#"):
            seg0_url = urljoin(base_url, ln)
            break

    if not seg0_url:
        return None, None, None

    headers = _build_headers(referer)
    try:
        key_data = b""
        if key_url:
            kr = requests.get(key_url, headers=headers, timeout=timeout)
            kr.raise_for_status()
            key_data = kr.content

        seg_headers = dict(headers)
        seg_headers["Range"] = "bytes=0-327679"  # First 320 KB (divisible by 16 for AES-128 CBC!)
        with requests.get(seg0_url, headers=seg_headers, stream=True, timeout=timeout) as sr:
            sr.raise_for_status()
            buf = bytearray()
            for chunk in sr.iter_content(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) >= 327680:
                    break
        raw = bytes(buf)
        if key_data and len(key_data) == 16:
            trim_len = (len(raw) // 16) * 16
            iv = iv_bytes if iv_bytes is not None else media_seq.to_bytes(16, "big")
            cipher = AES.new(key_data, AES.MODE_CBC, iv=iv)
            raw = cipher.decrypt(raw[:trim_len])
        raw = _strip_disguised_ts_header(raw)
        return _probe_stream_sample_fps_and_res(raw, suffix=".ts")
    except Exception:
        return None, None, None


def probe_m3u8_variants(
    m3u8_url: str,
    referer: str,
    source_page_url: str,
    timeout: int = 15,
) -> List[VideoQualityOption]:
    """Inspect an m3u8 playlist and return actual resolution/bitrate/fps variants offered by the site."""
    resp = requests.get(m3u8_url, headers=_build_headers(referer), timeout=timeout)
    resp.raise_for_status()
    base_url = resp.url
    playlist_text = resp.text
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]

    variants: List[Tuple[int, int, Optional[float], str, str]] = []  # (height, bw, fps, res_str, url)
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = _parse_m3u8_attributes(line.split(":", 1)[1])
            bw = int(attrs.get("BANDWIDTH", "0") or 0)
            res = attrs.get("RESOLUTION", "")
            name_attr = attrs.get("NAME", "")
            fr_str = attrs.get("FRAME-RATE", "")
            fps_val: Optional[float] = None
            if fr_str:
                try:
                    fps_val = float(fr_str)
                except ValueError:
                    fps_val = None
            height = 0
            if "x" in res.lower():
                try:
                    height = int(res.lower().split("x")[1])
                except ValueError:
                    height = 0
            j = i + 1
            while j < len(lines) and lines[j].startswith("#"):
                j += 1
            if j < len(lines):
                v_url = urljoin(base_url, lines[j])
                variants.append((height, bw, fps_val, res or name_attr, v_url))
            i = j + 1
        else:
            i += 1

    if not variants:
        w, h, fps = _probe_single_m3u8_media_fps_res(playlist_text, base_url, referer)
        fps_tag = _format_fps_tag(fps)
        if h:
            res_s = f"{w}×{h} · " if w else ""
            lbl = f"{h}P 原画  ({res_s}{fps_tag} · HLS)"
        else:
            lbl = f"源站原画直出  ({fps_tag} · HLS)"
        return [
            VideoQualityOption(
                label=lbl,
                target_height=h,
                target_fps=int(round(fps)) if fps else None,
                specific_stream_url=base_url,
                probed_source_url=source_page_url,
            )
        ]

    # If master playlist omitted FRAME-RATE attribute, probe top variant's first segment once for fps
    fallback_fps: Optional[float] = None
    if all(v[2] is None for v in variants):
        try:
            top_v_url = max(variants, key=lambda v: (v[0], v[1]))[4]
            sub_r = requests.get(top_v_url, headers=_build_headers(referer), timeout=10)
            if sub_r.ok:
                _, _, fallback_fps = _probe_single_m3u8_media_fps_res(sub_r.text, sub_r.url, referer)
        except Exception:
            pass

    variants.sort(key=lambda v: (v[0], v[2] or 0.0, v[1]), reverse=True)
    options: List[VideoQualityOption] = []
    seen_labels = set()
    for height, bw, fps_val, res_text, v_url in variants:
        eff_fps = fps_val or fallback_fps
        fps_tag = _format_fps_tag(eff_fps)
        mbps = f"{bw / 1_000_000:.1f} Mbps" if bw >= 1_000_000 else (f"{bw // 1000} Kbps" if bw > 0 else "")
        if height > 0:
            tier = "4K 超清" if height >= 2160 else (f"{height}P 60帧" if (eff_fps and eff_fps >= 50 and height == 1080) else f"{height}P")
            parts = []
            if res_text and "x" in res_text.lower():
                parts.append(res_text.lower().replace("x", "×"))
            parts.append(fps_tag)
            if mbps:
                parts.append(mbps)
            lbl = f"{tier}  ({' · '.join(parts)})"
        else:
            meta = " · ".join(p for p in (fps_tag, mbps or res_text or "HLS") if p)
            lbl = f"自适应流  ({meta})"

        if lbl in seen_labels:
            continue
        seen_labels.add(lbl)
        options.append(
            VideoQualityOption(
                label=lbl,
                target_height=height if height > 0 else None,
                target_fps=int(round(eff_fps)) if eff_fps else None,
                specific_stream_url=v_url,
                probed_source_url=source_page_url,
            )
        )
    return options


def _select_master_variant(
    playlist_text: str,
    base_url: str,
    max_height: Optional[int],
    log_cb: Optional[LogCallback] = None,
) -> Optional[str]:
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    variants: List[Tuple[int, int, str]] = []  # (height, bandwidth, resolved_url)

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = _parse_m3u8_attributes(line.split(":", 1)[1])
            bw = int(attrs.get("BANDWIDTH", "0") or 0)
            res = attrs.get("RESOLUTION", "")
            height = 0
            if "x" in res.lower():
                try:
                    height = int(res.lower().split("x")[1])
                except ValueError:
                    height = 0
            j = i + 1
            while j < len(lines) and lines[j].startswith("#"):
                j += 1
            if j < len(lines):
                variants.append((height, bw, urljoin(base_url, lines[j])))
            i = j + 1
        else:
            i += 1

    if not variants:
        return None

    if max_height is not None:
        fitting = [v for v in variants if v[0] == 0 or v[0] <= max_height]
        if fitting:
            chosen = max(fitting, key=lambda v: (v[0], v[1]))
        else:
            chosen = min(variants, key=lambda v: (v[0] if v[0] > 0 else 99999, v[1]))
    else:
        chosen = max(variants, key=lambda v: (v[0], v[1]))

    if log_cb:
        res_str = f"{chosen[0]}P" if chosen[0] else "自适应"
        log_cb(f"[HLS 解析] 检测到多码率主列表，已选择 {res_str} 子流 (带宽 {chosen[1]} bps)")
    return chosen[2]


def _strip_disguised_ts_header(data: bytes) -> bytes:
    """Strip fake PNG/JPEG/BMP header bytes prepended before MPEG-TS 0x47 sync packets."""
    if not data or data[0] == 0x47 or len(data) < 564:
        return data
    scan_limit = min(len(data) - 376, 4096)
    for offset in range(1, scan_limit):
        if (
            data[offset] == 0x47
            and data[offset + 188] == 0x47
            and data[offset + 376] == 0x47
        ):
            return data[offset:]
    return data


def _decrypt_aes128(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(data) == 0 or len(data) % 16 != 0:
        return data
    cipher = AES.new(key, AES.MODE_CBC, iv=iv)
    decrypted = cipher.decrypt(data)
    pad_len = decrypted[-1]
    if 1 <= pad_len <= 16 and decrypted.endswith(bytes([pad_len]) * pad_len):
        return decrypted[:-pad_len]
    return decrypted


def download_m3u8_stream(
    m3u8_url: str,
    dest_dir: str,
    referer: str,
    quality: QualityChoice | VideoQualityOption,
    cancel_token: CancelToken,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    max_workers: int = 8,
    timeout: int = 20,
) -> Tuple[str, Optional[float]]:
    """Download an HLS (.m3u8) stream (supporting master playlists & AES-128) into a merged file.

    Returns (merged_raw_filepath, total_duration_seconds).
    """
    os.makedirs(dest_dir, exist_ok=True)
    session = requests.Session()
    headers = _build_headers(referer)

    max_h = (
        quality.target_height
        if isinstance(quality, VideoQualityOption)
        else quality.max_height
    )
    current_url = m3u8_url
    if (
        isinstance(quality, VideoQualityOption)
        and quality.specific_stream_url
        and quality.probed_source_url
        and (quality.probed_source_url in (referer, m3u8_url))
    ):
        current_url = quality.specific_stream_url

    playlist_text = ""
    for _ in range(4):
        cancel_token.raise_if_cancelled()
        resp = session.get(current_url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        current_url = resp.url
        playlist_text = resp.text
        variant_url = _select_master_variant(playlist_text, current_url, max_h, log_cb)
        if variant_url and variant_url != current_url:
            current_url = variant_url
            continue
        break

    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    if not any(ln.startswith("#EXTM3U") for ln in lines[:3]):
        raise RuntimeError("无效的 m3u8 播放列表内容")

    media_sequence = 0
    current_key_url: Optional[str] = None
    current_iv: Optional[bytes] = None
    init_map_url: Optional[str] = None
    pending_duration = 0.0
    pending_byterange: Optional[Tuple[int, int]] = None
    next_byterange_offset = 0

    segments: List[_HlsSegment] = []
    for line in lines:
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_sequence = int(line.split(":", 1)[1].strip())
            except ValueError:
                media_sequence = 0
        elif line.startswith("#EXT-X-MAP:"):
            attrs = _parse_m3u8_attributes(line.split(":", 1)[1])
            if attrs.get("URI"):
                init_map_url = urljoin(current_url, attrs["URI"])
        elif line.startswith("#EXT-X-KEY:"):
            attrs = _parse_m3u8_attributes(line.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE").upper()
            if method == "NONE":
                current_key_url = None
                current_iv = None
            elif method == "AES-128":
                uri = attrs.get("URI")
                if not uri:
                    raise RuntimeError("m3u8 AES-128 加密缺少密钥 URI")
                current_key_url = urljoin(current_url, uri)
                iv_hex = attrs.get("IV", "")
                if iv_hex.lower().startswith("0x"):
                    iv_hex = iv_hex[2:]
                if iv_hex:
                    current_iv = bytes.fromhex(iv_hex.zfill(32)[:32])
                else:
                    current_iv = None
            else:
                raise RuntimeError(f"暂不支持该 m3u8 DRM 加密方式: {method}")
        elif line.startswith("#EXTINF:"):
            dur_part = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                pending_duration = float(dur_part)
            except ValueError:
                pending_duration = 0.0
        elif line.startswith("#EXT-X-BYTERANGE:"):
            spec = line.split(":", 1)[1].strip()
            if "@" in spec:
                length_s, offset_s = spec.split("@", 1)
                length, offset = int(length_s), int(offset_s)
            else:
                length, offset = int(spec), next_byterange_offset
            pending_byterange = (offset, offset + length - 1)
            next_byterange_offset = offset + length
        elif not line.startswith("#"):
            idx = len(segments)
            segments.append(
                _HlsSegment(
                    index=idx,
                    url=urljoin(current_url, line),
                    duration=pending_duration,
                    key_url=current_key_url,
                    iv=current_iv,
                    sequence_number=media_sequence + idx,
                    byte_range=pending_byterange,
                )
            )
            pending_duration = 0.0
            pending_byterange = None

    if not segments:
        raise RuntimeError("m3u8 列表中未找到任何可下载的视频分片")

    total_segments = len(segments)
    total_duration = sum(seg.duration for seg in segments) or None
    if log_cb:
        log_cb(
            f"[HLS 下载] 共解析到 {total_segments} 个视频分片"
            + (f"，总时长约 {total_duration:.1f} 秒" if total_duration else "")
        )

    # Pre-fetch encryption keys
    key_cache: Dict[str, bytes] = {}
    unique_keys = {seg.key_url for seg in segments if seg.key_url}
    for k_url in unique_keys:
        cancel_token.raise_if_cancelled()
        k_resp = session.get(k_url, headers=headers, timeout=timeout)
        k_resp.raise_for_status()
        key_bytes = k_resp.content
        if len(key_bytes) != 16:
            raise RuntimeError(f"m3u8 AES-128 密钥长度异常 ({len(key_bytes)} 字节)")
        key_cache[k_url] = key_bytes

    # Optional fMP4 initialization map
    init_bytes = b""
    if init_map_url:
        cancel_token.raise_if_cancelled()
        init_resp = session.get(init_map_url, headers=headers, timeout=timeout)
        init_resp.raise_for_status()
        init_bytes = init_resp.content

    seg_dir = os.path.join(dest_dir, "hls_parts")
    os.makedirs(seg_dir, exist_ok=True)

    lock = threading.Lock()
    thread_local = threading.local()
    completed_count = 0
    downloaded_bytes = len(init_bytes)
    start_ts = time.monotonic()
    last_emit = 0.0

    def _get_worker_session() -> requests.Session:
        sess = getattr(thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            thread_local.session = sess
        return sess

    def fetch_one(seg: _HlsSegment) -> str:
        nonlocal completed_count, downloaded_bytes, last_emit
        cancel_token.raise_if_cancelled()
        part_path = os.path.join(seg_dir, f"seg_{seg.index:06d}.part")
        req_headers = dict(headers)
        if seg.byte_range is not None:
            req_headers["Range"] = f"bytes={seg.byte_range[0]}-{seg.byte_range[1]}"

        sess = _get_worker_session()
        last_err: Optional[Exception] = None
        data = b""
        for attempt in range(5):
            cancel_token.raise_if_cancelled()
            try:
                r = sess.get(seg.url, headers=req_headers, timeout=(10, timeout))
                r.raise_for_status()
                data = r.content
                break
            except Exception as exc:
                last_err = exc
                time.sleep(0.7 * (attempt + 1))
        else:
            raise RuntimeError(f"分片 #{seg.index} 下载失败: {last_err}")

        if seg.key_url:
            key = key_cache[seg.key_url]
            iv = seg.iv if seg.iv is not None else seg.sequence_number.to_bytes(16, "big")
            data = _decrypt_aes128(data, key, iv)

        if not init_bytes:
            data = _strip_disguised_ts_header(data)

        with open(part_path, "wb") as fp:
            fp.write(data)

        with lock:
            completed_count += 1
            downloaded_bytes += len(data)
            now = time.monotonic()
            should_emit = (completed_count == total_segments) or (now - last_emit >= 0.08)
            if should_emit:
                last_emit = now
                done_snap = completed_count
                bytes_snap = downloaded_bytes

        if should_emit and progress_cb:
            elapsed = max(time.monotonic() - start_ts, 0.001)
            speed = bytes_snap / elapsed
            pct = (done_snap / total_segments) * 100.0
            est_total = int(bytes_snap * (total_segments / max(done_snap, 1)))
            rem_bytes = max(0, est_total - bytes_snap)
            eta = int(rem_bytes / speed) if speed > 0 else None
            progress_cb(
                DownloadProgress(
                    percent=min(100.0, pct),
                    downloaded_bytes=bytes_snap,
                    total_bytes=est_total,
                    speed_bps=speed,
                    eta_seconds=eta,
                    detail=f"分片 {done_snap}/{total_segments}",
                )
            )
        return part_path

    workers = max(1, min(max_workers, total_segments))
    executor = ThreadPoolExecutor(max_workers=workers)
    futures = [executor.submit(fetch_one, seg) for seg in segments]
    try:
        for fut in as_completed(futures):
            cancel_token.raise_if_cancelled()
            fut.result()
    except Exception:
        for fut in futures:
            fut.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)

    # Concatenate ordered segments into one raw file ready for FFmpeg MP4 conversion
    merged_ext = ".m4s" if init_bytes else ".ts"
    merged_path = os.path.join(dest_dir, f"merged_hls{merged_ext}")
    with open(merged_path, "wb") as out_fp:
        if init_bytes:
            out_fp.write(init_bytes)
        for idx in range(total_segments):
            cancel_token.raise_if_cancelled()
            part_path = os.path.join(seg_dir, f"seg_{idx:06d}.part")
            with open(part_path, "rb") as in_fp:
                while True:
                    buf = in_fp.read(262144)
                    if not buf:
                        break
                    out_fp.write(buf)
            try:
                os.remove(part_path)
            except OSError:
                pass

    return merged_path, total_duration
