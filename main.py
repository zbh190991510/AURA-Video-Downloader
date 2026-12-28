"""Entry point for AURA视频下载器 (AURA Video Downloader, Qt 6 Edition)."""

from __future__ import annotations

import ctypes
import os
import sys

# Guard against NoneType stdout/stderr in PyInstaller --noconsole (--windowed) mode
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "AURA.VideoDownloader.MP4Converter.3"
        )
    except Exception:
        pass


def _run_self_test(report_file: str | None = None) -> int:
    """Automated headless verification for both source and PyInstaller frozen EXE builds."""
    import subprocess
    import tempfile

    from src.config_manager import ConfigManager
    from src.ffmpeg_utils import _win_subprocess_kwargs, convert_to_mp4, locate_ffmpeg, probe_media_info
    from src.gpu_accel import list_available_encode_devices
    from src.models import CancelToken, ConvertMode

    logs: list[str] = []

    def record(msg: str) -> None:
        print(msg)
        logs.append(msg)

    try:
        import bs4  # noqa: F401
        import qrcode  # noqa: F401
        import requests  # noqa: F401
        import yt_dlp  # noqa: F401
        from Cryptodome.Cipher import AES  # noqa: F401
        from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401

        from src.config_manager import get_config_dir, get_default_downloads_dir

        cfg = ConfigManager()
        record(
            f"[SELF-TEST] ConfigDir={get_config_dir()} | DefaultDownloads={get_default_downloads_dir()} | "
            f"theme={cfg.settings.theme}, gpu_device={cfg.settings.gpu_device}"
        )

        ff = locate_ffmpeg()
        record(f"[SELF-TEST] FFmpeg located at: {ff}")

        devices = list_available_encode_devices(force_refresh=True)
        record("[SELF-TEST] Detected encode devices: " + " | ".join(d.display_name for d in devices))

        with tempfile.TemporaryDirectory(prefix="vdl_selftest_") as tmp:
            src_mpeg2_ts = os.path.join(tmp, "sample_mpeg2.ts")
            src_hevc_ts = os.path.join(tmp, "sample_hevc.ts")
            src_h264_ts = os.path.join(tmp, "sample_h264.ts")
            out_smart_from_mpeg2 = os.path.join(tmp, "out_smart_mpeg2_to_h264.mp4")
            out_smart_from_hevc = os.path.join(tmp, "out_smart_hevc_remux.mp4")
            out_smart_from_h264 = os.path.join(tmp, "out_smart_h264_remux.mp4")
            out_force_hevc = os.path.join(tmp, "out_force_hevc.mp4")

            for dst, v_enc in [
                (src_mpeg2_ts, ["-c:v", "mpeg2video", "-c:a", "mp2"]),
                (src_hevc_ts, ["-c:v", "libx265", "-preset", "ultrafast", "-c:a", "aac"]),
                (src_h264_ts, ["-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac"]),
            ]:
                gen_cmd = [
                    ff,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=1.2:size=640x360:rate=25",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=880:duration=1.2",
                    *v_enc,
                    dst,
                ]
                subprocess.run(
                    gen_cmd,
                    check=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    **_win_subprocess_kwargs(),
                )

            # 1. Unified SMART mode on non-H264/HEVC (MPEG-2) -> must transcode to H.264 + AAC
            p_264: list[float] = []
            convert_to_mp4(
                input_files=[src_mpeg2_ts],
                output_mp4_path=out_smart_from_mpeg2,
                mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                gpu_device="auto",
                progress_cb=lambda p: p_264.append(p.percent),
                log_cb=lambda m: record(f"[SELF-TEST SMART MPEG2->H264] {m}"),
            )
            info_264 = probe_media_info(out_smart_from_mpeg2, ff)
            assert info_264.video_codec == "h264" and info_264.audio_codec == "aac"
            assert p_264 and p_264[-1] == 100.0

            # 2. Unified SMART mode on HEVC/H.265 -> must instant-remux (秒封装) keeping HEVC
            logs_hevc_remux: list[str] = []
            convert_to_mp4(
                input_files=[src_hevc_ts],
                output_mp4_path=out_smart_from_hevc,
                mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                gpu_device="auto",
                log_cb=lambda m: (logs_hevc_remux.append(m), record(f"[SELF-TEST SMART HEVC REMUX] {m}")),
            )
            info_hevc_remux = probe_media_info(out_smart_from_hevc, ff)
            assert info_hevc_remux.video_codec == "hevc" and info_hevc_remux.audio_codec == "aac"
            assert any("秒封装" in m for m in logs_hevc_remux)

            # 3. Unified SMART mode on H.264/AVC -> must instant-remux (秒封装) keeping H.264
            logs_h264_remux: list[str] = []
            convert_to_mp4(
                input_files=[src_h264_ts],
                output_mp4_path=out_smart_from_h264,
                mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                gpu_device="auto",
                log_cb=lambda m: (logs_h264_remux.append(m), record(f"[SELF-TEST SMART H264 REMUX] {m}")),
            )
            info_h264_remux = probe_media_info(out_smart_from_h264, ff)
            assert info_h264_remux.video_codec == "h264" and info_h264_remux.audio_codec == "aac"
            assert any("秒封装" in m for m in logs_h264_remux)

            # 4. Force GPU HEVC / H.265 conversion
            p_265: list[float] = []
            convert_to_mp4(
                input_files=[src_mpeg2_ts],
                output_mp4_path=out_force_hevc,
                mode=ConvertMode.FORCE_HEVC,
                cancel_token=CancelToken(),
                gpu_device="auto",
                progress_cb=lambda p: p_265.append(p.percent),
                log_cb=lambda m: record(f"[SELF-TEST FORCE HEVC] {m}"),
            )
            info_265 = probe_media_info(out_force_hevc, ff)
            assert info_265.video_codec == "hevc" and info_265.audio_codec == "aac"
            assert p_265 and p_265[-1] == 100.0

            record(
                f"[SELF-TEST] PASS: SmartMPEG2->H264={info_264.video_codec}, "
                f"SmartHEVCRemux={info_hevc_remux.video_codec}, "
                f"SmartH264Remux={info_h264_remux.video_codec}, "
                f"ForceHEVC={info_265.video_codec}"
            )
        exit_code = 0
    except Exception as exc:
        record(f"[SELF-TEST] FAIL: {exc!r}")
        exit_code = 1

    if report_file:
        with open(report_file, "w", encoding="utf-8") as fp:
            fp.write("\n".join(logs) + "\n")
    return exit_code


def main() -> int:
    if "--self-test" in sys.argv:
        report_path = None
        if "--report" in sys.argv:
            idx = sys.argv.index("--report")
            if idx + 1 < len(sys.argv):
                report_path = sys.argv[idx + 1]
        return _run_self_test(report_path)

    _set_windows_app_id()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from src.qt_gui import AuroraVideoMainWindow

    app = QApplication(sys.argv)
    win = AuroraVideoMainWindow()
    win.show()

    if "--smoke-gui" in sys.argv:
        QTimer.singleShot(800, app.quit)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
