# AURA视频下载器 (AURA Video Downloader)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D6.svg)](https://github.com/zbh190991510/AURA-Video-Downloader/releases)
[![GUI](https://img.shields.io/badge/GUI-Qt%206%20(PySide6)-41CD52.svg)](./src/qt_gui.py)

**AURA视频下载器** 是一款基于 **Python + Qt 6 (`PySide6`)** 构建的现代化 Windows 桌面视频解析下载与显卡硬件加速 MP4 转换工具。程序**内置 FFmpeg 引擎**，无需安装 Python 或手动配置环境变量，开箱即用。

> 📦 **直接下载使用**：请前往右侧 [**Releases**](https://github.com/zbh190991510/AURA-Video-Downloader/releases) 页面下载最新版图形化安装程序 `AURA视频下载器_Setup.exe`（支持中英双语安装向导与极速启动）或免安装单文件便携版 `AURA视频下载器.exe`。

---

## ✨ 核心特性

- **多引擎智能视频解析与嗅探**
  - **主流平台解析 (`yt-dlp`)**：支持 Bilibili（哔哩哔哩）、YouTube、微博、Twitter/X、Vimeo 等主流视频平台音视频分离流自动拉取与合并。
  - **抖音免 Cookie 无水印直连 (`douyin_extractor`)**：兼容抖音短链（`v.douyin.com`）、分享口令、`www.douyin.com/video/...` 及 `?modal_id=...` 链接，自动解析无水印 1080P / 720P / 540P 源流。
  - **深度网页嗅探与 HLS 解密 (`sniffer`)**：支持普通视频网页 `<video>` / `<iframe>` / 混淆配置嗅探、多码率 `.m3u8` 自动选流、**AES-128 分片多线程并发解密**及断点续传。
  - **整页视频列表智能爬取 (`page_crawler`)**：支持分类页、标签页自动翻页提取（1～10 页）、关键词过滤与批量导入队列。
- **源站真实画质与帧率动态展示**
  - 粘贴链接后自动探测该网页实际提供的清晰度与帧率（如 B 站 `4K 超清`、`1080P 60帧`、`1080P 高码率` 等，每项均附带实时帧率 `XX帧` 与体积预估）。
- **B 站官方扫码登录解锁高画质**
  - 内置哔哩哔哩移动端 App 扫码登录弹窗，登录凭证仅保存在用户本机本地，用于解锁账号自身拥有的 1080P 高码率 / 60帧 / 4K 画质权限。
- **智能秒封装 & 多显卡硬件加速转码 (`H.264` / `HEVC H.265`)**
  - **智能转换（默认推荐）**：自动识别源视频编码，若已是 `H.264 / AVC / HEVC / H.265` 直接无损**极速秒封装**为标准 MP4；其余编码（如 VP9 / AV1 / FLV / MPEG-2）自动转码为高兼容 `H.264 + AAC` MP4。
  - 同时提供 **强制重编码 H.264 / AVC**、**强制重编码 HEVC / H.265 (`hvc1`)** 与 **极速无损封装** 模式。
  - 自动探测并支持手动选择独立显卡 / 核显硬件编码器：**NVIDIA NVENC**、**AMD AMF**、**Intel QuickSync (QSV)** 及 **CPU (`libx264` / `libx265`)** 自动回退。
- **双阶段实时进度条 & 个性化毛玻璃主题**
  - **阶段 01（下载）** 与 **阶段 02（MP4 转换）** 双进度条独立实时展示百分比、网速、剩余时间与转码倍速。
  - 支持 **深色 / 浅色主题持久化记忆**，以及 **自定义背景壁纸 + 实时高斯毛玻璃卡片调节**（明暗度、不透明度、模糊半径实时预览）。
- **中英双语现代化安装与卸载向导**
  - 提供基于原生 WPF 构建的 `简体中文 / English` 双语安装器与卸载器，默认安装在 C 盘并支持自定义任意路径，自动在安装目录内创建专属 `UserData`（存放配置/壁纸/登录态）与 `Downloads`（默认下载目录）文件夹。

---

## 📂 项目目录结构

```text
AURA-Video-Downloader/
├── main.py                     # 程序启动入口、高分屏适配与自动化自检 (--self-test)
├── build_installer.py          # 一键构建极速目录版主程序 + 双语图形安装包 (AURA视频下载器_Setup.exe)
├── build_exe.py                # 一键构建免安装单文件便携版 (AURA视频下载器.exe)
├── requirements.txt            # Python 依赖清单
├── assets/
│   ├── app_icon.ico            # 多分辨率 Win32 原生图标 (256px~16px)
│   └── app_icon.png            # 高清应用图标
├── installer/
│   ├── SetupProgram.cs         # 中英双语 WPF 现代化安装向导源码
│   ├── UninstallProgram.cs     # 中英双语 WPF 卸载程序源码
│   └── admin.manifest          # Windows Per-Monitor V2 高分屏与安装权限清单
├── scripts/
│   └── generate_icon.py        # 程序化超采样生成应用图标脚本
├── src/
│   ├── qt_gui.py               # Qt 6 主界面、毛玻璃渲染、壁纸调节、扫码弹窗与整页爬虫界面
│   ├── downloader.py           # 多引擎下载调度器与源站动态画质探测
│   ├── douyin_extractor.py     # 抖音无水印视频元数据解析与多清晰度提取模块
│   ├── sniffer.py              # 网页深度视频嗅探、AES-128 HLS 多线程解密与直链断点续传
│   ├── page_crawler.py         # 整页/多页视频列表自动翻页嗅探爬虫
│   ├── ffmpeg_utils.py         # FFmpeg 编码探测、智能秒封装与实时进度 MP4 转码引擎
│   ├── gpu_accel.py            # NVIDIA NVENC / AMD AMF / Intel QSV 显卡硬件编码器探测
│   ├── bilibili_auth.py        # B 站官方 Web 二维码生成、轮询与本地 Cookie 管理
│   ├── config_manager.py       # 本地 UserData 配置、主题与自定义壁纸持久化管理
│   └── models.py               # 核心数据模型、任务状态与可中断进程令牌
└── tests/
    └── test_pipeline.py        # 端到端自动化测试套件（嗅探、AES-128 HLS、转码、秒封装、列表爬取）
```

---

## 🛠️ 本地运行与打包构建

环境要求：**Windows 10 / 11 (x64)**、**Python 3.10+**。

```powershell
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# 2. 直接运行桌面界面
.\.venv\Scripts\python.exe main.py

# 3. 运行端到端自动化测试套件
.\.venv\Scripts\python.exe tests\test_pipeline.py

# 4. 构建中英双语图形化安装程序 -> dist\AURA视频下载器_Setup.exe
.\.venv\Scripts\python.exe build_installer.py

# 5. 构建免安装单文件便携版 -> dist\AURA视频下载器.exe
.\.venv\Scripts\python.exe build_exe.py
```

---

## 🔒 隐私与数据存储说明

- 本软件为**纯本地桌面工具**，不含任何遥测、统计或后台上传行为。
- 安装版运行时的主题设置、导入的壁纸副本及扫码登录生成的 Cookie 仅保存在你所选安装目录下的 `UserData\` 文件夹内（单文件便携版保存在本机 `%APPDATA%\AURAVideoDownloader`），分发安装包或源码绝不会携带任何个人数据。

---

## ⚠️ 免责声明 (Disclaimer)

在使用本项目源码或编译后的程序前，请务必仔细阅读并同意以下条款：

1. **仅供学习与技术研究**：本项目（**AURA视频下载器**）仅用于 Python 桌面应用开发、多媒体流协议分析及 GPU 硬件音视频编解码技术的个人学习与学术交流，**严禁用于任何商业盈利、盗版分发或非法用途**。
2. **尊重版权与平台协议**：用户在使用本工具下载任何网络音视频内容前，必须自行确认已获得版权权利人的合法授权，或属于法律法规允许的合理使用范围，并严格遵守目标网站的《用户服务协议》（Terms of Service）及 `robots.txt` 规范。**请勿下载、复制、传播任何受版权保护的付费内容、专有课程或未经授权的影视作品。**
3. **不绕过安全与付费风控**：本工具仅对公开可访问的网页媒体流或用户本人合法登录账号后已拥有的播放权限进行本地格式封装转换，**不提供、亦严禁用于**破解任何平台的 DRM 数字版权保护、付费鉴权、加密防盗链或人机验证（CAPTCHA）机制。
4. **使用者责任自负**：本软件按“原样（AS IS）”提供，不对软件的适用性、稳定性作任何明示或暗示担保。因使用者违反法律法规、侵犯第三方知识产权或违反目标平台规则所引发的一切法律纠纷、账号限制、数据损失或其他后果，**均由使用者本人独立承担全部责任**，本项目作者及贡献者概不承担任何直接、间接或连带责任。
5. **侵权处理**：如任何版权方或权利人认为本项目涉及不当内容，请通过本仓库的 [GitHub Issues](https://github.com/zbh190991510/AURA-Video-Downloader/issues) 联系作者，我们将在收到通知并核实后第一时间予以配合与处理。

一旦您下载、克隆、编译或运行本项目，即视为您已充分理解并完全同意上述免责声明。

---

## 📄 开源许可证 (License)

本项目基于 [**MIT License**](./LICENSE) 开源许可协议发布。
