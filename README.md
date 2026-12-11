<div align="center">

<img src="assets/lypower_icon.png" width="88" height="88" alt="LYPOWER Logo" />

# 乐游指纹浏览器 (LYPOWER)

**使用 Rust 编写的轻量级、本地优先 Windows 11 亚克力毛玻璃指纹浏览器管理端**

[![Version](https://img.shields.io/badge/Version-2.0.0-3b82f6.svg)](https://github.com/ldhtang-spec/LYPOWER/releases)
[![Language: Rust](https://img.shields.io/badge/Written%20in-Rust-f97316.svg)](#)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0ea5e9.svg)](#)
[![Size](https://img.shields.io/badge/Portable%20Size-~4.7%20MB-10b981.svg)](https://github.com/ldhtang-spec/LYPOWER/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-8b5cf6.svg)](LICENSE)

</div>

---

## 简介

**乐游指纹浏览器 (LYPOWER) v2.0.0** 使用 **Rust（Tokio + Axum + rusqlite + WebView2）** 全新编写，在保持功能齐全的同时实现极致轻量与秒开体验：

- **极致轻量**：绿色发布包仅约 **4.7 MB**（`LYPOWER.exe` + `WebView2Loader.dll`），无 Python 运行时、无 `_internal` 文件夹、无命令行黑框，启动耗时不足 0.3 秒。
- **本地优先安全可控**：所有环境配置、代理信息、指纹参数与浏览器缓存均保存在本地 `data/` 目录，不上传云端，100% 兼容 v1.0.0 的 `data/lypower.db` 数据。

---

## 界面预览

### 环境管理 · 极光深海磨砂玻璃
![乐游指纹浏览器环境管理界面](assets/preview_profiles.png)

### 主题与毛玻璃工坊 · 6 套深浅主题 + 透明度实时调节
![乐游指纹浏览器主题外观设置](assets/preview_theme.png)

---

## 核心特性

- **双模式浏览器内核**：
  - **开箱即用**：自动探测本机 **Google Chrome** / **Microsoft Edge**，结合独立用户目录 + 持久 Browser 级 CDP 覆写（`Target.setAutoAttach`）+ MV3 隐身脚本，消除首屏及新标签页 / WebWorker 指纹竞态。
  - **内核级进阶防检测**：无缝支持开源 **Fingerprint-Chromium**（C++ 源码级指纹伪装），将下载解压后的程序放入 `data/kernels/fingerprint-chromium/` 或在设置中指定 `chrome.exe` 路径即可自动启用。
- **完整环境与硬件指纹隔离**：
  - 独立 `--user-data-dir`、分组、备注、标签、一键克隆、ZIP 完整备份与恢复。
  - 一键随机生成逻辑一致的硬件指纹：OS、UA & Client Hints、分辨率/DPR、CPU/内存、配对 WebGL 显卡、基于种子的确定性 Canvas（含 `toBlob`）/ WebGL / Audio（含 `copyFromChannel`）/ ClientRects 噪点、WebRTC 防本地 IP 泄漏、时区、语言、地理位置、媒体设备 ID、电池隐私保护。
- **高性能 Tokio 异步代理中转**：
  - 支持 HTTP / HTTPS / SOCKS5（含账号密码），内置纯 Rust `Tokio` 异步本地中转，免认证弹窗且强制远程 DNS 解析防止本地 DNS 泄漏。
  - 支持批量导入、一键测速与出口 IP 地理定位，自动同步到指纹时区、语言和经纬度。
- **Cookie 管理与扩展中心**：
  - 支持 **JSON**（EditThisCookie / Cookie-Editor 兼容）与 **Netscape `cookies.txt`** 双格式实时导出（含 HttpOnly）与导入；未启动环境支持暂存预置 Cookie，下次启动自动写入。
  - 支持添加本地解压扩展目录并按环境预装。
- **多窗口自动平铺与实时同步**：
  - Windows 原生 API 一键网格平铺、2/3 列平铺、层叠排列。
  - 支持 1 控 N 主控/受控窗口实时键鼠同步（Win32 Hook + 比例坐标 CDP 派发，不抢焦点），以及一键动作广播（同步跳转网址、新建标签页、刷新、前进/后退、群发文本）。
- **内置 Local API（默认 `http://127.0.0.1:50325`）**：
  - 基于 Rust `Axum` 提供启停环境（返回 CDP HTTP/WS 地址）、Cookie 读写、窗口平铺等本地 REST 接口，可直接对接 **Playwright / Selenium**。
- **磨砂玻璃主题工坊**：
  - 6 套精选深色/浅色磨砂玻璃主题（极光深海、赛博紫霞、翡翠星云、琥珀流金、极简黑曜、冰晶浅白）+ 自定义强调色。
  - Windows 11 原生 GPU DWM 硬件毛玻璃（`Acrylic` / `Mica` / `Mica Alt` / 纯色极速模式）融合 CSS `backdrop-filter`，支持三档透明度、极光光晕与紧凑模式实时调节。

---

## 直接下载使用（推荐）

前往 [Releases 页面](https://github.com/ldhtang-spec/LYPOWER/releases) 下载 `LYPOWER-v2.0.0-win64.zip`，解压后直接双击 `LYPOWER.exe` 即可运行（Windows 10 / 11 自带 WebView2 即可开箱使用）。

---

## 自行从源码编译

要求：Windows 10 / 11，Rust 工具链（`x86_64-pc-windows-gnu` 或 `x86_64-pc-windows-msvc`）

```bash
git clone https://github.com/ldhtang-spec/LYPOWER.git
cd LYPOWER
cargo build --release
```

或直接双击 `build_rust.bat`，会自动编译并将 `LYPOWER.exe` 与 `WebView2Loader.dll` 打包到 `dist\LYPOWER\` 目录。

---

## 免责声明

本项目仅用于个人多账号环境隔离、自动化测试、前端兼容性验证与浏览器隐私研究。使用本项目时请遵守目标网站的服务条款及相关法律法规，使用者需自行承担由此产生的一切责任。

## License

[MIT License](LICENSE)
