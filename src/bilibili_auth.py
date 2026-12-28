"""Official Bilibili Web QR Code login, cookie persistence (Netscape format), and VIP status checker."""

from __future__ import annotations

import http.cookiejar
import io
import os
import time
from dataclasses import asdict, dataclass
from typing import Optional

import qrcode
import requests
from PIL import Image, ImageDraw

from .config_manager import get_bilibili_avatar_path, get_bilibili_cookie_path
from .sniffer import DEFAULT_USER_AGENT

BILI_HEADERS = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
    "Accept": "application/json, text/plain, */*",
}


@dataclass
class BiliUserInfo:
    uname: str
    mid: int
    is_vip: bool
    vip_label: str
    avatar_path: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> Optional["BiliUserInfo"]:
        if not data or not isinstance(data, dict) or not data.get("uname"):
            return None
        return cls(
            uname=str(data.get("uname", "")),
            mid=int(data.get("mid", 0) or 0),
            is_vip=bool(data.get("is_vip", False)),
            vip_label=str(data.get("vip_label", "")),
            avatar_path=str(data.get("avatar_path", "")),
        )


@dataclass
class BiliQrSession:
    qrcode_key: str
    qr_url: str
    qr_png_bytes: bytes
    http_session: requests.Session


@dataclass
class BiliPollResult:
    code: int  # 0=success, 86101=waiting, 86090=scanned_wait_confirm, 86038=expired, -1=error
    message: str
    user: Optional[BiliUserInfo] = None


def _render_qr_png(url: str, box_size: int = 8) -> bytes:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    pil_img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF").convert("RGBA")
    pil_img = pil_img.resize((240, 240), Image.Resampling.NEAREST)
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    return buf.getvalue()


def _download_circular_avatar(face_url: str, dest_path: str) -> str:
    if not face_url:
        return ""
    try:
        resp = requests.get(face_url, headers=BILI_HEADERS, timeout=10)
        resp.raise_for_status()
        raw = Image.open(io.BytesIO(resp.content)).convert("RGBA").resize(
            (64, 64), Image.Resampling.LANCZOS
        )
        # Anti-aliased 4x supersampled circle mask
        mask_hi = Image.new("L", (256, 256), 0)
        ImageDraw.Draw(mask_hi).ellipse((4, 4, 251, 251), fill=255)
        mask = mask_hi.resize((64, 64), Image.Resampling.LANCZOS)
        out = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        out.paste(raw, (0, 0), mask)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        out.save(dest_path, format="PNG")
        return dest_path
    except Exception:
        return ""


def _export_session_to_netscape_cookiefile(session: requests.Session, cookie_path: str) -> None:
    """Save requests.Session cookies into standard Netscape HTTP Cookie File for yt-dlp."""
    os.makedirs(os.path.dirname(cookie_path), exist_ok=True)
    jar = http.cookiejar.MozillaCookieJar(cookie_path)
    now_plus_year = int(time.time()) + 365 * 86400

    for c in session.cookies:
        domain = c.domain or ".bilibili.com"
        if not domain.startswith(".") and "bilibili.com" in domain:
            domain = "." + domain
        expires = int(c.expires) if c.expires else now_plus_year
        cookie_obj = http.cookiejar.Cookie(
            version=0,
            name=c.name,
            value=c.value or "",
            port=None,
            port_specified=False,
            domain=domain,
            domain_specified=True,
            domain_initial_dot=domain.startswith("."),
            path=c.path or "/",
            path_specified=True,
            secure=bool(c.secure),
            expires=expires,
            discard=False,
            comment=None,
            comment_url=None,
            rest={},
            rfc2109=False,
        )
        jar.set_cookie(cookie_obj)
    jar.save(ignore_discard=True, ignore_expires=True)


def _fetch_bili_nav_profile(session: requests.Session) -> Optional[BiliUserInfo]:
    resp = session.get(
        "https://api.bilibili.com/x/web-interface/nav",
        headers=BILI_HEADERS,
        timeout=12,
    )
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data") or {}
    if payload.get("code") != 0 or not data.get("isLogin"):
        return None

    uname = str(data.get("uname") or "B站用户")
    mid = int(data.get("mid") or 0)
    vip_status = int(data.get("vipStatus") or 0)
    vip_label_obj = data.get("vip_label") or {}
    vip_text = str(vip_label_obj.get("text") or ("大会员" if vip_status == 1 else "普通用户"))
    face_url = str(data.get("face") or "")

    avatar_path = _download_circular_avatar(face_url, get_bilibili_avatar_path())
    return BiliUserInfo(
        uname=uname,
        mid=mid,
        is_vip=(vip_status == 1),
        vip_label=vip_text,
        avatar_path=avatar_path,
    )


