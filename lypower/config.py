"""应用配置与浏览器内核自动探测"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILES_DIR = DATA_DIR / "profiles"
EXTENSIONS_DIR = DATA_DIR / "extensions"
KERNELS_DIR = DATA_DIR / "kernels"
BACKUPS_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "lypower.db"
ASSETS_DIR = BASE_DIR / "assets"

DEFAULT_API_HOST = "127.0.0.1"
DEFAULT_API_PORT = 50325


def ensure_dirs() -> None:
    for d in (DATA_DIR, PROFILES_DIR, EXTENSIONS_DIR, KERNELS_DIR, BACKUPS_DIR, ASSETS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def get_exe_version(exe_path: str) -> str:
    """获取 Windows 可执行文件版本号（尽量快速无副作用）"""
    p = Path(exe_path)
    if not p.exists():
        return ""
    # 检查同目录下是否有版本命名的文件夹（Chromium/Edge 标准结构）
    try:
        for child in p.parent.iterdir():
            if child.is_dir() and re.match(r"^\d+\.\d+\.\d+\.\d+$", child.name):
                return child.name
    except OSError:
        pass
    # 通过 PowerShell 读取 FileVersion
    try:
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            f"(Get-Item '{str(p)}').VersionInfo.ProductVersion",
        ]
        out = subprocess.check_output(cmd, timeout=3, stderr=subprocess.DEVNULL, creationflags=0x08000000)
        ver = out.decode("utf-8", errors="ignore").strip()
        if ver:
            return ver
    except Exception:
        pass
    return ""


def detect_kernels(custom_fp_chromium: str = "") -> Dict[str, Dict[str, str]]:
    """探测本机可用的浏览器内核（Fingerprint-Chromium / Chrome / Edge）"""
    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")

    results: Dict[str, Dict[str, str]] = {}

    # 1. Fingerprint-Chromium 候选路径
    fp_candidates: List[Path] = []
    if custom_fp_chromium:
        fp_candidates.append(Path(custom_fp_chromium))
    fp_candidates.extend([
        KERNELS_DIR / "fingerprint-chromium" / "chrome.exe",
        KERNELS_DIR / "fingerprint-chromium" / "Application" / "chrome.exe",
        KERNELS_DIR / "chrome.exe",
    ])
    # 也递归扫描 data/kernels 下最多 3 层的 chrome.exe
    if KERNELS_DIR.exists():
        for root, dirs, files in os.walk(KERNELS_DIR):
            depth = len(Path(root).relative_to(KERNELS_DIR).parts)
            if depth > 3:
                dirs[:] = []
                continue
            for f in files:
                if f.lower() in ("chrome.exe", "chromium.exe"):
                    fp_candidates.append(Path(root) / f)

    fp_found: Optional[Path] = next((c for c in fp_candidates if c.is_file()), None)
    results["fingerprint_chromium"] = {
        "key": "fingerprint_chromium",
        "name": "Fingerprint-Chromium（C++ 内核级防检测）",
        "path": str(fp_found) if fp_found else "",
        "version": get_exe_version(str(fp_found)) if fp_found else "",
        "installed": "1" if fp_found else "0",
        "native_fp": "1",
    }

    # 2. 系统 Google Chrome
    chrome_candidates = [
        Path(prog_files) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(prog_files_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    chrome_found = next((c for c in chrome_candidates if c.is_file()), None)
    results["chrome"] = {
        "key": "chrome",
        "name": "Google Chrome（本机内核 + 隐身注入）",
        "path": str(chrome_found) if chrome_found else "",
        "version": get_exe_version(str(chrome_found)) if chrome_found else "",
        "installed": "1" if chrome_found else "0",
        "native_fp": "0",
    }

    # 3. 系统 Microsoft Edge
    edge_candidates = [
        Path(prog_files_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(prog_files) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    edge_found = next((c for c in edge_candidates if c.is_file()), None)
    results["edge"] = {
        "key": "edge",
        "name": "Microsoft Edge（本机内核 + 隐身注入）",
        "path": str(edge_found) if edge_found else "",
        "version": get_exe_version(str(edge_found)) if edge_found else "",
        "installed": "1" if edge_found else "0",
        "native_fp": "0",
    }

    return results


def resolve_kernel(
    kernel_type: str,
    custom_path: str = "",
    configured_fp_path: str = "",
) -> tuple[str, str, bool]:
    """
    解析实际要启动的浏览器可执行路径。
    返回: (resolved_key, exe_path, is_fingerprint_chromium)
    """
    if kernel_type == "custom" and custom_path and Path(custom_path).is_file():
        is_fp = "fingerprint" in custom_path.lower()
        return ("custom", custom_path, is_fp)

    kernels = detect_kernels(configured_fp_path)

    if kernel_type in ("fingerprint_chromium", "chrome", "edge"):
        info = kernels.get(kernel_type, {})
        if info.get("installed") == "1":
            return (kernel_type, info["path"], info.get("native_fp") == "1")

    # auto 模式：优先 Fingerprint-Chromium -> Chrome -> Edge
    for key in ("fingerprint_chromium", "chrome", "edge"):
        info = kernels.get(key, {})
        if info.get("installed") == "1":
            return (key, info["path"], info.get("native_fp") == "1")

    raise FileNotFoundError("未找到可用的浏览器内核，请安装 Chrome/Edge 或在设置中指定 Fingerprint-Chromium 路径。")
