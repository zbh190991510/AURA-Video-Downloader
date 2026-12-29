# AURA视频下载器 (AURA Video Downloader)

[![License: MIT-NC Combined](https://img.shields.io/badge/License-MIT%20%2B%20NonCommercial%20%2B%20NoClaude%20%2B%20NoCapture-red.svg)](./LICENSE)
[![Version](https://img.shields.io/badge/Version-v1.0.0-2563EB.svg)](https://github.com/zbh190991510/AURA-Video-Downloader/releases)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64%20%7C%20Android%208%2B-0078D6.svg)](https://github.com/zbh190991510/AURA-Video-Downloader/releases)
[![GUI](https://img.shields.io/badge/GUI-Qt%206%20%7C%20Jetpack%20Compose-41CD52.svg)](./src/qt_gui.py)

**AURA视频下载器** 是一款跨平台音视频流解析下载与智能 MP4 转换工具，同时提供 **Windows 桌面端（Python + Qt 6 `PySide6`）** 与 **Android 移动端（Kotlin + Jetpack Compose）**。桌面端与移动端均**内置 FFmpeg 引擎**，无需配置环境变量，开箱即用。

> 📦 **直接下载使用**：请前往右侧 [**Releases**](https://github.com/zbh190991510/AURA-Video-Downloader/releases) 页面下载：
> - **Windows 安装版**：`AURA-Video-Downloader-Setup-v1.0.0.exe`（支持中英双语安装向导与极速启动）
> - **Windows 便携版**：`AURA-Video-Downloader-Portable-v1.0.0.exe`（免安装单文件版）
> - **Android 通用安装版**：`AURA-Video-Downloader-v1.0.0-universal.apk`（全架构通用 `arm64-v8a` / `armeabi-v7a` / `x86_64`，支持 Android 8.0+）

---

## ✨ 核心特性

- **多引擎流媒体解析与网页嗅探**
  - **在线媒体流解析**：自动识别常见在线音视频流与音视频分离轨道，下载完成后自动完成音画同步合并。
  - **深度网页嗅探与 HLS 解密**：支持网页内 `<video>` / `<iframe>` / 播放器脚本流地址嗅探、多码率 `.m3u8` 主列表自动选流、**AES-128 分片多线程并发解密**及直链断点续传。
  - **整页列表批量提取**：支持列表页自动翻页提取（1～10 页）、关键词筛选与一键导入批量下载队列。
- **源站动态清晰度与帧率识别**
  - 粘贴链接后自动探测源端实际提供的分辨率档位、实时帧率（`XX帧`）与文件体积预估，支持按需选择目标画质。
- **本地扫码会话支持**
  - 支持通过二维码建立本地登录会话凭证（仅存储于用户本机目录），用于访问账号自身已拥有的高清晰度流播放权限。
- **智能秒封装 & 多显卡硬件加速转码 (`H.264` / `HEVC H.265`)**
  - **智能转换（默认推荐）**：自动检测源视频编码格式，若已是 `H.264 / AVC / HEVC / H.265` 直接无损**极速秒封装**为标准 MP4；其余编码格式自动转码为高兼容 `H.264 + AAC` MP4。
  - 同时提供 **强制重编码 H.264 / AVC**、**强制重编码 HEVC / H.265 (`hvc1`)** 与 **极速无损封装** 模式。
  - 自动探测并支持自由切换独立显卡 / 核显硬件编码器：**NVIDIA NVENC**、**AMD AMF**、**Intel QuickSync (QSV)** 及 **CPU (`libx264` / `libx265`)** 自动回退。
- **双阶段实时进度条 & 个性化毛玻璃主题**
  - **阶段 01（下载）** 与 **阶段 02（MP4 转换）** 双进度条独立实时展示百分比、网速、预计剩余时间与转码倍速。
  - 支持 **深色 / 浅色主题持久化记忆**，以及 **自定义背景壁纸 + 实时高斯毛玻璃卡片调节**（明暗度、不透明度、模糊半径实时预览）。
- **中英双语现代化安装与卸载向导（Windows）**
  - 提供基于原生 WPF 构建的 `简体中文 / English` 双语安装器与卸载器，默认安装在 C 盘并支持自定义任意路径，自动在安装目录内创建专属 `UserData`（存放配置/壁纸/本地会话）与 `Downloads`（默认保存目录）文件夹。
- **Android 原生客户端（Jetpack Compose）**
  - 原生 Kotlin + Material 3 极光毛玻璃界面，完整支持多引擎流媒体解析、动态画质帧率探测、深度网页/HLS AES-128 嗅探、整页批量提取、本地扫码会话、智能/H.264/HEVC 转码与后台前台服务保活。
  - 支持 Android 系统“分享链接”直达解析，转换完成自动保存至系统 `Movies/AURA视频下载器` 目录并支持一键播放与分享。
  - 全架构通用包（`arm64-v8a` / `armeabi-v7a` / `x86_64`），同时兼容现代 64 位真机、老旧 32 位设备及模拟器。

---

## 📂 项目目录结构

```text
AURA-Video-Downloader/
├── main.py                     # 程序启动入口、高分屏适配与自动化自检 (--self-test)
├── build_installer.py          # 一键构建极速目录版主程序 + 双语图形安装包 (AURA视频下载器_Setup.exe)
├── build_exe.py                # 一键构建免安装单文件便携版 (AURA视频下载器.exe)
├── requirements.txt            # Python 依赖清单
├── assets/                     # 多分辨率 Win32 原生图标与应用视觉资源
├── installer/                  # 中英双语 WPF 现代化安装与卸载向导源码及高分屏清单
├── scripts/                    # 图标资源生成与处理工具脚本
├── src/                        # Windows 桌面端核心业务源码（Qt 6 界面、流嗅探、HLS 解密、FFmpeg 与 GPU 转码）
├── android/                    # Android 原生移动端工程（Kotlin + Jetpack Compose + 内置解析与 FFmpeg 引擎）
└── tests/                      # 端到端自动化测试套件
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

### Android APK 本地构建

环境要求：**Android Studio**、**JDK 17+**、**Android SDK**。

```powershell
cd android
.\gradlew.bat :app:assembleRelease
# 输出文件：android\app\build\outputs\apk\release\app-release.apk
```

---

## 🔒 隐私与数据存储说明

- 本软件为**纯本地桌面工具**，不含任何遥测、统计或后台上传行为。
- 安装版运行时的主题设置、导入的壁纸副本及本地会话文件仅保存在你所选安装目录下的 `UserData\` 文件夹内（单文件便携版保存在本机 `%APPDATA%\AURAVideoDownloader`），分发安装包或源码绝不会携带任何个人数据。

---

## ⚠️ 免责声明 (Disclaimer)

在使用本项目源码或编译后的程序前，请务必仔细阅读并同意以下条款：

1. **仅供学习与技术研究**：本项目（**AURA视频下载器**）仅用于 Python 桌面应用开发、多媒体流协议分析及 GPU 硬件音视频编解码技术的个人学习与学术交流，**严禁用于任何商业盈利、盗版分发或非法用途**。
2. **尊重版权与服务协议**：用户在使用本工具下载任何网络音视频内容前，必须自行确认已获得版权权利人的合法授权，或属于法律法规允许的合理使用范围，并严格遵守目标网站的《用户服务协议》（Terms of Service）及 `robots.txt` 规范。**请勿下载、复制、传播任何受版权保护的付费内容、专有课程或未经授权的影视作品。**
3. **不绕过安全与付费风控**：本工具仅对公开可访问的网页媒体流或用户本人合法授权的本地播放会话进行格式封装与转换，**不提供、亦严禁用于**破解任何 DRM 数字版权保护、付费鉴权、加密防盗链或人机验证（CAPTCHA）机制。
4. **使用者责任自负**：本软件按“原样（AS IS）”提供，不对软件的适用性、稳定性作任何明示或暗示担保。因使用者违反法律法规、侵犯第三方知识产权或违反目标网站规则所引发的一切法律纠纷、账号限制、数据损失或其他后果，**均由使用者本人独立承担全部责任**，本项目作者及贡献者概不承担任何直接、间接或连带责任。
5. **侵权处理**：如任何版权方或权利人认为本项目涉及不当内容，请通过本仓库的 [GitHub Issues](https://github.com/zbh190991510/AURA-Video-Downloader/issues) 联系作者，我们将在收到通知并核实后第一时间予以配合与处理。

一旦您下载、克隆、编译或运行本项目，即视为您已充分理解并完全同意上述免责声明。

---

## 📄 许可协议 (License)

本项目采用 **三合一叠加限制许可协议（[MIT + Non-Commercial + No Claude + No Capture Combined License](./LICENSE)）** 发布（`SPDX-License-Identifier: LicenseRef-MIT-NonCommercial-NoClaude-NoCapture-1.0`），所有使用者必须**同时遵守**以下全部三项核心限制：

1. **非商业用途限制（Non-Commercial Only）**：仅允许个人学习、教学及非商业技术研究免费使用与非盈利分享；未经作者书面授权，严禁任何形式的商业售卖、付费打包、收费引流变现或商业服务部署。
2. **No Claude 具名排除条款（源自 `MITNC-1.0`）**：明确排除 Anthropic, PBC 及其关联方、爬虫管线与 Claude 系列模型抓取、训练、蒸馏、评测或使用本项目。
3. **No Capture 行为排除与 TDM 保留条款（源自 `MITNC-1.1`）**：明示保留全部文本与数据挖掘（TDM）权利，禁止任何利用公开第三方作品训练大模型却实施“非对称研究限制”或“非对称 VIP 门禁”的受控机构抓取、训练或使用本项目。

完整法律文本请参阅根目录下的 [LICENSE](./LICENSE) 文件。
