"""Windows 11 原生 DWM 毛玻璃（Acrylic / Mica / Mica Alt / 关闭）与标题栏主题特效"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

dwmapi = ctypes.windll.dwmapi

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_SYSTEMBACKDROP_TYPE = 38

# SystemBackdropType
DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2       # Mica
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic
DWMSBT_TABBEDWINDOW = 4     # Mica Alt

DWMWCP_ROUND = 2


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


def _hex_to_colorref(hex_color: str) -> int:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return 0x006E4A2D
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_win11_glass(
    widget,
    backdrop: str = "acrylic",
    is_dark: bool = True,
    border_hex: str = "#2d4a6e",
) -> bool:
    """
    为 Qt 顶层窗口动态启用或切换 Windows 11 原生硬件加速毛玻璃效果。
    backdrop: 'acrylic' | 'mica' | 'mica_alt' | 'none'
    纯 GPU DWM 合成，几乎零 CPU 占用。
    """
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False

        # 1. 深色/浅色标题栏自适应
        dark = ctypes.c_int(1 if is_dark else 0)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(dark),
            ctypes.sizeof(dark),
        )

        # 2. Windows 11 圆角
        corner = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner),
            ctypes.sizeof(corner),
        )

        # 3. 主题配色窗口外框线
        border_col = ctypes.c_int(_hex_to_colorref(border_hex))
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_BORDER_COLOR,
            ctypes.byref(border_col),
            ctypes.sizeof(border_col),
        )

        # 4. 玻璃帧扩展（关闭毛玻璃时收起客户区玻璃帧，节省 GPU 合成）
        if backdrop == "none":
            margins = MARGINS(0, 0, 0, 0)
            sb_val = DWMSBT_NONE
        else:
            margins = MARGINS(-1, -1, -1, -1)
            sb_map = {
                "acrylic": DWMSBT_TRANSIENTWINDOW,
                "mica": DWMSBT_MAINWINDOW,
                "mica_alt": DWMSBT_TABBEDWINDOW,
            }
            sb_val = sb_map.get(backdrop, DWMSBT_TRANSIENTWINDOW)

        dwmapi.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))
        sb = ctypes.c_int(sb_val)
        res = dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(sb),
            ctypes.sizeof(sb),
        )
        return res == 0
    except Exception:
        return False


def apply_win11_titlebar(widget, is_dark: bool = True, caption_hex: str = "#0b1222") -> None:
    """为弹窗应用与当前主题一致的 Windows 11 标题栏颜色与圆角"""
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dark = ctypes.c_int(1 if is_dark else 0)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(dark),
            ctypes.sizeof(dark),
        )
        corner = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner),
            ctypes.sizeof(corner),
        )
        cap = ctypes.c_int(_hex_to_colorref(caption_hex))
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_CAPTION_COLOR,
            ctypes.byref(cap),
            ctypes.sizeof(cap),
        )
    except Exception:
        pass


# 兼容旧调用名
def apply_win11_dark_titlebar(widget) -> None:
    apply_win11_titlebar(widget, is_dark=True, caption_hex="#0b1222")
