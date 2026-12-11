"""真实一致的浏览器指纹生成器与 Fingerprint-Chromium 参数映射"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Tuple

# 常见的真实 GPU 组合（按操作系统分类，确保逻辑一致）
GPU_PROFILES: Dict[str, List[Tuple[str, str]]] = {
    "Windows": [
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 7600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ],
    "macOS": [
        ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)"),
        ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"),
        ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M3, Unspecified Version)"),
        ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2 Pro, Unspecified Version)"),
    ],
    "Linux": [
        ("Google Inc. (Intel)", "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630 (CFL GT2), OpenGL 4.6)"),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6700 XT (radeonsi, navi22, LLVM 17.0.6), OpenGL 4.6)"),
        ("Google Inc. (NVIDIA Corporation)", "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 3060/PCIe/SSE2, OpenGL 4.6)"),
    ],
}

SCREEN_PROFILES: Dict[str, List[Tuple[int, int, float]]] = {
    "Windows": [
        (1920, 1080, 1.0),
        (1920, 1080, 1.25),
        (2560, 1440, 1.0),
        (2560, 1440, 1.25),
        (1536, 864, 1.25),
        (1440, 900, 1.0),
        (1680, 1050, 1.0),
        (1366, 768, 1.0),
    ],
    "macOS": [
        (1440, 900, 2.0),
        (1512, 982, 2.0),
        (1728, 1117, 2.0),
        (1680, 1050, 2.0),
        (2560, 1440, 2.0),
    ],
    "Linux": [
        (1920, 1080, 1.0),
        (2560, 1440, 1.0),
        (1600, 900, 1.0),
    ],
}

CHROME_VERSIONS = [
    ("152", "152.0.7810.94"),
    ("154", "154.0.7932.118"),
    ("156", "156.0.8015.62"),
    ("157", "157.0.8074.88"),
    ("158", "158.0.8127.108"),
]

COMMON_TIMEZONES = [
    "Asia/Shanghai",
    "Asia/Hong_Kong",
    "Asia/Tokyo",
    "Asia/Singapore",
    "Asia/Seoul",
    "America/New_York",
    "America/Los_Angeles",
    "America/Chicago",
    "America/Toronto",
    "Europe/London",
    "Europe/Berlin",
    "Europe/Paris",
    "Europe/Amsterdam",
    "Australia/Sydney",
]

COMMON_LANGUAGES = [
    "en-US",
    "zh-CN",
    "en-GB",
    "ja-JP",
    "ko-KR",
    "de-DE",
    "fr-FR",
    "es-ES",
    "zh-HK",
    "zh-TW",
]

COUNTRY_TO_LANG: Dict[str, str] = {
    "US": "en-US",
    "GB": "en-GB",
    "UK": "en-GB",
    "CA": "en-US",
    "AU": "en-AU",
    "SG": "en-SG",
    "CN": "zh-CN",
    "HK": "zh-HK",
    "TW": "zh-TW",
    "JP": "ja-JP",
    "KR": "ko-KR",
    "DE": "de-DE",
    "FR": "fr-FR",
    "ES": "es-ES",
    "IT": "it-IT",
    "NL": "nl-NL",
    "RU": "ru-RU",
    "BR": "pt-BR",
    "IN": "en-IN",
}


def build_user_agent(os_type: str, major: str, full_version: str) -> Tuple[str, str, str, str]:
    """返回 (user_agent, navigator.platform, platform_version, architecture)"""
    if os_type == "macOS":
        ua = (
            f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
        )
        return ua, "MacIntel", random.choice(["14.6.1", "15.1.0", "15.2.0"]), "arm"
    if os_type == "Linux":
        ua = (
            f"Mozilla/5.0 (X11; Linux x86_64) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
        )
        return ua, "Linux x86_64", "6.8.0", "x86"
    # Windows
    ua = (
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )
    return ua, "Win32", random.choice(["10.0.0", "15.0.0"]), "x86"


def generate_fingerprint(
    os_type: str = "Windows",
    seed: Optional[int] = None,
    timezone: str = "America/New_York",
    language: str = "en-US",
) -> Dict[str, Any]:
    """生成一套逻辑自洽、高度逼真的完整浏览器指纹"""
    if os_type not in GPU_PROFILES:
        os_type = "Windows"

    if seed is None:
        seed = random.randint(10000000, 2147483647)

    rng = random.Random(seed)
    major, full_ver = rng.choice(CHROME_VERSIONS)
    ua, platform, platform_version, arch = build_user_agent(os_type, major, full_ver)
    vendor, renderer = rng.choice(GPU_PROFILES[os_type])
    sw, sh, dpr = rng.choice(SCREEN_PROFILES[os_type])

    cpu = rng.choice([4, 6, 8, 12, 16])
    mem = rng.choice([4, 8, 16])
    if os_type == "macOS":
        cpu = rng.choice([8, 10, 12])
        mem = rng.choice([8, 16])

    lang_primary = language.split(",")[0].strip()
    lang_short = lang_primary.split("-")[0]
    languages = [lang_primary] if lang_primary == lang_short else [lang_primary, lang_short]
    if lang_short != "en":
        languages.append("en-US")

    return {
        "seed": seed,
        "os": os_type,
        "chrome_major": major,
        "chrome_full_version": full_ver,
        "user_agent": ua,
        "platform": platform,
        "platform_version": platform_version,
        "architecture": arch,
        "screen_width": sw,
        "screen_height": sh,
        "device_pixel_ratio": dpr,
        "color_depth": 24,
        "hardware_concurrency": cpu,
        "device_memory": mem,
        "max_touch_points": 0,
        "webgl_vendor": vendor,
        "webgl_renderer": renderer,
        "canvas_mode": "noise",        # noise | off
        "webgl_mode": "noise",         # noise | off
        "audio_mode": "noise",         # noise | off
        "client_rects_mode": "noise",  # noise | off
        "fonts_mode": "noise",         # noise | system
        "webrtc_mode": "disabled",     # disabled | public_only | allow
        "timezone_mode": "auto",       # auto | custom
        "timezone": timezone,
        "language_mode": "auto",       # auto | custom
        "language": lang_primary,
        "languages": languages,
        "geolocation_mode": "prompt",  # prompt | allow | block
        "geo_latitude": 40.7128,
        "geo_longitude": -74.0060,
        "geo_accuracy": 50,
        "do_not_track": "unspecified", # unspecified | 1 | 0
        "media_devices_spoof": True,
        "battery_spoof": True,
        "prefer_native_kernel_fp": True,
    }


def apply_ip_info_to_fingerprint(fp: Dict[str, Any], ip_info: Dict[str, Any]) -> Dict[str, Any]:
    """根据代理检测结果自动匹配时区、语言和地理位置"""
    updated = dict(fp)
    tz = ip_info.get("timezone")
    if tz and updated.get("timezone_mode", "auto") == "auto":
        updated["timezone"] = tz

    cc = (ip_info.get("country_code") or "").upper()
    if cc and updated.get("language_mode", "auto") == "auto":
        lang = COUNTRY_TO_LANG.get(cc, "en-US")
        updated["language"] = lang
        short = lang.split("-")[0]
        langs = [lang] if lang == short else [lang, short]
        if short != "en":
            langs.append("en-US")
        updated["languages"] = langs

    lat = ip_info.get("lat")
    lon = ip_info.get("lon")
    if lat is not None and lon is not None:
        try:
            updated["geo_latitude"] = round(float(lat), 5)
            updated["geo_longitude"] = round(float(lon), 5)
        except (TypeError, ValueError):
            pass

    return updated


def build_fingerprint_chromium_args(fp: Dict[str, Any]) -> List[str]:
    """
    为开源 adryfish/fingerprint-chromium 生成 C++ 内核级防检测启动参数。
    参考 fingerprint-chromium 支持的命令行标志。
    """
    os_map = {"Windows": "windows", "macOS": "macos", "Linux": "linux"}
    plat = os_map.get(fp.get("os", "Windows"), "windows")

    args = [
        f"--fingerprint={fp.get('seed', 12345678)}",
        f"--fingerprint-platform={plat}",
        f"--fingerprint-brand=Chrome",
    ]
    if fp.get("platform_version"):
        args.append(f"--fingerprint-platform-version={fp['platform_version']}")
    if fp.get("chrome_full_version"):
        args.append(f"--fingerprint-brand-version={fp['chrome_full_version']}")
    if fp.get("hardware_concurrency"):
        args.append(f"--fingerprint-hardware-concurrency={int(fp['hardware_concurrency'])}")
    if fp.get("timezone"):
        args.append(f"--timezone={fp['timezone']}")
    if fp.get("language"):
        args.append(f"--lang={fp['language']}")
    langs = fp.get("languages") or [fp.get("language", "en-US")]
    args.append(f"--accept-lang={','.join(langs)}")
    return args


def build_cdp_ua_metadata(fp: Dict[str, Any]) -> Dict[str, Any]:
    """构造 CDP Emulation.setUserAgentOverride 所需的 Client Hints 元数据"""
    major = str(fp.get("chrome_major") or "134")
    full_ver = str(fp.get("chrome_full_version") or f"{major}.0.0.0")
    os_name = fp.get("os", "Windows")
    arch = fp.get("architecture", "x86")
    plat_ver = fp.get("platform_version", "15.0.0")
    return {
        "brands": [
            {"brand": "Chromium", "version": major},
            {"brand": "Google Chrome", "version": major},
            {"brand": "Not:A-Brand", "version": "24"},
        ],
        "fullVersionList": [
            {"brand": "Chromium", "version": full_ver},
            {"brand": "Google Chrome", "version": full_ver},
            {"brand": "Not:A-Brand", "version": "24.0.0.0"},
        ],
        "fullVersion": full_ver,
        "platform": os_name,
        "platformVersion": plat_ver,
        "architecture": arch,
        "model": "",
        "mobile": False,
        "bitness": "64",
        "wow64": False,
    }
