"""Qt 6 (PySide6) Desktop GUI featuring persistent themes, real-time frosted-glass custom wallpaper,
Bilibili QR login, dynamic site quality probing, HEVC/H.265 modes, selectable GPU acceleration, and whole-page crawling."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Optional

from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .bilibili_auth import (
    BiliQrSession,
    BiliUserInfo,
    clear_bilibili_session,
    create_bilibili_qr_session,
    poll_bilibili_qr_login,
    verify_saved_bilibili_session,
)
from .config_manager import (
    ConfigManager,
    clear_cached_wallpapers,
    get_config_dir,
    import_wallpaper_to_userdata,
)
from .downloader import (
    ProbeQualitiesResult,
    download_and_convert_video,
    parse_url_lines,
    probe_url_qualities,
)
from .ffmpeg_utils import locate_ffmpeg
from .gpu_accel import EncodeDevice, list_available_encode_devices
from .models import (
    CancelToken,
    ConvertMode,
    ConvertProgress,
    DownloadCancelledError,
    DownloadProgress,
    TaskStage,
    VideoQualityOption,
    VideoTask,
    format_bytes,
    format_duration,
    format_speed,
)
from .page_crawler import CrawledVideoEntry, crawl_page_videos

FONT_FAMILY = "Microsoft YaHei UI"


def locate_asset(filename: str) -> Optional[str]:
    candidates: List[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", filename))
        candidates.append(os.path.join(meipass, filename))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "assets", filename))
    proj_root = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates.append(os.path.join(proj_root, "assets", filename))
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return None


def _pil_to_qpixmap(pil_img: Image.Image) -> QPixmap:
    rgba = pil_img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


class WallpaperBackdrop:
    """Manages custom background wallpaper scaling, brightness adjustment, and fast Gaussian frosted-glass buffer."""

    def __init__(self) -> None:
        self._source_path: str = ""
        self._raw_pil: Optional[Image.Image] = None
        self._cached_key: Optional[tuple] = None
        self.base_pixmap: Optional[QPixmap] = None
        self.blurred_pixmap: Optional[QPixmap] = None

    @property
    def has_wallpaper(self) -> bool:
        return self._raw_pil is not None

    def set_image_path(self, path: str) -> bool:
        clean = (path or "").strip()
        if not clean or not os.path.isfile(clean):
            self._source_path = ""
            self._raw_pil = None
            self._cached_key = None
            self.base_pixmap = None
            self.blurred_pixmap = None
            return False
        if clean == self._source_path and self._raw_pil is not None:
            return True
        try:
            img = Image.open(clean)
            img = ImageOps.exif_transpose(img).convert("RGB")
            # Cap stored source in memory to 2560px max edge for low RAM & ultra-fast real-time slider updates
            if max(img.size) > 2560:
                img.thumbnail((2560, 2560), Image.Resampling.LANCZOS)
            self._source_path = clean
            self._raw_pil = img
            self._cached_key = None
            return True
        except Exception:
            self._source_path = ""
            self._raw_pil = None
            self._cached_key = None
            self.base_pixmap = None
            self.blurred_pixmap = None
            return False

    def ensure_rendered(self, width: int, height: int, brightness_pct: int, blur_radius: int) -> None:
        if self._raw_pil is None or width < 32 or height < 32:
            self.base_pixmap = None
            self.blurred_pixmap = None
            return

        key = (self._source_path, width, height, brightness_pct, blur_radius)
        if self._cached_key == key and self.base_pixmap is not None and self.blurred_pixmap is not None:
            return

        fitted = ImageOps.fit(self._raw_pil, (width, height), method=Image.Resampling.BILINEAR)
        if brightness_pct != 100:
            fitted = ImageEnhance.Brightness(fitted).enhance(max(0.05, brightness_pct / 100.0))

        self.base_pixmap = _pil_to_qpixmap(fitted)

        if blur_radius <= 0:
            self.blurred_pixmap = self.base_pixmap
        else:
            # Fast 2.5x downsampled Gaussian blur -> smooth upscale gives silky 60fps frosted glass
            scale = 2.5
            sw = max(16, int(width / scale))
            sh = max(16, int(height / scale))
            small = fitted.resize((sw, sh), Image.Resampling.BILINEAR)
            blurred_small = small.filter(ImageFilter.GaussianBlur(radius=blur_radius / scale))
            blurred_full = blurred_small.resize((width, height), Image.Resampling.BILINEAR)
            self.blurred_pixmap = _pil_to_qpixmap(blurred_full)

        self._cached_key = key


class GlassCard(QFrame):
    """Rounded frosted-glass card that samples & blurs the wallpaper directly underneath it."""

    def __init__(
        self,
        backdrop_getter: Callable[[], tuple[WallpaperBackdrop, str, int]],
        radius: int = 14,
        is_subcard: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._get_backdrop = backdrop_getter
        self._radius = radius
        self._is_subcard = is_subcard
        self._accent_border: Optional[QColor] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def set_highlight_color(self, color_hex: Optional[str]) -> None:
        self._accent_border = QColor(color_hex) if color_hex else None
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect_f = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        path = QPainterPath()
        path.addRoundedRect(rect_f, self._radius, self._radius)

        backdrop, theme, opacity_pct = self._get_backdrop()
        is_dark = theme == "dark"

        painter.save()
        painter.setClipPath(path)

        if backdrop.has_wallpaper and backdrop.blurred_pixmap is not None:
            win = self.window()
            top_left = self.mapTo(win, QPoint(0, 0))
            src_rect = QRect(top_left, self.size())
            painter.drawPixmap(self.rect(), backdrop.blurred_pixmap, src_rect)

            alpha = int(round(255 * (opacity_pct / 100.0)))
            if self._is_subcard:
                alpha = min(245, alpha + 18)
            if is_dark:
                tint = QColor(15, 23, 42, alpha)
            else:
                tint = QColor(255, 255, 255, alpha)
            painter.fillRect(self.rect(), tint)
        else:
            if is_dark:
                fill = QColor("#162033") if self._is_subcard else QColor("#111827")
            else:
                fill = QColor("#F4F7FB") if self._is_subcard else QColor("#FFFFFF")
            painter.fillRect(self.rect(), fill)

        painter.restore()

        # Crisp specular glass border
        if self._accent_border is not None:
            pen = QPen(self._accent_border, 1.8)
        elif backdrop.has_wallpaper:
            border_c = QColor(255, 255, 255, 58) if is_dark else QColor(255, 255, 255, 175)
            pen = QPen(border_c, 1.1)
        else:
            border_c = QColor("#243247") if (is_dark and self._is_subcard) else (
                QColor("#1E293B") if is_dark else QColor("#DCE3EE")
            )
            pen = QPen(border_c, 1.1)

        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class TaskItemWidget(QFrame):
    """Individual task row inside the batch task queue scroll area."""

    def __init__(
        self,
        index: int,
        url: str,
        theme_getter: Callable[[], str],
        on_reveal: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.index = index
        self.url = url
        self._get_theme = theme_getter
        self._on_reveal = on_reveal
        self._output_path: str = ""
        self._strip_color = "#64748B"

        self.setFixedHeight(58)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(10)

        self.strip = QFrame()
        self.strip.setFixedWidth(4)
        layout.addWidget(self.strip)

        mid = QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(2)

        short_u = url if len(url) <= 46 else (url[:43] + "...")
        self.title_lbl = QLabel(f"#{index + 1:02d}  {short_u}")
        self.title_lbl.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        self.sub_lbl = QLabel(short_u)
        self.sub_lbl.setFont(QFont(FONT_FAMILY, 8))
        mid.addWidget(self.title_lbl)
        mid.addWidget(self.sub_lbl)
        layout.addLayout(mid, 1)

        self.status_lbl = QLabel("排队等待")
        self.status_lbl.setFont(QFont(FONT_FAMILY, 8, QFont.Weight.Bold))
        layout.addWidget(self.status_lbl)

        self.open_btn = QPushButton("定位 MP4")
        self.open_btn.setObjectName("emeraldSmallBtn")
        self.open_btn.setFixedSize(74, 25)
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.hide()
        self.open_btn.clicked.connect(lambda: self._on_reveal(self._output_path))
        layout.addWidget(self.open_btn)

        self.apply_style()

    def set_strip_and_status(self, color_hex: str, text: str) -> None:
        self._strip_color = color_hex
        self.status_lbl.setText(text)
        self.status_lbl.setStyleSheet(f"color: {color_hex}; background: transparent; border: none;")
        self.strip.setStyleSheet(f"background-color: {color_hex}; border-radius: 2px;")

    def mark_completed(self, title: str, mp4_path: str) -> None:
        self._output_path = mp4_path
        short_t = title if len(title) <= 36 else (title[:33] + "...")
        self.title_lbl.setText(f"#{self.index + 1:02d}  {short_t}.mp4")
        try:
            sz = format_bytes(os.path.getsize(mp4_path))
            self.sub_lbl.setText(f"MP4 转换完成  ·  {sz}")
        except OSError:
            pass
        self.set_strip_and_status("#10B981", "✓ 已完成")
        self.open_btn.show()

    def apply_style(self) -> None:
        is_dark = self._get_theme() == "dark"
        bg = "rgba(22, 32, 51, 165)" if is_dark else "rgba(241, 245, 249, 195)"
        border = "rgba(255, 255, 255, 26)" if is_dark else "rgba(15, 23, 42, 22)"
        t_col = "#F8FAFC" if is_dark else "#0F172A"
        s_col = "#94A3B8" if is_dark else "#64748B"
        self.setStyleSheet(
            f"TaskItemWidget {{ background-color: {bg}; border: 1px solid {border}; border-radius: 9px; }}"
        )
        self.title_lbl.setStyleSheet(f"color: {t_col}; background: transparent; border: none;")
        self.sub_lbl.setStyleSheet(f"color: {s_col}; background: transparent; border: none;")
        self.set_strip_and_status(self._strip_color, self.status_lbl.text())


class WallpaperSettingsDialog(QDialog):
    """Live floating dialog for selecting custom wallpaper & adjusting brightness, frosted opacity, and blur."""

    def __init__(self, parent_win: "AuroraVideoMainWindow") -> None:
        super().__init__(parent_win)
        self._win = parent_win
        self.setWindowTitle("自定义背景壁纸与毛玻璃效果调节")
        self.setFixedSize(470, 340)
        self.setModal(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        title = QLabel("🖼  自定义背景壁纸与毛玻璃调节")
        title.setFont(QFont(FONT_FAMILY, 12, QFont.Weight.Bold))
        layout.addWidget(title)

        # File chooser row
        file_row = QHBoxLayout()
        self.path_lbl = QLabel()
        self.path_lbl.setFont(QFont(FONT_FAMILY, 9))
        self.path_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        file_row.addWidget(self.path_lbl, 1)

        choose_btn = QPushButton("选择壁纸图片")
        choose_btn.setObjectName("primaryBlueBtn")
        choose_btn.setFixedHeight(30)
        choose_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_btn.clicked.connect(self._pick_image)
        file_row.addWidget(choose_btn)

        clear_btn = QPushButton("清除壁纸")
        clear_btn.setObjectName("neutralBtn")
        clear_btn.setFixedHeight(30)
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_image)
        file_row.addWidget(clear_btn)
        layout.addLayout(file_row)

        s = self._win.config.settings

        # Slider 1: Wallpaper Brightness / Dimming
        self.bright_slider, self.bright_val_lbl = self._add_slider_row(
            layout,
            "背景明暗度",
            15,
            130,
            s.bg_brightness,
            "%",
            self._on_slider_changed,
        )

        # Slider 2: Frosted Glass Card Opacity / Translucency
        self.opacity_slider, self.opacity_val_lbl = self._add_slider_row(
            layout,
            "毛玻璃卡片不透明度（越低越通透）",
            15,
            95,
            s.card_opacity,
            "%",
            self._on_slider_changed,
        )

        # Slider 3: Frosted Glass Gaussian Blur Radius
        self.blur_slider, self.blur_val_lbl = self._add_slider_row(
            layout,
            "毛玻璃模糊度（高斯模糊半径）",
            0,
            45,
            s.glass_blur,
            " px",
            self._on_slider_changed,
        )

        layout.addStretch(1)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton("恢复默认参数")
        reset_btn.setObjectName("neutralBtn")
        reset_btn.setFixedHeight(32)
        reset_btn.clicked.connect(self._reset_defaults)
        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)

        close_btn = QPushButton("完成")
        close_btn.setObjectName("emeraldCtaBtn")
        close_btn.setFixedSize(92, 32)
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._refresh_path_text()
        self.apply_dialog_theme()

    def _add_slider_row(
        self,
        parent_layout: QVBoxLayout,
        title: str,
        min_v: int,
        max_v: int,
        init_v: int,
        unit: str,
        callback: Callable[[], None],
    ) -> tuple[QSlider, QLabel]:
        box = QVBoxLayout()
        box.setSpacing(4)
        top = QHBoxLayout()
        lbl = QLabel(title)
        lbl.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        val_lbl = QLabel(f"{init_v}{unit}")
        val_lbl.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(val_lbl)
        box.addLayout(top)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(min_v, max_v)
        slider.setValue(init_v)
        slider.valueChanged.connect(lambda v: (val_lbl.setText(f"{v}{unit}"), callback()))
        box.addWidget(slider)
        parent_layout.addLayout(box)
        return slider, val_lbl

    def _refresh_path_text(self) -> None:
        p = self._win.config.settings.bg_image_path
        if p and os.path.isfile(p):
            base = os.path.basename(p)
            self.path_lbl.setText(f"当前壁纸: {base if len(base) <= 28 else base[:25] + '...'}")
        else:
            self.path_lbl.setText("当前未设置背景图（选择图片后即可激活毛玻璃效果）")

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择自定义背景图片",
            os.path.expanduser("~"),
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            stored_path = import_wallpaper_to_userdata(os.path.normpath(path))
            self._win.apply_wallpaper_settings(
                image_path=stored_path,
                brightness=self.bright_slider.value(),
                card_opacity=self.opacity_slider.value(),
                glass_blur=self.blur_slider.value(),
            )
            self._refresh_path_text()

    def _clear_image(self) -> None:
        clear_cached_wallpapers()
        self._win.apply_wallpaper_settings(
            image_path="",
            brightness=self.bright_slider.value(),
            card_opacity=self.opacity_slider.value(),
            glass_blur=self.blur_slider.value(),
        )
        self._refresh_path_text()

    def _on_slider_changed(self) -> None:
        self._win.apply_wallpaper_settings(
            image_path=self._win.config.settings.bg_image_path,
            brightness=self.bright_slider.value(),
            card_opacity=self.opacity_slider.value(),
            glass_blur=self.blur_slider.value(),
        )

    def _reset_defaults(self) -> None:
        self.bright_slider.setValue(72)
        self.opacity_slider.setValue(62)
        self.blur_slider.setValue(20)

    def apply_dialog_theme(self) -> None:
        self.setStyleSheet(self._win.build_dialog_stylesheet())


class BilibiliQrLoginDialog(QDialog):
    """Modal dialog displaying official Bilibili QR login code & managing logged-in Bilibili account."""

    qrLoaded = Signal(object, str)      # (BiliQrSession | None, error_msg)
    pollUpdated = Signal(int, str, object)  # (code, message, BiliUserInfo | None)

    def __init__(self, parent_win: "AuroraVideoMainWindow") -> None:
        super().__init__(parent_win)
        self._win = parent_win
        self.setWindowTitle("哔哩哔哩 (B站) 扫码登录  ·  解锁 1080P60 / 高码率 / 4K 超清")
        self.setFixedSize(410, 450)
        self.setModal(True)

        self._qr_session: Optional[BiliQrSession] = None
        self._polling_active = False
        self._poll_in_flight = False

        self.qrLoaded.connect(self._on_qr_loaded)
        self.pollUpdated.connect(self._on_poll_result)

        self._timer = QTimer(self)
        self._timer.setInterval(1600)
        self._timer.timeout.connect(self._trigger_poll_tick)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        hdr = QLabel("📺  哔哩哔哩账号扫码登录")
        hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.setFont(QFont(FONT_FAMILY, 13, QFont.Weight.Bold))
        layout.addWidget(hdr)

        sub = QLabel("使用手机哔哩哔哩 App 扫码授权，自动解锁大会员 4K / 1080P60 / 高码率画质")
        sub.setWordWrap(True)
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setFont(QFont(FONT_FAMILY, 9))
        layout.addWidget(sub)

        # Current logged-in user banner (if already logged in)
        self.account_banner = QLabel()
        self.account_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.account_banner.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        layout.addWidget(self.account_banner)

        # White QR frame
        qr_wrap = QHBoxLayout()
        qr_wrap.addStretch(1)
        self.qr_card = QFrame()
        self.qr_card.setFixedSize(256, 256)
        self.qr_card.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border-radius: 14px; border: 2px solid #FB7299; }"
        )
        qr_card_lay = QVBoxLayout(self.qr_card)
        qr_card_lay.setContentsMargins(8, 8, 8, 8)
        self.qr_img_lbl = QLabel("正在加载二维码...")
        self.qr_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_img_lbl.setStyleSheet("color: #334155; font-size: 12px; border: none;")
        qr_card_lay.addWidget(self.qr_img_lbl)
        qr_wrap.addWidget(self.qr_card)
        qr_wrap.addStretch(1)
        layout.addLayout(qr_wrap)

        self.status_lbl = QLabel("正在连接 B 站官方通行证服务...")
        self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_lbl.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        layout.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        self.refresh_btn = QPushButton("刷新二维码")
        self.refresh_btn.setObjectName("primaryBlueBtn")
        self.refresh_btn.setFixedHeight(32)
        self.refresh_btn.clicked.connect(self._request_new_qr)
        btn_row.addWidget(self.refresh_btn)

        self.logout_btn = QPushButton("退出当前账号")
        self.logout_btn.setObjectName("dangerBtn")
        self.logout_btn.setFixedHeight(32)
        self.logout_btn.clicked.connect(self._do_logout)
        btn_row.addWidget(self.logout_btn)

        close_btn = QPushButton("关闭")
        close_btn.setObjectName("neutralBtn")
        close_btn.setFixedHeight(32)
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self.setStyleSheet(self._win.build_dialog_stylesheet())
        self._refresh_account_banner()
        self._request_new_qr()

    def _refresh_account_banner(self) -> None:
        user = self._win.bili_user
        if user:
            self.account_banner.setText(f"当前已登录：{user.uname}  [{user.vip_label}]")
            self.account_banner.setStyleSheet("color: #10B981;")
            self.account_banner.show()
            self.logout_btn.show()
        else:
            self.account_banner.hide()
            self.logout_btn.hide()

    def _request_new_qr(self) -> None:
        self._polling_active = False
        self._timer.stop()
        self.qr_img_lbl.setPixmap(QPixmap())
        self.qr_img_lbl.setText("正在生成二维码...")
        self.status_lbl.setText("正在向 B 站请求最新登录二维码...")
        self.refresh_btn.setEnabled(False)

        def _worker() -> None:
            try:
                sess = create_bilibili_qr_session()
                self.qrLoaded.emit(sess, "")
            except Exception as exc:
                self.qrLoaded.emit(None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_qr_loaded(self, sess: Optional[BiliQrSession], err: str) -> None:
        self.refresh_btn.setEnabled(True)
        if err or sess is None:
            self.qr_img_lbl.setText("加载失败")
            self.status_lbl.setText(f"二维码获取失败: {err}")
            return
        self._qr_session = sess
        pix = QPixmap()
        pix.loadFromData(sess.qr_png_bytes, "PNG")
        self.qr_img_lbl.setPixmap(pix)
        self.status_lbl.setText("请打开手机「哔哩哔哩 App」扫描上方二维码")
        self._polling_active = True
        self._timer.start()

    def _trigger_poll_tick(self) -> None:
        if not self._polling_active or self._poll_in_flight or self._qr_session is None:
            return
        self._poll_in_flight = True
        sess = self._qr_session

        def _worker() -> None:
            try:
                res = poll_bilibili_qr_login(sess)
                self.pollUpdated.emit(res.code, res.message, res.user)
            except Exception as exc:
                self.pollUpdated.emit(-1, f"轮询网络波动: {exc}", None)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_poll_result(self, code: int, msg: str, user_obj: object) -> None:
        self._poll_in_flight = False
        if not self._polling_active:
            return
        self.status_lbl.setText(msg)
        if code == 86090:
            self.status_lbl.setStyleSheet("color: #F59E0B;")
        elif code == 86038:
            self._polling_active = False
            self._timer.stop()
            self.status_lbl.setStyleSheet("color: #EF4444;")
        elif code == 0 and isinstance(user_obj, BiliUserInfo):
            self._polling_active = False
            self._timer.stop()
            self.status_lbl.setStyleSheet("color: #10B981;")
            self._win.on_bilibili_login_changed(user_obj)
            self._refresh_account_banner()
            QTimer.singleShot(700, self.accept)

    def _do_logout(self) -> None:
        clear_bilibili_session()
        self._win.on_bilibili_login_changed(None)
        self._refresh_account_banner()
        self.status_lbl.setText("已退出 B 站账号登录，可重新扫码登录")

    def closeEvent(self, event) -> None:
        self._polling_active = False
        self._timer.stop()
        super().closeEvent(event)


class QtPageCrawlerDialog(QDialog):
    """Whole-page / multi-page video list crawler dialog in Qt 6."""

    crawlProgress = Signal(str, int)
    crawlDone = Signal(object)
    crawlError = Signal(str)
    crawlCancelled = Signal()

    def __init__(
        self,
        parent_win: "AuroraVideoMainWindow",
        initial_url: str,
        on_import: Callable[[List[str], bool], None],
    ) -> None:
        super().__init__(parent_win)
        self._win = parent_win
        self._on_import = on_import
        self.setWindowTitle("整页视频列表智能爬虫  ·  自动嗅探与批量选集")
        self.resize(900, 620)
        self.setMinimumSize(780, 500)

        self._cancel_token: Optional[CancelToken] = None
        self._is_crawling = False
        self._entries: List[CrawledVideoEntry] = []
        self._checkboxes: List[QCheckBox] = []
        self._row_widgets: List[QFrame] = []

        self.crawlProgress.connect(lambda msg, _n: self.status_lbl.setText(msg))
        self.crawlDone.connect(self._on_crawl_done)
        self.crawlError.connect(self._on_crawl_err)
        self.crawlCancelled.connect(self._on_crawl_cancelled)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel("✦  整页视频列表智能爬虫（支持分类页 / 标签页自动翻页 & B站/YouTube 合集）")
        title.setFont(QFont(FONT_FAMILY, 12, QFont.Weight.Bold))
        layout.addWidget(title)

        # URL & pages bar
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(QLabel("列表页网址:"))
        self.url_edit = QLineEdit(initial_url)
        self.url_edit.setPlaceholderText("粘贴分类页、标签页、搜索页或频道合集链接...")
        self.url_edit.setFixedHeight(34)
        self.url_edit.returnPressed.connect(self._toggle_crawl)
        top_row.addWidget(self.url_edit, 1)

        paste_btn = QPushButton("粘贴")
        paste_btn.setObjectName("neutralBtn")
        paste_btn.setFixedSize(58, 34)
        paste_btn.clicked.connect(self._paste_clip)
        top_row.addWidget(paste_btn)

        self.pages_combo = QComboBox()
        self.pages_combo.setFixedHeight(34)
        self.pages_combo.setMinimumWidth(140)
        for text, pcount in [
            ("仅当前页 (1 页)", 1),
            ("自动连爬 2 页", 2),
            ("自动连爬 3 页", 3),
            ("自动连爬 5 页", 5),
            ("自动连爬 10 页", 10),
        ]:
            self.pages_combo.addItem(text, pcount)
        top_row.addWidget(self.pages_combo)

        self.crawl_btn = QPushButton("🔍 开始嗅探整页")
        self.crawl_btn.setObjectName("indigoBtn")
        self.crawl_btn.setFixedSize(138, 34)
        self.crawl_btn.clicked.connect(self._toggle_crawl)
        top_row.addWidget(self.crawl_btn)
        layout.addLayout(top_row)

        # Filter & selection bar
        sel_row = QHBoxLayout()
        self.status_lbl = QLabel("准备就绪  ·  输入网址后点击“开始嗅探整页”")
        self.status_lbl.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        sel_row.addWidget(self.status_lbl, 1)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("按标题关键词筛选...")
        self.filter_edit.setFixedSize(190, 28)
        self.filter_edit.textChanged.connect(self._apply_filter)
        sel_row.addWidget(self.filter_edit)

        for lbl, fn in [
            ("全选", lambda: self._set_visible_checked(True)),
            ("反选", self._invert_visible),
            ("全不选", lambda: self._set_visible_checked(False)),
        ]:
            b = QPushButton(lbl)
            b.setObjectName("neutralBtn")
            b.setFixedHeight(28)
            b.clicked.connect(fn)
            sel_row.addWidget(b)
        layout.addLayout(sel_row)

        # Scroll list
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(8, 8, 8, 8)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.list_container)
        layout.addWidget(self.scroll, 1)

        # Bottom action buttons
        bot = QHBoxLayout()
        bot.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("neutralBtn")
        close_btn.setFixedSize(80, 34)
        close_btn.clicked.connect(self.close)
        bot.addWidget(close_btn)

        imp_btn = QPushButton("填入主界面列表")
        imp_btn.setObjectName("primaryBlueBtn")
        imp_btn.setFixedSize(134, 34)
        imp_btn.clicked.connect(lambda: self._confirm(False))
        bot.addWidget(imp_btn)

        dl_btn = QPushButton("▶ 立即批量下载并转 MP4")
        dl_btn.setObjectName("emeraldCtaBtn")
        dl_btn.setFixedSize(196, 34)
        dl_btn.clicked.connect(lambda: self._confirm(True))
        bot.addWidget(dl_btn)
        layout.addLayout(bot)

        self.setStyleSheet(self._win.build_dialog_stylesheet())

    def _paste_clip(self) -> None:
        txt = QApplication.clipboard().text().strip()
        urls = parse_url_lines(txt)
        if urls:
            self.url_edit.setText(urls[0])
        elif txt:
            self.url_edit.setText(txt.splitlines()[0].strip())

    def _toggle_crawl(self) -> None:
        if self._is_crawling:
            if self._cancel_token:
                self._cancel_token.cancel()
            return

        urls = parse_url_lines(self.url_edit.text())
        if not urls:
            QMessageBox.information(self, "请输入列表页地址", "请先输入有效的 http:// 或 https:// 列表页链接。")
            return

        target = urls[0]
        max_pages = int(self.pages_combo.currentData() or 1)
        self._cancel_token = CancelToken()
        self._is_crawling = True
        self.crawl_btn.setText("■ 停止扫描")
        self.status_lbl.setText("正在抓取并分析页面视频卡片...")

        def _worker() -> None:
            try:
                res = crawl_page_videos(
                    page_url=target,
                    max_pages=max_pages,
                    cancel_token=self._cancel_token,
                    progress_cb=lambda m, c: self.crawlProgress.emit(m, c),
                )
                self.crawlDone.emit(res)
            except DownloadCancelledError:
                self.crawlCancelled.emit()
            except Exception as exc:
                self.crawlError.emit(str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _reset_btn(self) -> None:
        self._is_crawling = False
        self.crawl_btn.setText("🔍 开始嗅探整页")

    def _clear_rows(self) -> None:
        while self.list_layout.count() > 0:
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._checkboxes.clear()
        self._row_widgets.clear()

    def _on_crawl_cancelled(self) -> None:
        self._reset_btn()
        self.status_lbl.setText("已停止整页扫描")

    def _on_crawl_err(self, err: str) -> None:
        self._reset_btn()
        self.status_lbl.setText(f"扫描失败: {err}")

    def _on_crawl_done(self, items: List[CrawledVideoEntry]) -> None:
        self._reset_btn()
        self._clear_rows()
        self._entries = items

        if not items:
            self.status_lbl.setText("未发现视频列表项（若是单个视频播放页，请直接粘贴到主界面下载）")
            self.list_layout.addStretch(1)
            return

        is_dark = self._win.config.settings.theme == "dark"
        row_bg = "#162033" if is_dark else "#F1F5F9"
        row_border = "#243247" if is_dark else "#CBD5E1"

        for idx, entry in enumerate(items):
            row = QFrame()
            row.setStyleSheet(
                f"QFrame {{ background-color: {row_bg}; border: 1px solid {row_border}; border-radius: 8px; }}"
            )
            rlay = QHBoxLayout(row)
            rlay.setContentsMargins(10, 6, 10, 6)
            rlay.setSpacing(8)

            prefix = [f"#{idx + 1:02d}"]
            if entry.source_page > 1:
                prefix.append(f"[第{entry.source_page}页]")
            if entry.duration:
                prefix.append(f"[{entry.duration}]")
            headline = " ".join(prefix) + "  " + entry.title
            if len(headline) > 85:
                headline = headline[:82] + "..."

            cb = QCheckBox(f"{headline}\n{entry.url}")
            cb.setChecked(True)
            cb.setStyleSheet("border: none; background: transparent;")
            cb.stateChanged.connect(self._update_count)
            rlay.addWidget(cb, 1)

            self._checkboxes.append(cb)
            self._row_widgets.append(row)
            self.list_layout.addWidget(row)

        self.list_layout.addStretch(1)
        self._apply_filter()
        self._update_count()

    def _is_visible_match(self, idx: int) -> bool:
        kw = self.filter_edit.text().strip().lower()
        if not kw:
            return True
        e = self._entries[idx]
        return (kw in e.title.lower()) or (kw in e.url.lower())

    def _apply_filter(self) -> None:
        for idx, row in enumerate(self._row_widgets):
            row.setVisible(self._is_visible_match(idx))
        self._update_count()

    def _set_visible_checked(self, state: bool) -> None:
        for idx, cb in enumerate(self._checkboxes):
            if self._is_visible_match(idx):
                cb.setChecked(state)
        self._update_count()

    def _invert_visible(self) -> None:
        for idx, cb in enumerate(self._checkboxes):
            if self._is_visible_match(idx):
                cb.setChecked(not cb.isChecked())
        self._update_count()

    def _update_count(self) -> None:
        sel = sum(1 for cb in self._checkboxes if cb.isChecked())
        self.status_lbl.setText(f"共嗅探到 {len(self._entries)} 个视频  ·  当前已勾选 {sel} 个")

    def _confirm(self, start_now: bool) -> None:
        urls = [e.url for e, cb in zip(self._entries, self._checkboxes) if cb.isChecked()]
        if not urls:
            QMessageBox.information(self, "尚未勾选视频", "请至少勾选一个要下载的视频。")
            return
        self._on_import(urls, start_now)
        self.accept()

    def closeEvent(self, event) -> None:
        if self._cancel_token and self._is_crawling:
            self._cancel_token.cancel()
        super().closeEvent(event)


class AuroraVideoMainWindow(QMainWindow):
    """Main Qt 6 Desktop Application Window."""

    # Cross-thread signals
    uiQueueEvent = Signal(tuple)
    probeFinished = Signal(int, object, str)     # (req_id, ProbeQualitiesResult | None, err_msg)
    gpuListLoaded = Signal(object)               # List[EncodeDevice]
    biliSessionVerified = Signal(object)         # BiliUserInfo | None

    def __init__(self) -> None:
        super().__init__()
        self.config = ConfigManager()
        self.backdrop = WallpaperBackdrop()
        self.backdrop.set_image_path(self.config.settings.bg_image_path)

        self.bili_user: Optional[BiliUserInfo] = BiliUserInfo.from_dict(
            self.config.settings.bili_user
        )

        self._is_running = False
        self._cancel_token: Optional[CancelToken] = None
        self._tasks: List[VideoTask] = []
        self._task_widgets: Dict[int, TaskItemWidget] = {}
        self._done_count = 0
        self._fail_count = 0

        self._quality_options: List[VideoQualityOption] = [
            VideoQualityOption.default_auto_best()
        ]
        self._last_probed_url: str = ""
        self._probe_req_seq = 0
        self._probe_cancel: Optional[CancelToken] = None

        self._encode_devices: List[EncodeDevice] = []
        self._wallpaper_dlg: Optional[WallpaperSettingsDialog] = None
        self._glass_cards: List[GlassCard] = []

        self.setWindowTitle("AURA视频下载器")
        self.resize(1180, 850)
        self.setMinimumSize(1060, 740)
        self._apply_app_icon()

        self.uiQueueEvent.connect(self._handle_worker_event)
        self.probeFinished.connect(self._on_quality_probe_finished)
        self.gpuListLoaded.connect(self._on_gpu_devices_loaded)
        self.biliSessionVerified.connect(self._on_saved_bili_verified)

        # Debounce timer for auto-probing site qualities after pasting/editing URL
        self._url_debounce = QTimer(self)
        self._url_debounce.setSingleShot(True)
        self._url_debounce.setInterval(550)
        self._url_debounce.timeout.connect(self._auto_probe_if_url_changed)

        self._build_ui()
        self._apply_theme_and_glass()
        self._check_ffmpeg_ready()
        self._start_background_startup_probes()

    def _apply_app_icon(self) -> None:
        ico = locate_asset("app_icon.ico") or locate_asset("app_icon.png")
        if ico:
            self.setWindowIcon(QIcon(ico))

    def _get_backdrop_state(self) -> tuple[WallpaperBackdrop, str, int]:
        s = self.config.settings
        return self.backdrop, s.theme, s.card_opacity

    def _make_card(self, radius: int = 14, is_subcard: bool = False) -> GlassCard:
        card = GlassCard(self._get_backdrop_state, radius=radius, is_subcard=is_subcard)
        self._glass_cards.append(card)
        return card

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        s = self.config.settings
        w, h = self.width(), self.height()

        if self.backdrop.has_wallpaper:
            self.backdrop.ensure_rendered(w, h, s.bg_brightness, s.glass_blur)
            if self.backdrop.base_pixmap is not None:
                painter.drawPixmap(0, 0, self.backdrop.base_pixmap)
                return

        bg = QColor("#0A0E17") if s.theme == "dark" else QColor("#EEF2F7")
        painter.fillRect(self.rect(), bg)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.backdrop.has_wallpaper:
            s = self.config.settings
            self.backdrop.ensure_rendered(self.width(), self.height(), s.bg_brightness, s.glass_blur)

    # ==================== UI CONSTRUCTION ====================
    def _build_ui(self) -> None:
        central = QWidget()
        central.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        # 1. Top Brand Hero Card
        hero = self._make_card(radius=14)
        hero_lay = QHBoxLayout(hero)
        hero_lay.setContentsMargins(16, 11, 16, 11)
        hero_lay.setSpacing(12)

        icon_lbl = QLabel()
        png_path = locate_asset("app_icon.png")
        if png_path:
            pix = QPixmap(png_path).scaled(
                44, 44, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            icon_lbl.setPixmap(pix)
        icon_lbl.setFixedSize(46, 46)
        hero_lay.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.hero_title = QLabel("AURA视频下载器")
        self.hero_title.setFont(QFont(FONT_FAMILY, 13, QFont.Weight.Bold))
        self.hero_sub = QLabel(
            "源站真实画质解析 · B站扫码高画质 · H.264 / H.265 多显卡加速 · 整页自动抓取"
        )
        self.hero_sub.setFont(QFont(FONT_FAMILY, 8))
        self.hero_sub.setObjectName("mutedLabel")
        title_col.addWidget(self.hero_title)
        title_col.addWidget(self.hero_sub)
        hero_lay.addLayout(title_col, 1)

        # Bilibili QR Login / Account Button
        self.bili_btn = QPushButton("📺 B站扫码登录")
        self.bili_btn.setObjectName("biliBtn")
        self.bili_btn.setFixedHeight(30)
        self.bili_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bili_btn.clicked.connect(self._open_bilibili_dialog)
        hero_lay.addWidget(self.bili_btn)
        self._refresh_bili_button_ui()

        # Wallpaper & Frosted Glass Button
        self.bg_btn = QPushButton("🖼 背景与毛玻璃")
        self.bg_btn.setObjectName("neutralBtn")
        self.bg_btn.setFixedHeight(30)
        self.bg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bg_btn.clicked.connect(self._open_wallpaper_dialog)
        hero_lay.addWidget(self.bg_btn)

        # FFmpeg & Stats pills
        self.ffmpeg_pill = QLabel("● FFmpeg 检测中")
        self.ffmpeg_pill.setObjectName("emeraldPill")
        self.ffmpeg_pill.setFixedHeight(28)
        hero_lay.addWidget(self.ffmpeg_pill)

        self.stats_pill = QLabel("队列 0 · 成功 0 · 失败 0")
        self.stats_pill.setObjectName("neutralPill")
        self.stats_pill.setFixedHeight(28)
        hero_lay.addWidget(self.stats_pill)

        # Persistent Theme Switch Buttons
        self.dark_theme_btn = QPushButton("深色")
        self.dark_theme_btn.setFixedSize(50, 28)
        self.dark_theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dark_theme_btn.clicked.connect(lambda: self._switch_theme("dark"))

        self.light_theme_btn = QPushButton("浅色")
        self.light_theme_btn.setFixedSize(50, 28)
        self.light_theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.light_theme_btn.clicked.connect(lambda: self._switch_theme("light"))

        theme_box = QHBoxLayout()
        theme_box.setSpacing(4)
        theme_box.addWidget(self.dark_theme_btn)
        theme_box.addWidget(self.light_theme_btn)
        hero_lay.addLayout(theme_box)

        root.addWidget(hero)

        # 2. URL Batch Input Card
        url_card = self._make_card(radius=14)
        url_lay = QVBoxLayout(url_card)
        url_lay.setContentsMargins(16, 10, 16, 12)
        url_lay.setSpacing(7)

        url_hdr = QHBoxLayout()
        url_hdr.setSpacing(8)
        tag = QLabel("URL 嗅探源")
        tag.setObjectName("blueTag")
        url_hdr.addWidget(tag)

        sec_lbl = QLabel("视频链接 / 目标网页地址")
        sec_lbl.setFont(QFont(FONT_FAMILY, 10, QFont.Weight.Bold))
        url_hdr.addWidget(sec_lbl)

        self.probe_hint_lbl = QLabel("")
        self.probe_hint_lbl.setFont(QFont(FONT_FAMILY, 8))
        self.probe_hint_lbl.setObjectName("hintLabel")
        url_hdr.addWidget(self.probe_hint_lbl, 1)

        page_crawl_btn = QPushButton("✦ 整页列表爬取")
        page_crawl_btn.setObjectName("indigoBtn")
        page_crawl_btn.setFixedSize(118, 28)
        page_crawl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        page_crawl_btn.clicked.connect(self._open_page_crawler)
        url_hdr.addWidget(page_crawl_btn)

        paste_btn = QPushButton("粘贴剪贴板")
        paste_btn.setObjectName("primaryBlueBtn")
        paste_btn.setFixedSize(94, 28)
        paste_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        paste_btn.clicked.connect(self._paste_clipboard)
        url_hdr.addWidget(paste_btn)

        clear_btn = QPushButton("清空")
        clear_btn.setObjectName("neutralBtn")
        clear_btn.setFixedSize(58, 28)
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_urls)
        url_hdr.addWidget(clear_btn)
        url_lay.addLayout(url_hdr)

        self.url_edit = QPlainTextEdit()
        self.url_edit.setFixedHeight(84)
        self.url_edit.setPlaceholderText(
            "在此粘贴一个或多个视频链接（每行一条，粘贴后自动解析该网站提供的真实画质选项）..."
        )
        self.url_edit.textChanged.connect(lambda: self._url_debounce.start())
        url_lay.addWidget(self.url_edit)
        root.addWidget(url_card)

        # 3. Settings & Hardware / Codec / Dynamic Quality Controls Card
        ctrl_card = self._make_card(radius=14)
        ctrl_lay = QVBoxLayout(ctrl_card)
        ctrl_lay.setContentsMargins(16, 11, 16, 11)
        ctrl_lay.setSpacing(9)

        # Row A: Output Directory + Primary Start/Stop Buttons
        row_a = QHBoxLayout()
        row_a.setSpacing(8)
        lbl_dir = QLabel("输出目录")
        lbl_dir.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        lbl_dir.setFixedWidth(58)
        row_a.addWidget(lbl_dir)

        self.dir_edit = QLineEdit(self.config.settings.output_dir)
        self.dir_edit.setFixedHeight(34)
        self.dir_edit.editingFinished.connect(
            lambda: self.config.update(output_dir=self.dir_edit.text().strip())
        )
        row_a.addWidget(self.dir_edit, 1)

        browse_btn = QPushButton("浏览目录")
        browse_btn.setObjectName("neutralBtn")
        browse_btn.setFixedSize(84, 34)
        browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_btn.clicked.connect(self._choose_directory)
        row_a.addWidget(browse_btn)

        open_dir_btn = QPushButton("打开文件夹")
        open_dir_btn.setObjectName("neutralBtn")
        open_dir_btn.setFixedSize(92, 34)
        open_dir_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_dir_btn.clicked.connect(self._open_output_dir)
        row_a.addWidget(open_dir_btn)

        row_a.addSpacing(8)

        self.start_btn = QPushButton("▶  开始爬取并转 MP4")
        self.start_btn.setObjectName("emeraldCtaBtn")
        self.start_btn.setFixedSize(176, 36)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self._start_tasks)
        row_a.addWidget(self.start_btn)

        self.cancel_btn = QPushButton("■  停止")
        self.cancel_btn.setObjectName("dangerBtn")
        self.cancel_btn.setFixedSize(82, 36)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self._cancel_tasks)
        row_a.addWidget(self.cancel_btn)
        ctrl_lay.addLayout(row_a)

        # Row B: Dynamic Site Quality + Transcode Mode (H.264 / HEVC H.265) + GPU Selector
        row_b = QHBoxLayout()
        row_b.setSpacing(8)

        lbl_q = QLabel("源站画质")
        lbl_q.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        lbl_q.setFixedWidth(58)
        row_b.addWidget(lbl_q)

        self.quality_combo = QComboBox()
        self.quality_combo.setFixedHeight(33)
        self.quality_combo.setMinimumWidth(285)
        self.quality_combo.view().setMinimumWidth(390)
        self.quality_combo.addItem(self._quality_options[0].label)
        row_b.addWidget(self.quality_combo, 4)

        self.probe_btn = QPushButton("🔄 解析画质")
        self.probe_btn.setObjectName("neutralBtn")
        self.probe_btn.setFixedSize(88, 33)
        self.probe_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.probe_btn.clicked.connect(lambda: self._trigger_quality_probe(force=True))
        row_b.addWidget(self.probe_btn)

        row_b.addSpacing(8)

        lbl_m = QLabel("转码模式")
        lbl_m.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        row_b.addWidget(lbl_m)

        self.mode_combo = QComboBox()
        self.mode_combo.setFixedHeight(33)
        self.mode_combo.setMinimumWidth(220)
        self.mode_combo.view().setMinimumWidth(430)
        saved_mode = ConvertMode(self.config.settings.convert_mode).value
        selected_mode_idx = 0
        for idx, cm in enumerate(ConvertMode):
            self.mode_combo.addItem(cm.label, cm.value)
            self.mode_combo.setItemData(idx, cm.label, Qt.ItemDataRole.ToolTipRole)
            if cm.value == saved_mode:
                selected_mode_idx = idx
        self.mode_combo.setCurrentIndex(selected_mode_idx)
        self.mode_combo.setToolTip(self.mode_combo.currentText())
        self.mode_combo.currentIndexChanged.connect(
            lambda: (
                self.mode_combo.setToolTip(self.mode_combo.currentText()),
                self.config.update(convert_mode=str(self.mode_combo.currentData())),
            )
        )
        row_b.addWidget(self.mode_combo, 3)

        row_b.addSpacing(8)

        lbl_g = QLabel("转码显卡")
        lbl_g.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        row_b.addWidget(lbl_g)

        self.gpu_combo = QComboBox()
        self.gpu_combo.setFixedHeight(33)
        self.gpu_combo.setMinimumWidth(210)
        self.gpu_combo.addItem("正在检测可用显卡编码器...", self.config.settings.gpu_device)
        self.gpu_combo.currentIndexChanged.connect(self._on_gpu_selection_changed)
        row_b.addWidget(self.gpu_combo, 3)

        ctrl_lay.addLayout(row_b)
        root.addWidget(ctrl_card)

        # 4. Twin Stage Live Progress Monitor Card
        mon_card = self._make_card(radius=14)
        mon_lay = QVBoxLayout(mon_card)
        mon_lay.setContentsMargins(16, 10, 16, 12)
        mon_lay.setSpacing(8)

        mon_hdr = QHBoxLayout()
        self.queue_badge = QLabel("● 当前状态：空闲待命")
        self.queue_badge.setFont(QFont(FONT_FAMILY, 10, QFont.Weight.Bold))
        self.queue_badge.setStyleSheet("color: #3B82F6;")
        mon_hdr.addWidget(self.queue_badge)

        self.current_title_lbl = QLabel("粘贴链接自动获取画质，点击“开始爬取并转 MP4”启动流水线")
        self.current_title_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.current_title_lbl.setFont(QFont(FONT_FAMILY, 9))
        self.current_title_lbl.setObjectName("mutedLabel")
        mon_hdr.addWidget(self.current_title_lbl, 1)
        mon_lay.addLayout(mon_hdr)

        stages_row = QHBoxLayout()
        stages_row.setSpacing(12)

        # Stage 01 Card
        self.dl_stage_card = self._make_card(radius=12, is_subcard=True)
        dl_lay = QVBoxLayout(self.dl_stage_card)
        dl_lay.setContentsMargins(14, 10, 14, 10)
        dl_lay.setSpacing(5)

        dl_top = QHBoxLayout()
        dl_t = QLabel("阶段 01  ·  视频爬取与高速分片下载")
        dl_t.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        self.dl_pct_lbl = QLabel("0.0%")
        self.dl_pct_lbl.setFont(QFont(FONT_FAMILY, 15, QFont.Weight.Bold))
        self.dl_pct_lbl.setStyleSheet("color: #3B82F6;")
        dl_top.addWidget(dl_t)
        dl_top.addStretch(1)
        dl_top.addWidget(self.dl_pct_lbl)
        dl_lay.addLayout(dl_top)

        self.dl_bar = QProgressBar()
        self.dl_bar.setObjectName("blueBar")
        self.dl_bar.setRange(0, 1000)
        self.dl_bar.setValue(0)
        self.dl_bar.setTextVisible(False)
        self.dl_bar.setFixedHeight(9)
        dl_lay.addWidget(self.dl_bar)

        self.dl_stats_lbl = QLabel("等待开始  ·  实时监控分片、已下载体积、网速与剩余时间")
        self.dl_stats_lbl.setFont(QFont(FONT_FAMILY, 8))
        self.dl_stats_lbl.setObjectName("mutedLabel")
        dl_lay.addWidget(self.dl_stats_lbl)
        stages_row.addWidget(self.dl_stage_card, 1)

        # Stage 02 Card
        self.cv_stage_card = self._make_card(radius=12, is_subcard=True)
        cv_lay = QVBoxLayout(self.cv_stage_card)
        cv_lay.setContentsMargins(14, 10, 14, 10)
        cv_lay.setSpacing(5)

        cv_top = QHBoxLayout()
        cv_t = QLabel("阶段 02  ·  自动封装转换 MP4 (H.264 / H.265)")
        cv_t.setFont(QFont(FONT_FAMILY, 9, QFont.Weight.Bold))
        self.cv_pct_lbl = QLabel("0.0%")
        self.cv_pct_lbl.setFont(QFont(FONT_FAMILY, 15, QFont.Weight.Bold))
        self.cv_pct_lbl.setStyleSheet("color: #10B981;")
        cv_top.addWidget(cv_t)
        cv_top.addStretch(1)
        cv_top.addWidget(self.cv_pct_lbl)
        cv_lay.addLayout(cv_top)

        self.cv_bar = QProgressBar()
        self.cv_bar.setObjectName("emeraldBar")
        self.cv_bar.setRange(0, 1000)
        self.cv_bar.setValue(0)
        self.cv_bar.setTextVisible(False)
        self.cv_bar.setFixedHeight(9)
        cv_lay.addWidget(self.cv_bar)

        self.cv_stats_lbl = QLabel("下载完成后自动触发  ·  支持独显 NVENC / 核显 QSV 硬件编码加速")
        self.cv_stats_lbl.setFont(QFont(FONT_FAMILY, 8))
        self.cv_stats_lbl.setObjectName("mutedLabel")
        cv_lay.addWidget(self.cv_stats_lbl)
        stages_row.addWidget(self.cv_stage_card, 1)

        mon_lay.addLayout(stages_row)
        root.addWidget(mon_card)

        # 5. Bottom Workspace: Left Queue Cards + Right Terminal Log
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(12)

        # Left: Task Queue
        q_card = self._make_card(radius=14)
        q_lay = QVBoxLayout(q_card)
        q_lay.setContentsMargins(14, 10, 14, 12)
        q_lay.setSpacing(8)

        q_hdr = QHBoxLayout()
        q_title = QLabel("批量任务队列")
        q_title.setFont(QFont(FONT_FAMILY, 10, QFont.Weight.Bold))
        self.q_count_lbl = QLabel("0 项任务")
        self.q_count_lbl.setFont(QFont(FONT_FAMILY, 8))
        self.q_count_lbl.setObjectName("mutedLabel")
        q_hdr.addWidget(q_title)
        q_hdr.addStretch(1)
        q_hdr.addWidget(self.q_count_lbl)
        q_lay.addLayout(q_hdr)

        self.task_scroll = QScrollArea()
        self.task_scroll.setWidgetResizable(True)
        self.task_scroll.setObjectName("transparentScroll")
        self.task_container = QWidget()
        self.task_container.setObjectName("transparentContainer")
        self.task_vbox = QVBoxLayout(self.task_container)
        self.task_vbox.setContentsMargins(4, 4, 4, 4)
        self.task_vbox.setSpacing(6)
        self.task_scroll.setWidget(self.task_container)
        q_lay.addWidget(self.task_scroll, 1)
        self._render_empty_queue_hint()
        bottom_row.addWidget(q_card, 5)

        # Right: Live Terminal Console
        log_card = self._make_card(radius=14)
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(14, 10, 14, 12)
        log_lay.setSpacing(8)

        log_hdr = QHBoxLayout()
        log_title = QLabel("实时嗅探与转码终端")
        log_title.setFont(QFont(FONT_FAMILY, 10, QFont.Weight.Bold))
        log_hdr.addWidget(log_title)
        log_hdr.addStretch(1)

        copy_log_btn = QPushButton("复制日志")
        copy_log_btn.setObjectName("neutralBtn")
        copy_log_btn.setFixedSize(70, 24)
        copy_log_btn.clicked.connect(self._copy_logs)
        log_hdr.addWidget(copy_log_btn)

        clr_log_btn = QPushButton("清空")
        clr_log_btn.setObjectName("neutralBtn")
        clr_log_btn.setFixedSize(52, 24)
        clr_log_btn.clicked.connect(lambda: self.log_box.clear())
        log_hdr.addWidget(clr_log_btn)
        log_lay.addLayout(log_hdr)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setObjectName("terminalBox")
        self.log_box.setFont(QFont(FONT_FAMILY, 9))
        log_lay.addWidget(self.log_box, 1)
        bottom_row.addWidget(log_card, 6)

        root.addLayout(bottom_row, 1)

    # ==================== THEME & FROSTED GLASS STYLING ====================
    def _switch_theme(self, mode: str) -> None:
        if mode not in ("dark", "light"):
            return
        self.config.update(theme=mode)
        self._apply_theme_and_glass()
        if self._wallpaper_dlg and self._wallpaper_dlg.isVisible():
            self._wallpaper_dlg.apply_dialog_theme()

    def apply_wallpaper_settings(
        self, image_path: str, brightness: int, card_opacity: int, glass_blur: int
    ) -> None:
        self.config.update(
            bg_image_path=image_path,
            bg_brightness=brightness,
            card_opacity=card_opacity,
            glass_blur=glass_blur,
        )
        self.backdrop.set_image_path(image_path)
        if self.backdrop.has_wallpaper:
            self.backdrop.ensure_rendered(self.width(), self.height(), brightness, glass_blur)
        self._apply_theme_and_glass()

    def _apply_theme_and_glass(self) -> None:
        s = self.config.settings
        is_dark = s.theme == "dark"
        has_wp = self.backdrop.has_wallpaper

        text_pri = "#F8FAFC" if is_dark else "#0F172A"
        text_sec = "#94A3B8" if is_dark else "#475569"
        inset_alpha = min(235, int(255 * (s.card_opacity / 100.0)) + 20) if has_wp else 255
        inset_bg = (
            f"rgba(11, 16, 27, {inset_alpha})"
            if is_dark
            else f"rgba(248, 250, 252, {inset_alpha})"
        )
        inset_border = (
            "rgba(255, 255, 255, 45)"
            if (is_dark and has_wp)
            else ("#243247" if is_dark else "#CBD5E1")
        )
        btn_bg = "rgba(30, 41, 59, 200)" if is_dark else "rgba(226, 232, 240, 215)"
        btn_hover = "#2C3B54" if is_dark else "#CBD5E1"
        btn_text = "#E2E8F0" if is_dark else "#1E293B"
        combo_popup_bg = "#111827" if is_dark else "#FFFFFF"

        qss = f"""
        QWidget {{
            font-family: "{FONT_FAMILY}";
            color: {text_pri};
        }}
        QLabel {{
            background: transparent;
            border: none;
        }}
        QLabel#mutedLabel {{
            color: {text_sec};
        }}
        QLabel#hintLabel {{
            color: #F59E0B;
        }}
        QLabel#blueTag {{
            background-color: rgba(59, 130, 246, 38);
            color: #3B82F6;
            border-radius: 5px;
            padding: 2px 7px;
            font-size: 10px;
            font-weight: bold;
        }}
        QLabel#emeraldPill {{
            background-color: rgba(16, 185, 129, 32);
            color: #10B981;
            border: 1px solid rgba(16, 185, 129, 90);
            border-radius: 14px;
            padding: 0px 10px;
            font-size: 11px;
            font-weight: bold;
        }}
        QLabel#neutralPill {{
            background-color: {btn_bg};
            color: {text_sec};
            border: 1px solid {inset_border};
            border-radius: 14px;
            padding: 0px 10px;
            font-size: 11px;
        }}
        QPlainTextEdit, QLineEdit {{
            background-color: {inset_bg};
            color: {text_pri};
            border: 1px solid {inset_border};
            border-radius: 9px;
            padding: 6px 10px;
            selection-background-color: #3B82F6;
        }}
        QPlainTextEdit#terminalBox {{
            font-size: 11px;
        }}
        QComboBox {{
            background-color: {inset_bg};
            color: {text_pri};
            border: 1px solid {inset_border};
            border-radius: 8px;
            padding: 4px 10px;
        }}
        QComboBox::drop-down {{
            border: none;
            width: 24px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {combo_popup_bg};
            color: {text_pri};
            border: 1px solid {inset_border};
            selection-background-color: #2563EB;
            selection-color: #FFFFFF;
            padding: 4px;
        }}
        QPushButton#neutralBtn {{
            background-color: {btn_bg};
            color: {btn_text};
            border: 1px solid {inset_border};
            border-radius: 8px;
            padding: 0px 10px;
            font-weight: 600;
        }}
        QPushButton#neutralBtn:hover {{
            background-color: {btn_hover};
        }}
        QPushButton#primaryBlueBtn {{
            background-color: #2563EB;
            color: #FFFFFF;
            border: none;
            border-radius: 8px;
            padding: 0px 10px;
            font-weight: bold;
        }}
        QPushButton#primaryBlueBtn:hover {{
            background-color: #1D4ED8;
        }}
        QPushButton#indigoBtn {{
            background-color: #6366F1;
            color: #FFFFFF;
            border: none;
            border-radius: 8px;
            padding: 0px 10px;
            font-weight: bold;
        }}
        QPushButton#indigoBtn:hover {{
            background-color: #4F46E5;
        }}
        QPushButton#biliBtn {{
            background-color: #FB7299;
            color: #FFFFFF;
            border: none;
            border-radius: 15px;
            padding: 0px 12px;
            font-weight: bold;
        }}
        QPushButton#biliBtn:hover {{
            background-color: #E45A84;
        }}
        QPushButton#emeraldCtaBtn {{
            background-color: #10B981;
            color: #FFFFFF;
            border: none;
            border-radius: 9px;
            font-size: 13px;
            font-weight: bold;
        }}
        QPushButton#emeraldCtaBtn:hover {{
            background-color: #059669;
        }}
        QPushButton#emeraldCtaBtn:disabled {{
            background-color: {btn_bg};
            color: {text_sec};
        }}
        QPushButton#emeraldSmallBtn {{
            background-color: #10B981;
            color: #FFFFFF;
            border: none;
            border-radius: 6px;
            font-size: 11px;
            font-weight: bold;
        }}
        QPushButton#emeraldSmallBtn:hover {{
            background-color: #059669;
        }}
        QPushButton#dangerBtn {{
            background-color: #EF4444;
            color: #FFFFFF;
            border: none;
            border-radius: 9px;
            font-weight: bold;
        }}
        QPushButton#dangerBtn:hover {{
            background-color: #DC2626;
        }}
        QPushButton#dangerBtn:disabled {{
            background-color: {btn_bg};
            color: {text_sec};
        }}
        QProgressBar#blueBar, QProgressBar#emeraldBar {{
            background-color: {inset_bg};
            border: none;
            border-radius: 4px;
        }}
        QProgressBar#blueBar::chunk {{
            background-color: #3B82F6;
            border-radius: 4px;
        }}
        QProgressBar#emeraldBar::chunk {{
            background-color: #10B981;
            border-radius: 4px;
        }}
        QScrollArea#transparentScroll {{
            background-color: {inset_bg};
            border: 1px solid {inset_border};
            border-radius: 9px;
        }}
        QWidget#transparentContainer {{
            background: transparent;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: rgba(148, 163, 184, 95);
            border-radius: 4px;
            min-height: 24px;
        }}
        """
        self.setStyleSheet(qss)

        # Style active vs inactive theme toggle pill
        active_css = (
            "background-color: #2563EB; color: #FFFFFF; border: none; border-radius: 14px; font-weight: bold;"
        )
        inactive_css = (
            f"background-color: {btn_bg}; color: {btn_text}; border: 1px solid {inset_border}; border-radius: 14px;"
        )
        self.dark_theme_btn.setStyleSheet(active_css if is_dark else inactive_css)
        self.light_theme_btn.setStyleSheet(inactive_css if is_dark else active_css)

        for tw in self._task_widgets.values():
            tw.apply_style()
        for card in self._glass_cards:
            card.update()
        self.update()

    def build_dialog_stylesheet(self) -> str:
        is_dark = self.config.settings.theme == "dark"
        bg = "#0F172A" if is_dark else "#F8FAFC"
        fg = "#F8FAFC" if is_dark else "#0F172A"
        inset = "#1E293B" if is_dark else "#FFFFFF"
        border = "#334155" if is_dark else "#CBD5E1"
        return (
            self.styleSheet()
            + f"\nQDialog {{ background-color: {bg}; color: {fg}; }}"
            + f"\nQScrollArea {{ background-color: {inset}; border: 1px solid {border}; border-radius: 8px; }}"
        )

    # ==================== STARTUP PROBES & BILIBILI AUTH ====================
    def _check_ffmpeg_ready(self) -> None:
        try:
            ff = locate_ffmpeg()
            self.ffmpeg_pill.setText("● 内置 FFmpeg 就绪")
            self._append_log(f"系统初始化就绪，已加载内置 FFmpeg: {ff}")
            self._append_log(f"用户数据目录: {get_config_dir()}")
        except Exception as exc:
            self.ffmpeg_pill.setText("● FFmpeg 未就绪")
            self._append_log(f"[警告] {exc}")

    def _start_background_startup_probes(self) -> None:
        # 1. Probe available GPUs (NVENC / AMF / QSV / CPU)
        def _gpu_worker() -> None:
            devs = list_available_encode_devices()
            self.gpuListLoaded.emit(devs)

        threading.Thread(target=_gpu_worker, daemon=True).start()

        # 2. Verify saved Bilibili login cookie session if present
        def _bili_worker() -> None:
            verified = verify_saved_bilibili_session()
            self.biliSessionVerified.emit(verified)

        threading.Thread(target=_bili_worker, daemon=True).start()

    def _on_gpu_devices_loaded(self, devices: List[EncodeDevice]) -> None:
        self._encode_devices = devices
        saved_id = self.config.settings.gpu_device
        self.gpu_combo.blockSignals(True)
        self.gpu_combo.clear()
        sel_idx = 0
        for idx, dev in enumerate(devices):
            self.gpu_combo.addItem(dev.display_name, dev.device_id)
            if dev.device_id == saved_id:
                sel_idx = idx
        self.gpu_combo.setCurrentIndex(sel_idx)
        self.gpu_combo.blockSignals(False)
        chosen = devices[sel_idx]
        self._append_log(f"[硬件加速] 已就绪转码设备: {chosen.display_name}")

    def _on_gpu_selection_changed(self) -> None:
        dev_id = str(self.gpu_combo.currentData() or "auto")
        self.config.update(gpu_device=dev_id)

    def _on_saved_bili_verified(self, user: Optional[BiliUserInfo]) -> None:
        if user is not None:
            self.bili_user = user
            self.config.update(bili_user=user.to_dict())
            self._refresh_bili_button_ui()
            self._append_log(f"[B站登录] 已自动恢复登录账号: {user.uname} [{user.vip_label}]")
        elif self.bili_user is not None:
            # Cookie expired or cleared
            self.bili_user = None
            self.config.update(bili_user=None)
            self._refresh_bili_button_ui()

    def on_bilibili_login_changed(self, user: Optional[BiliUserInfo]) -> None:
        self.bili_user = user
        self.config.update(bili_user=user.to_dict() if user else None)
        self._refresh_bili_button_ui()
        if user:
            self._append_log(f"[B站登录] 扫码登录成功: {user.uname} [{user.vip_label}]，高画质权限已激活！")
        else:
            self._append_log("[B站登录] 已退出 B 站账号。")
        # Automatically re-probe current URL so newly unlocked 4K / 1080P60 options show up immediately
        urls = parse_url_lines(self.url_edit.toPlainText())
        if urls:
            self._trigger_quality_probe(force=True)

    def _refresh_bili_button_ui(self) -> None:
        if self.bili_user:
            vip_tag = f" · {self.bili_user.vip_label}" if self.bili_user.vip_label else ""
            name = self.bili_user.uname
            if len(name) > 10:
                name = name[:9] + "…"
            self.bili_btn.setText(f" {name}{vip_tag}")
            if self.bili_user.avatar_path and os.path.isfile(self.bili_user.avatar_path):
                self.bili_btn.setIcon(QIcon(self.bili_user.avatar_path))
                self.bili_btn.setIconSize(QSize(20, 20))
        else:
            self.bili_btn.setIcon(QIcon())
            self.bili_btn.setText("📺 B站扫码登录")

    def _open_bilibili_dialog(self) -> None:
        dlg = BilibiliQrLoginDialog(self)
        dlg.exec()

    def _open_wallpaper_dialog(self) -> None:
        if self._wallpaper_dlg is not None and self._wallpaper_dlg.isVisible():
            self._wallpaper_dlg.raise_()
            self._wallpaper_dlg.activateWindow()
            return
        self._wallpaper_dlg = WallpaperSettingsDialog(self)
        self._wallpaper_dlg.show()

    # ==================== DYNAMIC SITE QUALITY PROBING ====================
    def _auto_probe_if_url_changed(self) -> None:
        urls = parse_url_lines(self.url_edit.toPlainText())
        if not urls:
            self._last_probed_url = ""
            self.probe_hint_lbl.setText("")
            return
        if urls[0] != self._last_probed_url:
            self._trigger_quality_probe(force=False)

    def _trigger_quality_probe(self, force: bool = False) -> None:
        urls = parse_url_lines(self.url_edit.toPlainText())
        if not urls:
            if force:
                QMessageBox.information(self, "请先粘贴链接", "请先在输入框中粘贴视频网址后再点击解析画质。")
            return

        target_url = urls[0]
        if not force and target_url == self._last_probed_url:
            return

        if self._probe_cancel:
            self._probe_cancel.cancel()
        token = CancelToken()
        self._probe_cancel = token
        self._probe_req_seq += 1
        req_id = self._probe_req_seq
        self._last_probed_url = target_url

        self.probe_btn.setEnabled(False)
        self.probe_btn.setText("解析中...")
        self.probe_hint_lbl.setText("⏳ 正在解析该网站提供的可用画质...")

        def _worker() -> None:
            try:
                res = probe_url_qualities(target_url, cancel_token=token)
                self.probeFinished.emit(req_id, res, "")
            except DownloadCancelledError:
                pass
            except Exception as exc:
                self.probeFinished.emit(req_id, None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_quality_probe_finished(
        self, req_id: int, res_obj: Optional[ProbeQualitiesResult], err: str
    ) -> None:
        if req_id != self._probe_req_seq:
            return
        self.probe_btn.setEnabled(True)
        self.probe_btn.setText("🔄 解析画质")

        if err or res_obj is None or not res_obj.options:
            self._quality_options = [VideoQualityOption.default_auto_best()]
            self.quality_combo.clear()
            self.quality_combo.addItem(self._quality_options[0].label)
            short_e = (err.splitlines()[0][:45] + "...") if err else "将自动按最高画质下载"
            self.probe_hint_lbl.setText(f"画质预解析未命中 ({short_e})，下载时自动取最高画质")
            return

        self._quality_options = res_obj.options
        self.quality_combo.clear()
        for opt in self._quality_options:
            self.quality_combo.addItem(opt.label)
        for idx, opt in enumerate(self._quality_options):
            self.quality_combo.setItemData(idx, opt.label, Qt.ItemDataRole.ToolTipRole)
        self.quality_combo.setCurrentIndex(0)
        self.quality_combo.setToolTip(self._quality_options[0].label)

        if res_obj.hint:
            self.probe_hint_lbl.setText(f"💡 {res_obj.hint}")
        else:
            short_t = res_obj.title if len(res_obj.title) <= 28 else (res_obj.title[:25] + "...")
            self.probe_hint_lbl.setText(
                f"✓ 已获取《{short_t}》共 {len(res_obj.options)} 个源站画质档位"
            )
        self._append_log(
            f"[画质解析] 《{res_obj.title}》({res_obj.site_name}) 提供 {len(res_obj.options)} 种画质，最高: {res_obj.options[0].label}"
        )

    # ==================== WHOLE-PAGE CRAWLER & CLIPBOARD ====================
    def _open_page_crawler(self) -> None:
        urls = parse_url_lines(self.url_edit.toPlainText())
        prefill = urls[0] if urls else ""
        if not prefill:
            clip_urls = parse_url_lines(QApplication.clipboard().text())
            if clip_urls:
                prefill = clip_urls[0]
        dlg = QtPageCrawlerDialog(self, prefill, self._receive_crawled_urls)
        dlg.exec()

    def _receive_crawled_urls(self, urls: List[str], start_immediately: bool) -> None:
        if not urls:
            return
        if start_immediately and not self._is_running:
            self.url_edit.setPlainText("\n".join(urls) + "\n")
            self._append_log(f"[整页爬虫] 已导入 {len(urls)} 个视频并立即启动批量队列。")
            self._start_tasks()
        else:
            existing = parse_url_lines(self.url_edit.toPlainText())
            merged = list(existing)
            seen = set(existing)
            for u in urls:
                if u not in seen:
                    seen.add(u)
                    merged.append(u)
            self.url_edit.setPlainText("\n".join(merged) + "\n")
            self._append_log(f"[整页爬虫] 已填入 {len(urls)} 个视频链接。")
            self._trigger_quality_probe(force=False)

    def _paste_clipboard(self) -> None:
        clip = QApplication.clipboard().text().strip()
        if not clip:
            return
        cur = self.url_edit.toPlainText().strip()
        self.url_edit.setPlainText(f"{cur}\n{clip}\n" if cur else f"{clip}\n")
        self._trigger_quality_probe(force=False)

    def _clear_urls(self) -> None:
        self.url_edit.clear()
        self._last_probed_url = ""
        self.probe_hint_lbl.setText("")
        self._quality_options = [VideoQualityOption.default_auto_best()]
        self.quality_combo.clear()
        self.quality_combo.addItem(self._quality_options[0].label)

    def _choose_directory(self) -> None:
        init = self.dir_edit.text().strip() or os.path.expanduser("~")
        chosen = QFileDialog.getExistingDirectory(self, "选择 MP4 视频保存文件夹", init)
        if chosen:
            norm = os.path.normpath(chosen)
            self.dir_edit.setText(norm)
            self.config.update(output_dir=norm)

    def _open_output_dir(self) -> None:
        p = self.dir_edit.text().strip()
        if p:
            os.makedirs(p, exist_ok=True)
            if os.name == "nt":
                os.startfile(p)

    def _reveal_file_in_explorer(self, filepath: str) -> None:
        if not filepath or not os.path.exists(filepath):
            QMessageBox.warning(self, "文件不存在", f"未找到该文件:\n{filepath}")
            return
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(filepath)])

    def _copy_logs(self) -> None:
        txt = self.log_box.toPlainText().strip()
        if txt:
            QApplication.clipboard().setText(txt)
            self._append_log("已将当前日志复制到剪贴板。")

    def _append_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_box.appendPlainText(f"[{ts}] {msg}")

    # ==================== QUEUE EXECUTION & LIVE PROGRESS ====================
    def _clear_task_vbox(self) -> None:
        while self.task_vbox.count() > 0:
            it = self.task_vbox.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._task_widgets.clear()

    def _render_empty_queue_hint(self) -> None:
        self._clear_task_vbox()
        lbl = QLabel("暂无待处理任务\n\n粘贴视频链接后点击上方「开始爬取并转 MP4」\n各任务下载与显卡转码进度将在此逐条实时更新")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setObjectName("mutedLabel")
        self.task_vbox.addStretch(1)
        self.task_vbox.addWidget(lbl)
        self.task_vbox.addStretch(1)

    def _update_counters(self) -> None:
        total = len(self._tasks)
        self.stats_pill.setText(f"队列 {total} · 成功 {self._done_count} · 失败 {self._fail_count}")
        self.q_count_lbl.setText(f"{total} 项任务")

    def _start_tasks(self) -> None:
        if self._is_running:
            return
        urls = parse_url_lines(self.url_edit.toPlainText())
        if not urls:
            QMessageBox.information(self, "请输入视频链接", "请先粘贴至少一条 http:// 或 https:// 视频链接。")
            return

        out_dir = self.dir_edit.text().strip()
        if not out_dir:
            QMessageBox.warning(self, "请选择输出目录", "请先设置有效的保存目录。")
            return
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as exc:
            QMessageBox.critical(self, "输出目录无效", f"无法创建目录:\n{exc}")
            return

        self.config.update(output_dir=out_dir)

        q_idx = max(0, min(self.quality_combo.currentIndex(), len(self._quality_options) - 1))
        chosen_quality = self._quality_options[q_idx]

        mode_val = str(self.mode_combo.currentData() or ConvertMode.SMART.value)
        chosen_mode = ConvertMode(mode_val)
        chosen_gpu = str(self.gpu_combo.currentData() or "auto")

        self._tasks = [VideoTask(index=i, url=u) for i, u in enumerate(urls)]
        self._done_count = 0
        self._fail_count = 0
        self._update_counters()

        self._clear_task_vbox()
        for t in self._tasks:
            w = TaskItemWidget(
                t.index,
                t.url,
                lambda: self.config.settings.theme,
                self._reveal_file_in_explorer,
            )
            self._task_widgets[t.index] = w
            self.task_vbox.addWidget(w)
        self.task_vbox.addStretch(1)

        self.dl_bar.setValue(0)
        self.cv_bar.setValue(0)
        self.dl_pct_lbl.setText("0.0%")
        self.cv_pct_lbl.setText("0.0%")

        self._cancel_token = CancelToken()
        self._is_running = True
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)

        self._append_log(
            f"========== 启动队列（共 {len(urls)} 项 | 画质: {chosen_quality.label} | 模式: {chosen_mode.value} | 设备: {chosen_gpu}） =========="
        )

        threading.Thread(
            target=self._queue_worker,
            args=(list(self._tasks), out_dir, chosen_quality, chosen_mode, chosen_gpu, self._cancel_token),
            daemon=True,
        ).start()

    def _cancel_tasks(self) -> None:
        if self._cancel_token and self._is_running:
            self._append_log("正在请求停止当前下载与转码任务...")
            self.cancel_btn.setEnabled(False)
            self._cancel_token.cancel()

    def _queue_worker(
        self,
        tasks: List[VideoTask],
        out_dir: str,
        quality: VideoQualityOption,
        convert_mode: ConvertMode,
        gpu_device: str,
        cancel_token: CancelToken,
    ) -> None:
        total = len(tasks)
        ok = 0
        fail = 0

        for task in tasks:
            if cancel_token.is_cancelled:
                self.uiQueueEvent.emit(("task_cancelled", task.index))
                continue

            self.uiQueueEvent.emit(("task_start", task.index, total, task.url))

            try:
                mp4_path, clean_title = download_and_convert_video(
                    url=task.url,
                    output_dir=out_dir,
                    quality=quality,
                    convert_mode=convert_mode,
                    cancel_token=cancel_token,
                    gpu_device=gpu_device,
                    stage_cb=lambda st, ti, i=task.index: self.uiQueueEvent.emit(("stage", i, total, st, ti)),
                    download_cb=lambda p, i=task.index: self.uiQueueEvent.emit(("dl_prog", i, p)),
                    convert_cb=lambda p, i=task.index: self.uiQueueEvent.emit(("cv_prog", i, p)),
                    log_cb=lambda m: self.uiQueueEvent.emit(("log", m)),
                )
                ok += 1
                self.uiQueueEvent.emit(("task_done", task.index, clean_title, mp4_path))
            except DownloadCancelledError:
                self.uiQueueEvent.emit(("task_cancelled", task.index))
            except Exception as exc:
                fail += 1
                self.uiQueueEvent.emit(("task_error", task.index, str(exc)))

        self.uiQueueEvent.emit(("queue_finished", total, ok, fail, cancel_token.is_cancelled))

    def _set_active_stage_glow(self, stage: Optional[TaskStage]) -> None:
        if stage in (TaskStage.SNIFFING, TaskStage.DOWNLOADING):
            self.dl_stage_card.set_highlight_color("#3B82F6")
            self.cv_stage_card.set_highlight_color(None)
        elif stage == TaskStage.CONVERTING:
            self.dl_stage_card.set_highlight_color(None)
            self.cv_stage_card.set_highlight_color("#10B981")
        else:
            self.dl_stage_card.set_highlight_color(None)
            self.cv_stage_card.set_highlight_color(None)

    def _handle_worker_event(self, ev: tuple) -> None:
        kind = ev[0]
        if kind == "log":
            self._append_log(ev[1])

        elif kind == "task_start":
            _, idx, total, url = ev
            self.dl_bar.setValue(0)
            self.cv_bar.setValue(0)
            self.dl_pct_lbl.setText("0.0%")
            self.cv_pct_lbl.setText("0.0%")
            self.dl_stats_lbl.setText("正在连接并解析目标视频流...")
            self.cv_stats_lbl.setText("等待阶段 01 下载完成...")
            self._set_active_stage_glow(TaskStage.SNIFFING)
            self.queue_badge.setText(f"● 执行中 ({idx + 1}/{total})：正在解析网页")
            self.queue_badge.setStyleSheet("color: #3B82F6;")
            self.current_title_lbl.setText(url if len(url) <= 68 else (url[:65] + "..."))
            tw = self._task_widgets.get(idx)
            if tw:
                tw.set_strip_and_status("#3B82F6", "解析中...")

        elif kind == "stage":
            _, idx, total, stage, title = ev
            self._set_active_stage_glow(stage)
            col = "#10B981" if stage == TaskStage.CONVERTING else "#3B82F6"
            self.queue_badge.setText(f"● 执行中 ({idx + 1}/{total})：{stage.value}")
            self.queue_badge.setStyleSheet(f"color: {col};")
            if title:
                self.current_title_lbl.setText(title if len(title) <= 62 else (title[:59] + "..."))
                tw = self._task_widgets.get(idx)
                if tw:
                    short_t = title if len(title) <= 38 else (title[:35] + "...")
                    tw.title_lbl.setText(f"#{idx + 1:02d}  {short_t}")
            tw = self._task_widgets.get(idx)
            if tw:
                tw.set_strip_and_status("#F59E0B" if stage == TaskStage.CONVERTING else "#3B82F6", stage.value)

        elif kind == "dl_prog":
            _, idx, prog = ev
            pct = max(0.0, min(100.0, prog.percent))
            self.dl_bar.setValue(int(round(pct * 10)))
            self.dl_pct_lbl.setText(f"{pct:.1f}%")
            parts: List[str] = []
            if prog.total_bytes:
                parts.append(f"{format_bytes(prog.downloaded_bytes)} / {format_bytes(prog.total_bytes)}")
            elif prog.downloaded_bytes > 0:
                parts.append(f"已下载 {format_bytes(prog.downloaded_bytes)}")
            if prog.speed_bps:
                parts.append(format_speed(prog.speed_bps))
            if prog.eta_seconds is not None and pct < 100.0:
                parts.append(f"剩余 {format_duration(prog.eta_seconds)}")
            if prog.detail:
                parts.append(prog.detail)
            self.dl_stats_lbl.setText("  ·  ".join(parts) or "正在高速下载...")
            tw = self._task_widgets.get(idx)
            if tw:
                tw.set_strip_and_status("#3B82F6", f"下载 {pct:.1f}%")

        elif kind == "cv_prog":
            _, idx, prog = ev
            pct = max(0.0, min(100.0, prog.percent))
            self.cv_bar.setValue(int(round(pct * 10)))
            self.cv_pct_lbl.setText(f"{pct:.1f}%")
            parts = []
            if prog.total_seconds and prog.total_seconds > 0:
                parts.append(f"{format_duration(prog.processed_seconds)} / {format_duration(prog.total_seconds)}")
            elif prog.processed_seconds > 0:
                parts.append(f"已处理 {format_duration(prog.processed_seconds)}")
            if prog.speed_text:
                parts.append(f"倍速 {prog.speed_text}")
            if prog.detail:
                parts.append(prog.detail)
            self.cv_stats_lbl.setText("  ·  ".join(parts) or "正在转换为 MP4...")
            tw = self._task_widgets.get(idx)
            if tw:
                tw.set_strip_and_status("#F59E0B", f"转码 {pct:.1f}%")

        elif kind == "task_done":
            _, idx, title, mp4_path = ev
            self._done_count += 1
            self._update_counters()
            self.dl_bar.setValue(1000)
            self.cv_bar.setValue(1000)
            self.dl_pct_lbl.setText("100.0%")
            self.cv_pct_lbl.setText("100.0%")
            self._append_log(f"✅ 已完成: 《{title}》 -> {mp4_path}")
            tw = self._task_widgets.get(idx)
            if tw:
                tw.mark_completed(title, mp4_path)

        elif kind == "task_cancelled":
            _, idx = ev
            tw = self._task_widgets.get(idx)
            if tw:
                tw.set_strip_and_status("#64748B", "已取消")

        elif kind == "task_error":
            _, idx, err_msg = ev
            self._fail_count += 1
            self._update_counters()
            self._append_log(f"❌ 任务 #{idx + 1} 失败: {err_msg}")
            tw = self._task_widgets.get(idx)
            if tw:
                first_line = err_msg.splitlines()[0]
                tw.sub_lbl.setText(first_line[:38] + "..." if len(first_line) > 38 else first_line)
                tw.set_strip_and_status("#EF4444", "✕ 失败")

        elif kind == "queue_finished":
            _, total, ok, fail, cancelled = ev
            self._is_running = False
            self._set_active_stage_glow(None)
            self.start_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            if cancelled:
                summary = f"● 任务已停止（已完成 {ok}/{total}）"
                col = "#F59E0B"
            elif fail == 0:
                summary = f"● 全部完成！共输出 {ok} 个 MP4 视频"
                col = "#10B981"
            else:
                summary = f"● 队列结束：成功 {ok} 个，失败 {fail} 个"
                col = "#F59E0B"
            self.queue_badge.setText(summary)
            self.queue_badge.setStyleSheet(f"color: {col};")
            self._append_log(f"========== {summary} ==========")

    def closeEvent(self, event) -> None:
        if self._cancel_token and self._is_running:
            self._cancel_token.cancel()
        if self._probe_cancel:
            self._probe_cancel.cancel()
        super().closeEvent(event)