def create_bilibili_qr_session() -> BiliQrSession:
    """Request a fresh login QR code from Bilibili Passport and warm up browser buvid cookies."""
    sess = requests.Session()
    sess.headers.update(BILI_HEADERS)

    # Warm up buvid3/b_nut cookies on bilibili.com so yt-dlp 4K/1080P60 WBI requests succeed cleanly
    try:
        sess.get("https://www.bilibili.com/", timeout=10)
    except Exception:
        pass

    resp = sess.get(
        "https://passport.bilibili.com/x/passport-login/web/qrcode/generate",
        timeout=12,
    )
    resp.raise_for_status()
    body = resp.json()
    if body.get("code") != 0 or not body.get("data"):
        raise RuntimeError(f"获取 B 站二维码失败: {body.get('message') or body}")

    qr_url = str(body["data"]["url"])
    qr_key = str(body["data"]["qrcode_key"])
    png_bytes = _render_qr_png(qr_url)
    return BiliQrSession(
        qrcode_key=qr_key,
        qr_url=qr_url,
        qr_png_bytes=png_bytes,
        http_session=sess,
    )


def poll_bilibili_qr_login(qr_sess: BiliQrSession) -> BiliPollResult:
    """Poll Bilibili Passport QR status once; on success, persist cookies & fetch user profile."""
    resp = qr_sess.http_session.get(
        "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
        params={"qrcode_key": qr_sess.qrcode_key},
        timeout=12,
    )
    resp.raise_for_status()
    body = resp.json()
    if body.get("code") != 0:
        return BiliPollResult(-1, f"接口异常: {body.get('message')}")

    data = body.get("data") or {}
    status_code = int(data.get("code", -1))

    if status_code == 86101:
        return BiliPollResult(86101, "请打开手机「哔哩哔哩 App」扫描上方二维码")
    if status_code == 86090:
        return BiliPollResult(86090, "已扫码！请在手机上点击「确认登录」")
    if status_code == 86038:
        return BiliPollResult(86038, "二维码已过期，请点击下方「刷新二维码」")
    if status_code == 0:
        # Follow cross-domain cookie url if returned
        cross_url = data.get("url")
        if isinstance(cross_url, str) and cross_url.startswith("http"):
            try:
                qr_sess.http_session.get(cross_url, timeout=10)
            except Exception:
                pass
        cookie_path = get_bilibili_cookie_path()
        _export_session_to_netscape_cookiefile(qr_sess.http_session, cookie_path)
        user_info = _fetch_bili_nav_profile(qr_sess.http_session)
        if user_info is None:
            user_info = BiliUserInfo(uname="B站已登录用户", mid=0, is_vip=False, vip_label="已登录")
        return BiliPollResult(0, f"登录成功：{user_info.uname}", user=user_info)

    return BiliPollResult(status_code, str(data.get("message") or "等待扫码中..."))


def verify_saved_bilibili_session() -> Optional[BiliUserInfo]:
    """Check if saved bilibili_cookies.txt exists and is still valid; return updated BiliUserInfo or None."""
    cookie_path = get_bilibili_cookie_path()
    if not os.path.isfile(cookie_path):
        return None
    try:
        jar = http.cookiejar.MozillaCookieJar(cookie_path)
        jar.load(ignore_discard=True, ignore_expires=True)
        sess = requests.Session()
        sess.headers.update(BILI_HEADERS)
        sess.cookies.update(jar)
        return _fetch_bili_nav_profile(sess)
    except Exception:
        return None


def clear_bilibili_session() -> None:
    """Delete persisted Bilibili cookies & cached avatar."""
    for p in (get_bilibili_cookie_path(), get_bilibili_avatar_path()):
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


def get_active_bilibili_cookiefile() -> Optional[str]:
    """Return cookiefile path if a valid cookie file exists on disk."""
    p = get_bilibili_cookie_path()
    if os.path.isfile(p) and os.path.getsize(p) > 32:
        return p
    return None
