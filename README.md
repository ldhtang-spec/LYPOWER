<div align="center">

<img src="assets/lypower_icon.png" width="88" height="88" alt="LYPOWER Logo" />

# 乐游指纹浏览器 (LYPOWER)

**轻量级、本地优先的 Windows 11 亚克力毛玻璃指纹浏览器管理端**

[![License: MIT](https://img.shields.io/badge/License-MIT-3b82f6.svg)](LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0ea5e9.svg)](#)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-10b981.svg)](#)
[![UI: PySide6](https://img.shields.io/badge/UI-PySide6%20Frosted%20Glass-8b5cf6.svg)](#)
[![Release](https://img.shields.io/github/v/release/ldhtang-spec/LYPOWER?color=06b6d4)](https://github.com/ldhtang-spec/LYPOWER/releases)

</div>

---

## 界面预览

### 环境管理 · 极光深海磨砂玻璃
![乐游指纹浏览器环境管理界面](assets/preview_profiles.png)

### 主题与毛玻璃工坊 · 6 套深浅主题 + 透明度实时调节
![乐游指纹浏览器主题外观设置](assets/preview_theme.png)

---

## 核心特性

- **双模式浏览器内核**：
  - **开箱即用**：自动探测本机 **Google Chrome** / **Microsoft Edge**，结合独立用户目录 + 持久 Browser 级 CDP 覆写（`Target.setAutoAttach`）+ MV3 隐身脚本，兼容最新 Chrome 内核，消除首屏及新标签页 / WebWorker 指纹竞态。
  - **内核级进阶防检测**：无缝支持开源 **Fingerprint-Chromium**（C++ 源码级指纹伪装），将下载解压后的程序放入 `data/kernels/fingerprint-chromium/` 或在设置中指定 `chrome.exe` 路径即可自动启用。
- **完整环境与硬件指纹隔离**：
  - 独立 `--user-data-dir`、分组、备注、标签、一键克隆、ZIP 完整备份与恢复。
  - 一键随机生成逻辑一致的硬件指纹：OS、UA & Client Hints、分辨率/DPR、CPU/内存、配对 WebGL 显卡、基于种子的确定性 Canvas（含 `toBlob`）/ WebGL / Audio（含 `copyFromChannel`）/ ClientRects 噪点、WebRTC 防本地 IP 泄漏、时区、语言、地理位置、媒体设备 ID、电池隐私保护。
- **代理管理与内置异步中转**：
  - 支持 HTTP / HTTPS / SOCKS5（含账号密码），内置纯 `asyncio` 本地轻量代理中转，自动免认证弹窗并防止本地 DNS 泄漏。
  - 支持批量导入、一键测速与出口 IP 地理定位，自动同步到指纹时区、语言和经纬度。
- **Cookie 管理与扩展中心**：
  - 支持 **JSON**（EditThisCookie / Cookie-Editor 兼容）与 **Netscape `cookies.txt`** 双格式实时导出（含 HttpOnly）与导入；未启动环境支持暂存预置 Cookie，下次启动自动写入。
  - 支持添加本地解压扩展目录并按环境预装。
- **多窗口自动平铺与实时同步**：
  - Windows 原生 API 一键网格平铺、2/3 列平铺、层叠排列。
  - 支持 1 控 N 主控/受控窗口实时键鼠同步，以及一键动作广播（同步跳转网址、新建标签页、刷新、前进/后退、群发文本）。
- **Local API（默认 `http://127.0.0.1:50325`）**：
  - 提供启停环境（返回 CDP HTTP/WS 地址）、Cookie 读写、窗口平铺等本地 REST 接口，可直接接入 **Playwright / Selenium**。
- **高颜值磨砂玻璃主题工坊（低资源占用）**：
  - 6 套精选深色/浅色磨砂玻璃主题（极光深海、赛博紫霞、翡翠星云、琥珀流金、极简黑曜、冰晶浅白）+ 自定义强调色。
  - 采用 Windows 11 原生 GPU DWM 硬件合成的 `Acrylic` / `Mica` / `Mica Alt` / 纯色极速模式，支持背景浓度、卡片磨砂浓度与整体透明度实时调节。

---

## 直接下载使用（推荐）

前往 [Releases 页面](https://github.com/ldhtang-spec/LYPOWER/releases) 下载 `LYPOWER-v1.0.0-win64.zip`，解压后直接双击 `LYPOWER.exe` 即可运行（无需安装 Python，绿色便携，无黑框）。

---

## 源码运行与打包

要求：Windows 10 / 11，Python 3.10+

```bash
git clone https://github.com/ldhtang-spec/LYPOWER.git
cd LYPOWER
pip install -r requirements.txt
python main.py
```

或直接双击 `start_lypower.bat` 启动；如需自行打包绿色版 EXE：

```bash
pip install pyinstaller
build_exe.bat
```

打包输出在 `dist/LYPOWER/LYPOWER.exe`（非单文件、无 `_internal` 目录、无命令行黑框，体积约 66 MB）。

---

## 免责声明

本项目仅用于个人多账号环境隔离、自动化测试、前端兼容性验证与浏览器隐私研究。使用本项目时请遵守目标网站的服务条款及相关法律法规，使用者需自行承担由此产生的一切责任。

## License

[MIT License](LICENSE)
