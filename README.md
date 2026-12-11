# 乐游指纹浏览器 (LYPOWER)

轻量级、本地优先的 Windows 指纹浏览器管理客户端（Python + PySide6），采用 Windows 11 原生 DWM 亚克力/云母毛玻璃界面，支持多主题与透明度实时调节，所有环境数据完全保存在本地 SQLite，不上传云端。

## 核心特性

- **双模式浏览器内核**：
  - **开箱即用**：自动探测本机 **Google Chrome** / **Microsoft Edge**，结合独立用户目录 + 持久 Browser 级 CDP 覆写（`Target.setAutoAttach`）+ MV3 隐身脚本，兼容最新 Chrome 内核，消除首屏及新标签页/WebWorker 竞态。
  - **内核级进阶防检测**：无缝支持开源 **Fingerprint-Chromium**（C++ 源码级指纹伪装），将下载解压后的程序放入 `data/kernels/fingerprint-chromium/` 或在软件设置中指定 `chrome.exe` 路径即可启用。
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
  - 提供启停环境（返回 CDP HTTP/WS 地址）、Cookie 读写、窗口平铺等本地 REST 接口，方便接入 **Playwright / Selenium**。
- **高颜值磨砂玻璃主题工坊（低资源占用）**：
  - 6 套精选深色/浅色磨砂玻璃主题（极光深海、赛博紫霞、翡翠星云、琥珀流金、极简黑曜、冰晶浅白）+ 自定义强调色。
  - 支持 Windows 11 原生 GPU 硬件合成的 `Acrylic` / `Mica` / `Mica Alt` / 纯色极速模式，以及三档透明度与极光光晕实时调节。

## 快速运行（源码方式）

要求：Windows 10 / 11，Python 3.10+

```bash
git clone https://github.com/ldhtang-spec/LYPOWER.git
cd LYPOWER
pip install -r requirements.txt
python main.py
```

或直接双击 `start_lypower.bat` 启动。

## 打包为独立绿色版 EXE

```bash
pip install pyinstaller
build_exe.bat
```

打包输出在 `dist/LYPOWER/LYPOWER.exe`（非单文件、无 `_internal` 目录、无命令行黑框，体积约 66 MB，可直接绿色便携运行）。

## 免责声明

本项目仅用于个人多账号环境隔离、自动化测试、前端兼容性验证与浏览器隐私研究。使用本项目时请遵守目标网站的服务条款及相关法律法规，使用者需自行承担由此产生的一切责任。

## License

[MIT License](LICENSE)
