"""Intelligent whole-page video list crawler supporting multi-page HTML lists & platform playlists."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

import requests
import yt_dlp
from bs4 import BeautifulSoup, Tag

from .models import CancelToken, _repair_latin1_mojibake
from .sniffer import (
    DIRECT_VIDEO_EXTENSIONS,
    STATIC_NON_VIDEO_EXTENSIONS,
    _build_headers,
    _decode_response_text,
    _extract_media_candidates_from_html,
    _looks_like_direct_video_url,
    _looks_like_m3u8_url,
    _origin_referer,
)


@dataclass
class CrawledVideoEntry:
    url: str
    title: str
    duration: str = ""
    source_page: int = 1


CrawlProgressCallback = Callable[[str, int], None]

_DURATION_TEXT_RE = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}$")
_INLINE_DURATION_RE = re.compile(r"\b((?:\d{1,2}:)?\d{1,2}:\d{2})\b")
_PURE_METRIC_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?\s*[wWkKmM万千次播放浏览热度赞%]+|\d+|HD|4K|1080P|720P|VIP|NEW|HOT)$",
    re.IGNORECASE,
)

# Strong URL path indicators for video detail / playback pages across common video platforms & CMSes
_STRONG_VIDEO_PATH_RE = re.compile(
    r"(?:"
    r"/videos?/[^/?#]+|"
    r"/vod(?:play|detail)/[^/?#]+|"
    r"/play(?:er)?/[^/?#]+|"
    r"/watch(?:/[^/?#]+|$)|"
    r"/v/[^/?#]+|"
    r"/movies?/[^/?#]+|"
    r"/episodes?/[^/?#]+|"
    r"/dramas?/[^/?#]+/[^/?#]+|"
    r"/av/[^/?#]+|"
    r"/embed/[^/?#]+|"
    r"/archives/\d+|"
    r"/BV[0-9A-Za-z]{10}"
    r")",
    re.IGNORECASE,
)

# Non-video taxonomy, navigation, auth, and pagination URL path segments
_EXCLUDED_PATH_RE = re.compile(
    r"(?:"
    r"^/(?:login|signin|signup|register|logout|auth|account|user|users|profile|member|vip)(?:/|$)|"
    r"^/(?:about|contact|privacy|terms|dmca|faq|help|feedback|notice|app|download|ads?)(?:/|$)|"
    r"/(?:tags?|categor(?:y|ies)|themes?|types?|vodtype|vodshow|genres?|channels?)(?:/|$)|"
    r"/(?:actress(?:es)?|actors?|models?|stars?|pornstars?|authors?|creators?|uploaders?)(?:/|$)|"
    r"/(?:search|rss|feed|sitemap)(?:/|$)|"
    r"/page/\d+(?:/|$)"
    r")",
    re.IGNORECASE,
)

_GENERIC_ALT_WORDS = {
    "热门搜索", "封面", "缩略图", "图片", "视频", "播放", "cover", "thumbnail",
    "thumb", "poster", "image", "video", "logo", "icon", "banner", "avatar",
}

_NEXT_PAGE_LABELS = {
    "下一页", "下页", "下一页>", "下一页»", "下一页 ›", "next", "next page",
    "next >", "next ›", "next »", "›", "»", ">>",
}


def _canonicalize_url(raw_url: str, base_url: str) -> Optional[str]:
    if not raw_url:
        return None
    raw = raw_url.strip()
    if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "#", "data:", "blob:")):
        return None
    resolved = urljoin(base_url, raw)
    parsed = urlparse(resolved)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    # Strip fragment so #comments / #player don't create duplicate entries
    clean = urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, parsed.query, ""))
    return clean


def _same_site(url_a: str, url_b: str) -> bool:
    host_a = urlparse(url_a).netloc.lower().split(":")[0]
    host_b = urlparse(url_b).netloc.lower().split(":")[0]
    if host_a == host_b:
        return True
    parts_a = host_a.split(".")
    parts_b = host_b.split(".")
    if len(parts_a) >= 2 and len(parts_b) >= 2:
        return parts_a[-2:] == parts_b[-2:]
    return False


def _path_skeleton(url: str) -> str:
    """Convert '/videos/chnwa-1996/' -> '/videos/*' to detect repeated sibling card patterns."""
    parsed = urlparse(url)
    segs = [s for s in parsed.path.split("/") if s]
    if not segs:
        return "/"
    if len(segs) == 1:
        return "/*"
    return "/" + "/".join(segs[:-1]).lower() + "/*"


def _is_in_chrome_noise(tag: Tag) -> bool:
    """Return True if an <a> tag sits inside header/navbar/footer/hot-search dropdowns."""
    for parent in tag.parents:
        if not isinstance(parent, Tag):
            continue
        pname = (parent.name or "").lower()
        if pname in ("header", "nav", "footer"):
            return True
        cls_id = " ".join(
            [*(parent.get("class") or []), str(parent.get("id") or "")]
        ).lower()
        if any(
            kw in cls_id
            for kw in (
                "search-hot",
                "hot-search",
                "navbar",
                "site-header",
                "site-footer",
                "footer-",
                "breadcrumb",
                "friend-link",
            )
        ):
            return True
    return False


def _card_has_visual_thumbnail(a_tag: Tag) -> bool:
    """Check if <a> (or its immediate card wrapper) contains a thumbnail image or lazy background."""
    if a_tag.find(["img", "picture", "video"]):
        return True
    style = str(a_tag.get("style") or "").lower()
    if "background-image" in style or a_tag.get("data-bg") or a_tag.get("data-src"):
        return True
    for child in a_tag.find_all(True, limit=6):
        c_style = str(child.get("style") or "").lower()
        if "background-image" in c_style or child.get("data-bg") or child.get("data-src") or child.get("data-original"):
            return True
    return False


def _clean_candidate_title(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if not s:
        return ""
    if _DURATION_TEXT_RE.match(s) or _PURE_METRIC_RE.match(s):
        return ""
    # Strip leading standalone rank number + space or trailing duration token if title is otherwise rich
    s_stripped = re.sub(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}\s+", "", s)
    s_stripped = re.sub(r"\s+(?:\d{1,2}:)?\d{1,2}:\d{2}$", "", s_stripped).strip()
    return s_stripped or s


def _extract_anchor_info(a_tag: Tag) -> Tuple[str, str, bool]:
    """Return (best_title_from_this_anchor, duration_str, has_visual_thumb)."""
    has_thumb = _card_has_visual_thumbnail(a_tag)
    duration = ""

    raw_full_text = a_tag.get_text(" ", strip=True)
    if _DURATION_TEXT_RE.match(raw_full_text):
        duration = raw_full_text
    else:
        for badge in a_tag.find_all(["span", "div", "em", "i", "small"], limit=8):
            btxt = badge.get_text(strip=True)
            if _DURATION_TEXT_RE.match(btxt):
                duration = btxt
                break
        if not duration:
            dm = _INLINE_DURATION_RE.search(raw_full_text)
            if dm:
                duration = dm.group(1)

    candidates: List[str] = []

    title_attr = (a_tag.get("title") or "").strip()
    if title_attr and title_attr.lower() not in _GENERIC_ALT_WORDS:
        cleaned = _clean_candidate_title(title_attr)
        if cleaned:
            candidates.append(cleaned)

    # Prefer explicit inner title elements (<p>, <h3>, .title, etc.)
    for sub in a_tag.find_all(["h1", "h2", "h3", "h4", "h5", "p"], limit=4):
        cleaned = _clean_candidate_title(sub.get_text(" ", strip=True))
        if len(cleaned) >= 2:
            candidates.append(cleaned)

    for sub in a_tag.find_all(
        attrs={"class": re.compile(r"title|name|subject|caption", re.I)}, limit=4
    ):
        cleaned = _clean_candidate_title(sub.get_text(" ", strip=True))
        if len(cleaned) >= 2:
            candidates.append(cleaned)

    cleaned_full = _clean_candidate_title(raw_full_text)
    if cleaned_full:
        candidates.append(cleaned_full)

    for img in a_tag.find_all("img", limit=2):
        alt = (img.get("alt") or "").strip()
        if alt and alt.lower() not in _GENERIC_ALT_WORDS and len(alt) >= 4:
            cleaned = _clean_candidate_title(alt)
            if cleaned:
                candidates.append(cleaned)

    best_title = ""
    if candidates:
        # Prefer first explicit title attribute or longest meaningful title
        best_title = candidates[0] if title_attr else max(candidates, key=len)

    return best_title, duration, has_thumb


@dataclass
class _AggregatedCandidate:
    url: str
    order_index: int
    title: str = ""
    duration: str = ""
    has_thumb: bool = False
    anchor_count: int = 0


def _slug_fallback_title(url: str) -> str:
    path = urlparse(url).path.rstrip("/")
    base = path.split("/")[-1] if path else ""
    stem = re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", base, flags=re.IGNORECASE)
    return stem or url


def _extract_video_entries_from_html_page(
    html_text: str, page_url: str, page_number: int
) -> Tuple[List[CrawledVideoEntry], BeautifulSoup]:
    soup = BeautifulSoup(html_text, "html.parser")
    page_canonical = _canonicalize_url(page_url, page_url) or page_url

    def collect_anchors(exclude_chrome: bool) -> Dict[str, _AggregatedCandidate]:
        agg: Dict[str, _AggregatedCandidate] = {}
        for idx, a_tag in enumerate(soup.find_all("a", href=True)):
            if exclude_chrome and _is_in_chrome_noise(a_tag):
                continue
            resolved = _canonicalize_url(a_tag["href"], page_url)
            if not resolved or resolved == page_canonical:
                continue
            if not _same_site(resolved, page_url):
                continue

            parsed = urlparse(resolved)
            path_lower = parsed.path.lower()
            if path_lower in ("", "/"):
                continue
            if any(path_lower.endswith(ext) for ext in STATIC_NON_VIDEO_EXTENSIONS):
                continue
            if _EXCLUDED_PATH_RE.search(path_lower):
                continue
            # Exclude pure ?page=2 pagination of the current list URL
            if parsed.path == urlparse(page_canonical).path and re.search(
                r"(?:^|&)(?:page|p)=\d+(?:&|$)", parsed.query, re.I
            ):
                continue

            title, duration, has_thumb = _extract_anchor_info(a_tag)
            if resolved not in agg:
                agg[resolved] = _AggregatedCandidate(
                    url=resolved,
                    order_index=idx,
                    title=title,
                    duration=duration,
                    has_thumb=has_thumb,
                    anchor_count=1,
                )
            else:
                item = agg[resolved]
                item.anchor_count += 1
                item.has_thumb = item.has_thumb or has_thumb
                if not item.duration and duration:
                    item.duration = duration
                if title and (not item.title or len(title) > len(item.title)):
                    item.title = title
        return agg

    # First scan main content (excluding header/nav/footer/hot-search); fallback to whole page if empty
    candidates_map = collect_anchors(exclude_chrome=True)
    if not candidates_map:
        candidates_map = collect_anchors(exclude_chrome=False)

    skeleton_counts = Counter(_path_skeleton(u) for u in candidates_map.keys())

    scored_entries: List[Tuple[int, int, CrawledVideoEntry]] = []
    for url, cand in candidates_map.items():
        parsed = urlparse(url)
        path_and_query = parsed.path + ("?" + parsed.query if parsed.query else "")
        score = 0

        if _looks_like_m3u8_url(url) or _looks_like_direct_video_url(url):
            score += 8
        if _STRONG_VIDEO_PATH_RE.search(path_and_query):
            score += 5
        if cand.duration:
            score += 3
        if cand.has_thumb:
            score += 3
        if skeleton_counts[_path_skeleton(url)] >= 4:
            score += 2
        if re.search(r"[0-9]{3,}", parsed.path) or re.search(r"(?:id|v)=", parsed.query, re.I):
            score += 1

        if score >= 5:
            final_title = _repair_latin1_mojibake(cand.title) or _slug_fallback_title(url)
            scored_entries.append(
                (
                    cand.order_index,
                    score,
                    CrawledVideoEntry(
                        url=url,
                        title=final_title,
                        duration=cand.duration,
                        source_page=page_number,
                    ),
                )
            )

    # Also check if the page itself directly embeds multiple .m3u8 / .mp4 streams (when no card list exists)
    if not scored_entries:
        page_title, direct_streams, _ = _extract_media_candidates_from_html(html_text, page_url)
        for s_idx, stream_url in enumerate(direct_streams):
            t = page_title if len(direct_streams) == 1 else f"{page_title} #{s_idx + 1}"
            scored_entries.append(
                (
                    s_idx,
                    10,
                    CrawledVideoEntry(
                        url=stream_url,
                        title=t,
                        duration="",
                        source_page=page_number,
                    ),
                )
            )

    scored_entries.sort(key=lambda item: item[0])
    return [item[2] for item in scored_entries], soup


def _find_next_page_url(
    soup: BeautifulSoup, current_url: str, current_page_num: int, visited: Set[str]
) -> Optional[str]:
    # 1. <link rel="next"> or <a rel="next">
    for tag in soup.find_all(["a", "link"], attrs={"rel": re.compile(r"\bnext\b", re.I)}):
        href = tag.get("href")
        cand = _canonicalize_url(href, current_url) if href else None
        if cand and _same_site(cand, current_url) and cand not in visited:
            return cand

    # 2. Explicit "下一页" / "Next" / "»" anchor on the same domain
    for a_tag in soup.find_all("a", href=True):
        txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip().lower()
        aria = str(a_tag.get("aria-label") or a_tag.get("title") or "").strip().lower()
        if txt in _NEXT_PAGE_LABELS or aria in ("下一页", "next", "next page"):
            cand = _canonicalize_url(a_tag["href"], current_url)
            if cand and _same_site(cand, current_url) and cand not in visited:
                return cand

    # 3. Sequential page number (current_page_num + 1) inside a pagination container
    target_num_str = str(current_page_num + 1)
    for a_tag in soup.find_all("a", href=True):
        if a_tag.get_text(strip=True) != target_num_str:
            continue
        anc_classes = " ".join(
            " ".join(p.get("class") or []) + " " + str(p.get("id") or "")
            for p in a_tag.parents
            if isinstance(p, Tag)
        ).lower()
        if any(k in anc_classes for k in ("page", "pager", "pagination")):
            cand = _canonicalize_url(a_tag["href"], current_url)
            if cand and _same_site(cand, current_url) and cand not in visited:
                return cand

    return None


class _SilentYtDlpLogger:
    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        pass


def _has_dedicated_ytdlp_extractor(url: str) -> bool:
    """Fast 0.1ms regex check: True only if a dedicated non-Generic yt-dlp extractor matches `url`."""
    try:
        for ie_cls in yt_dlp.extractor.gen_extractor_classes():
            if ie_cls.ie_key().lower() == "generic":
                continue
            if ie_cls.suitable(url):
                return True
    except Exception:
        return True
    return False


def _try_ytdlp_playlist_crawl(
    page_url: str,
    max_items: int,
    cancel_token: CancelToken,
) -> List[CrawledVideoEntry]:
    """Use yt-dlp flat extraction if the URL is a recognized platform playlist/collection/multi-part video."""
    cancel_token.raise_if_cancelled()
    if not _has_dedicated_ytdlp_extractor(page_url):
        return []
    opts = {
        "extract_flat": "in_playlist",
        "noplaylist": False,
        "playlistend": max_items,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": 15,
        "logger": _SilentYtDlpLogger(),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(page_url, download=False)
        if not info or not isinstance(info, dict):
            return []
        extractor = str(info.get("extractor_key") or info.get("extractor") or "")
        entries_raw = info.get("entries")
        if not entries_raw:
            return []
        # Skip GenericIE single-page fallback so our richer HTML card crawler handles general websites
        if extractor.lower() == "generic":
            return []

        results: List[CrawledVideoEntry] = []
        seen: Set[str] = set()
        for idx, entry in enumerate(entries_raw):
            cancel_token.raise_if_cancelled()
            if not isinstance(entry, dict):
                continue
            e_url = entry.get("url") or entry.get("webpage_url")
            if not e_url:
                continue
            resolved = _canonicalize_url(str(e_url), page_url) or str(e_url)
            if resolved in seen:
                continue
            seen.add(resolved)
            title = _repair_latin1_mojibake(str(entry.get("title") or f"视频 #{idx + 1}"))
            dur_val = entry.get("duration")
            dur_str = ""
            if isinstance(dur_val, (int, float)) and dur_val > 0:
                mins, secs = divmod(int(dur_val), 60)
                hrs, mins = divmod(mins, 60)
                dur_str = f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs else f"{mins:02d}:{secs:02d}"
            results.append(
                CrawledVideoEntry(url=resolved, title=title, duration=dur_str, source_page=1)
            )
            if len(results) >= max_items:
                break
        return results


def crawl_page_videos(
    page_url: str,
    max_pages: int = 1,
    cancel_token: Optional[CancelToken] = None,
    progress_cb: Optional[CrawlProgressCallback] = None,
    timeout: int = 20,
) -> List[CrawledVideoEntry]:
    """Crawl all video items from a list/category/playlist/collection URL across up to `max_pages` pages."""
    token = cancel_token or CancelToken()
    token.raise_if_cancelled()
    max_pages = max(1, min(max_pages, 20))

    if progress_cb:
        progress_cb("正在尝试平台合集/播放列表快速解析...", 0)

    # 1. Try dedicated platform playlist/collection extraction first (Bilibili合集/分P, YouTube播放列表, etc.)
    try:
        platform_items = _try_ytdlp_playlist_crawl(
            page_url=page_url,
            max_items=max_pages * 60,
            cancel_token=token,
        )
        if len(platform_items) >= 2:
            if progress_cb:
                progress_cb(f"平台合集解析完成，共发现 {len(platform_items)} 个视频", len(platform_items))
            return platform_items
    except Exception:
        pass

    # 2. Universal multi-page HTML DOM video-card & stream crawler
    session = requests.Session()
    current_url: Optional[str] = page_url
    visited_pages: Set[str] = set()
    seen_videos: Set[str] = set()
    all_entries: List[CrawledVideoEntry] = []

    for page_idx in range(1, max_pages + 1):
        token.raise_if_cancelled()
        if not current_url:
            break
        canon_page = _canonicalize_url(current_url, current_url) or current_url
        if canon_page in visited_pages:
            break
        visited_pages.add(canon_page)

        if progress_cb:
            progress_cb(
                f"正在抓取并分析第 {page_idx}/{max_pages} 页 ({canon_page})...",
                len(all_entries),
            )

        resp = session.get(
            current_url,
            headers=_build_headers(_origin_referer(current_url)),
            timeout=timeout,
        )
        resp.raise_for_status()
        final_page_url = resp.url
        visited_pages.add(_canonicalize_url(final_page_url, final_page_url) or final_page_url)

        html_text = _decode_response_text(resp, resp.content)
        page_entries, soup = _extract_video_entries_from_html_page(
            html_text=html_text,
            page_url=final_page_url,
            page_number=page_idx,
        )

        for entry in page_entries:
            if entry.url not in seen_videos:
                seen_videos.add(entry.url)
                all_entries.append(entry)

        if progress_cb:
            progress_cb(
                f"第 {page_idx} 页扫描完成，累计发现 {len(all_entries)} 个视频",
                len(all_entries),
            )

        if page_idx < max_pages:
            next_url = _find_next_page_url(soup, final_page_url, page_idx, visited_pages)
            if not next_url:
                break
            current_url = next_url

    return all_entries
