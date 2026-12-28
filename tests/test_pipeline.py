"""End-to-end automated tests for webpage video sniffing, AES-128 m3u8 downloading, and MP4 conversion."""

from __future__ import annotations

import base64
import functools
import http.server
import os
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Cryptodome.Cipher import AES

from src.downloader import download_and_convert_video, parse_url_lines
from src.ffmpeg_utils import locate_ffmpeg, probe_media_info
from src.models import CancelToken, ConvertMode, QualityChoice
from src.page_crawler import crawl_page_videos


def _pkcs7_pad(data: bytes) -> bytes:
    pad_len = 16 - (len(data) % 16)
    return data + bytes([pad_len]) * pad_len


def run_all_tests() -> None:
    # 1. Test share-text URL extraction
    sample_text = """
    # 批量下载测试
    7.53 复制打开抖音，看看【精彩作品】 https://example.com/video/12345，快来看！
    https://example.org/stream/live.m3u8?token=abc
    """
    parsed = parse_url_lines(sample_text)
    assert parsed == [
        "https://example.com/video/12345",
        "https://example.org/stream/live.m3u8?token=abc",
    ], f"Unexpected parsed URLs: {parsed}"
    print("[TEST 1/3] Share-text & multi-line URL parser OK")

    ff = locate_ffmpeg()
    with tempfile.TemporaryDirectory(prefix="vdl_e2e_") as tmp:
        serve_dir = os.path.join(tmp, "www")
        out_dir = os.path.join(tmp, "downloads")
        os.makedirs(serve_dir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)

        # Create 3-second HLS segments using FFmpeg, then encrypt them with AES-128 CBC
        raw_hls_dir = os.path.join(tmp, "raw_hls")
        os.makedirs(raw_hls_dir, exist_ok=True)
        subprocess.run(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3.0:size=480x270:rate=24",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=3.0",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-g",
                "24",
                "-c:a",
                "aac",
                "-f",
                "hls",
                "-hls_time",
                "1",
                "-hls_list_size",
                "0",
                os.path.join(raw_hls_dir, "plain.m3u8"),
            ],
            check=True,
        )

        # Encrypt generated .ts segments with AES-128 to verify full encrypted m3u8 support
        aes_key = b"0123456789abcdef"
        aes_iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        with open(os.path.join(serve_dir, "enc.key"), "wb") as kf:
            kf.write(aes_key)

        ts_files = sorted(f for f in os.listdir(raw_hls_dir) if f.endswith(".ts"))
        assert len(ts_files) >= 2, "Expected multiple HLS segments"
        for ts_name in ts_files:
            with open(os.path.join(raw_hls_dir, ts_name), "rb") as rf:
                raw_bytes = rf.read()
            cipher = AES.new(aes_key, AES.MODE_CBC, iv=aes_iv)
            enc_bytes = cipher.encrypt(_pkcs7_pad(raw_bytes))
            with open(os.path.join(serve_dir, ts_name), "wb") as wf:
                wf.write(enc_bytes)

        # Write media playlist & master playlist
        media_lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            "#EXT-X-TARGETDURATION:2",
            "#EXT-X-MEDIA-SEQUENCE:0",
            '#EXT-X-KEY:METHOD=AES-128,URI="enc.key",IV=0x000102030405060708090a0b0c0d0e0f',
        ]
        for ts_name in ts_files:
            media_lines.append("#EXTINF:1.000,")
            media_lines.append(ts_name)
        media_lines.append("#EXT-X-ENDLIST")
        with open(os.path.join(serve_dir, "stream_720p.m3u8"), "w", encoding="utf-8") as mf:
            mf.write("\n".join(media_lines) + "\n")

        master_m3u8 = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720\n"
            "stream_720p.m3u8\n"
        )
        with open(os.path.join(serve_dir, "master.m3u8"), "w", encoding="utf-8") as mf:
            mf.write(master_m3u8)

        # Also create a non-MP4 MPEG-TS / FLV video for direct webpage video tag scraping + transcoding test
        direct_flv = os.path.join(serve_dir, "clip.flv")
        subprocess.run(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2.0:size=320x240:rate=20",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=660:duration=2.0",
                "-c:v",
                "flv",
                "-c:a",
                "mp3",
                direct_flv,
            ],
            check=True,
        )

        # Start local HTTP test server
        handler = functools.partial(
            http.server.SimpleHTTPRequestHandler, directory=serve_dir
        )
        # Silence noisy HTTP logs
        handler.log_message = lambda *args, **kwargs: None  # type: ignore[attr-defined]

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=serve_dir, **kwargs)

            def log_message(self, format, *args):
                pass

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        port = httpd.server_address[1]
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()

        try:
            # Page 1: Webpage hiding Base64-encoded AES-128 master.m3u8 inside player_aaaa JS config
            b64_m3u8 = base64.b64encode(
                f"http://127.0.0.1:{port}/master.m3u8".encode("utf-8")
            ).decode("ascii")
            page1_html = f"""<!doctype html>
            <html><head><meta charset="utf-8"><title>加密流媒体爬虫测试视频 - 在线播放</title></head>
            <body>
            <script>var player_aaaa = {{"flag":"play","encrypt":2,"url":"{b64_m3u8}"}};</script>
            </body></html>"""
            with open(os.path.join(serve_dir, "watch_hls.html"), "w", encoding="utf-8") as f:
                f.write(page1_html)

            # Page 2: Webpage with <video><source src="/clip.flv"> needing real transcoding to H.264+AAC MP4
            page2_html = """<!doctype html>
            <html><head><meta charset="utf-8"><title>FLV自动转MP4测试</title></head>
            <body><video controls><source src="/clip.flv" type="video/x-flv"></video></body></html>"""
            with open(os.path.join(serve_dir, "watch_flv.html"), "w", encoding="utf-8") as f:
                f.write(page2_html)

            # Page 3: Exact reproduction of poster.jpeg in <video data-src> + \u0026 escaped hlsUrl in JS
            poster_path = os.path.join(serve_dir, "poster.jpeg")
            with open(poster_path, "wb") as pf:
                pf.write(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")

            page3_html = f"""<!doctype html>
            <html><head><meta charset="utf-8"><title>封面伪装与转义链接测试 - 站点名</title></head>
            <body>
            <video preload="auto" poster="" data-src="http://127.0.0.1:{port}/poster.jpeg" id="player" playsinline></video>
            <script>
                var hlsUrl = "http://127.0.0.1:{port}/master.m3u8?auth_key=abc123\\u0026v=3\\u0026via=test";
            </script>
            </body></html>"""
            with open(os.path.join(serve_dir, "watch_plyr.html"), "w", encoding="utf-8") as f:
                f.write(page3_html)

            # Execute Pipeline Test 2: Encrypted HLS Webpage -> MP4
            dl_ticks_1, cv_ticks_1 = [], []
            mp4_1, title_1 = download_and_convert_video(
                url=f"http://127.0.0.1:{port}/watch_hls.html",
                output_dir=out_dir,
                quality=QualityChoice.P720,
                convert_mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                download_cb=lambda p: dl_ticks_1.append(p.percent),
                convert_cb=lambda p: cv_ticks_1.append(p.percent),
            )
            probe_1 = probe_media_info(mp4_1, ff)
            assert title_1 == "加密流媒体爬虫测试视频", f"Unexpected title: {title_1}"
            assert os.path.isfile(mp4_1) and mp4_1.endswith(".mp4")
            assert probe_1.video_codec == "h264" and probe_1.audio_codec == "aac"
            assert dl_ticks_1 and dl_ticks_1[-1] == 100.0
            assert cv_ticks_1 and cv_ticks_1[-1] == 100.0
            print(
                f"[TEST 2/3] Webpage Base64 + AES-128 HLS crawl & MP4 convert OK "
                f"(dl_events={len(dl_ticks_1)}, cv_events={len(cv_ticks_1)}, file={os.path.basename(mp4_1)})"
            )

            # Execute Pipeline Test 3: Webpage FLV -> Transcoded H.264+AAC MP4
            dl_ticks_2, cv_ticks_2 = [], []
            mp4_2, title_2 = download_and_convert_video(
                url=f"http://127.0.0.1:{port}/watch_flv.html",
                output_dir=out_dir,
                quality=QualityChoice.BEST,
                convert_mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                download_cb=lambda p: dl_ticks_2.append(p.percent),
                convert_cb=lambda p: cv_ticks_2.append(p.percent),
            )
            probe_2 = probe_media_info(mp4_2, ff)
            assert title_2.startswith("FLV自动转MP4测试"), f"Actual title_2={title_2!r}"
            assert probe_2.video_codec == "h264" and probe_2.audio_codec == "aac"
            assert dl_ticks_2 and dl_ticks_2[-1] == 100.0
            assert cv_ticks_2 and cv_ticks_2[-1] == 100.0
            print(
                f"[TEST 3/4] Webpage FLV sniff & H.264/AAC MP4 transcode OK "
                f"(dl_events={len(dl_ticks_2)}, cv_events={len(cv_ticks_2)}, file={os.path.basename(mp4_2)})"
            )

            # Execute Pipeline Test 4: <video data-src="poster.jpeg"> + \u0026 escaped hlsUrl
            dl_ticks_3, cv_ticks_3 = [], []
            mp4_3, title_3 = download_and_convert_video(
                url=f"http://127.0.0.1:{port}/watch_plyr.html",
                output_dir=out_dir,
                quality=QualityChoice.BEST,
                convert_mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                download_cb=lambda p: dl_ticks_3.append(p.percent),
                convert_cb=lambda p: cv_ticks_3.append(p.percent),
            )
            probe_3 = probe_media_info(mp4_3, ff)
            assert title_3 == "封面伪装与转义链接测试", f"Unexpected title_3: {title_3!r}"
            assert probe_3.video_codec == "h264" and probe_3.audio_codec == "aac"
            assert dl_ticks_3 and dl_ticks_3[-1] == 100.0
            assert cv_ticks_3 and cv_ticks_3[-1] == 100.0
            print(
                f"[TEST 4/5] Poster JPEG rejection + \\u0026 escaped HLS fallback -> MP4 OK "
                f"(dl_events={len(dl_ticks_3)}, cv_events={len(cv_ticks_3)}, file={os.path.basename(mp4_3)})"
            )

            # Test 5: Whole-page multi-page list crawler (ignoring <header> noise & following 下一页)
            cat_p1 = """<!doctype html><html><head><meta charset="utf-8"><title>分类第1页</title></head><body>
            <header><div class="search-hot-list"><a href="/videos/noise-hot/">热门干扰项</a></div></header>
            <main>
              <div class="card"><a href="/videos/ep-101/"><img src="/poster.jpeg"><span>12:34</span></a><a href="/videos/ep-101/">第一集 精彩测试视频</a></div>
              <div class="card"><a href="/videos/ep-102/"><img src="/poster.jpeg"><span>08:20</span></a><a href="/videos/ep-102/">第二集 进阶测试视频</a></div>
              <div class="pager"><a href="/cat_p2.html">下一页</a></div>
            </main></body></html>"""
            cat_p2 = """<!doctype html><html><head><meta charset="utf-8"><title>分类第2页</title></head><body>
            <main>
              <div class="card"><a href="/videos/ep-102/"><img src="/poster.jpeg"></a><a href="/videos/ep-102/">第二集 进阶测试视频</a></div>
              <div class="card"><a href="/videos/ep-103/"><img src="/poster.jpeg"><span>45:10</span></a><a href="/videos/ep-103/">第三集 完结测试视频</a></div>
            </main></body></html>"""
            with open(os.path.join(serve_dir, "cat_p1.html"), "w", encoding="utf-8") as f:
                f.write(cat_p1)
            with open(os.path.join(serve_dir, "cat_p2.html"), "w", encoding="utf-8") as f:
                f.write(cat_p2)

            crawled = crawl_page_videos(f"http://127.0.0.1:{port}/cat_p1.html", max_pages=2)
            assert [c.title for c in crawled] == [
                "第一集 精彩测试视频",
                "第二集 进阶测试视频",
                "第三集 完结测试视频",
            ], f"Unexpected crawled items: {crawled}"
            assert crawled[0].duration == "12:34" and crawled[2].source_page == 2
            print(f"[TEST 5/6] Multi-page whole-page video list crawl & dedup OK ({len(crawled)} items)")

            # Test 6: Unified ConvertMode.SMART instant-remuxes HEVC/H.265 without re-encoding to H.264
            hevc_mp4_src = os.path.join(serve_dir, "clip_hevc.mp4")
            subprocess.run(
                [
                    ff,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=1.5:size=320x240:rate=25",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=520:duration=1.5",
                    "-c:v",
                    "libx265",
                    "-preset",
                    "ultrafast",
                    "-c:a",
                    "aac",
                    hevc_mp4_src,
                ],
                check=True,
            )
            page_hevc = """<!doctype html>
            <html><head><meta charset="utf-8"><title>HEVC智能秒封装测试</title></head>
            <body><video controls><source src="/clip_hevc.mp4" type="video/mp4"></video></body></html>"""
            with open(os.path.join(serve_dir, "watch_hevc.html"), "w", encoding="utf-8") as f:
                f.write(page_hevc)

            hevc_logs = []
            mp4_hevc, _ = download_and_convert_video(
                url=f"http://127.0.0.1:{port}/watch_hevc.html",
                output_dir=out_dir,
                quality=QualityChoice.BEST,
                convert_mode=ConvertMode.SMART,
                cancel_token=CancelToken(),
                log_cb=hevc_logs.append,
            )
            probe_hevc = probe_media_info(mp4_hevc, ff)
            assert probe_hevc.video_codec == "hevc" and probe_hevc.audio_codec == "aac"
            assert any("秒封装" in line for line in hevc_logs), f"Expected 秒封装 log, got {hevc_logs}"
            assert ConvertMode("smart_hevc") == ConvertMode.SMART
            print("[TEST 6/6] Unified SMART mode HEVC/H.265 instant remux & legacy compatibility OK")
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    run_all_tests()
