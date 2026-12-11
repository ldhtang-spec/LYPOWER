"""乐游指纹浏览器 (LYPOWER) 动态多主题与磨砂玻璃引擎（支持多套预设、自定义主题色、透明度与毛玻璃调节）"""

from __future__ import annotations

import copy
from typing import Any, Dict, Tuple

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from ..config import ASSETS_DIR, ensure_dirs


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (59, 130, 246)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgba(rgb: Tuple[int, int, int], alpha_float: float) -> str:
    a = max(0.0, min(1.0, alpha_float))
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {a:.3f})"


def _shift_color(hex_color: str, hue_shift: int = 18, sat_scale: float = 1.0, val_scale: float = 1.08) -> str:
    c = QColor(hex_color)
    if not c.isValid():
        return "#06b6d4"
    h, s, v, _ = c.getHsv()
    nh = (h + hue_shift) % 360 if h >= 0 else 200
    ns = max(0, min(255, int(s * sat_scale)))
    nv = max(0, min(255, int(v * val_scale)))
    out = QColor.fromHsv(nh, ns, nv)
    return out.name()


# 6 套精选磨砂玻璃主题（5 套深色玻璃 + 1 套冰晶浅白玻璃）
THEME_PRESETS: Dict[str, Dict[str, Any]] = {
    "aurora_blue": {
        "key": "aurora_blue",
        "name": "极光深海",
        "desc": "深空蓝玻璃 + 冰晶青极光（默认）",
        "is_dark": True,
        "base_rgb": (9, 14, 28),
        "surface_rgb": (15, 23, 42),
        "sidebar_rgb": (8, 13, 26),
        "dialog_bg": "#0b1222",
        "accent1": "#3b82f6",
        "accent2": "#06b6d4",
        "glow1": (59, 130, 246),
        "glow2": (6, 182, 212),
        "border_hex": "#2d4a6e",
    },
    "cyber_violet": {
        "key": "cyber_violet",
        "name": "赛博紫霞",
        "desc": "暗夜紫曜玻璃 + 霓虹紫粉光晕",
        "is_dark": True,
        "base_rgb": (15, 10, 28),
        "surface_rgb": (26, 18, 46),
        "sidebar_rgb": (12, 8, 24),
        "dialog_bg": "#120c24",
        "accent1": "#8b5cf6",
        "accent2": "#ec4899",
        "glow1": (139, 92, 246),
        "glow2": (236, 72, 153),
        "border_hex": "#5b3b8c",
    },
    "emerald_mint": {
        "key": "emerald_mint",
        "name": "翡翠星云",
        "desc": "深邃森绿玻璃 + 翡翠薄荷微光",
        "is_dark": True,
        "base_rgb": (7, 20, 18),
        "surface_rgb": (13, 34, 30),
        "sidebar_rgb": (6, 17, 15),
        "dialog_bg": "#081916",
        "accent1": "#10b981",
        "accent2": "#14b8a6",
        "glow1": (16, 185, 129),
        "glow2": (20, 184, 166),
        "border_hex": "#1f5e4d",
    },
    "amber_gold": {
        "key": "amber_gold",
        "name": "琥珀流金",
        "desc": "黑金暖棕玻璃 + 琥珀流光强调",
        "is_dark": True,
        "base_rgb": (22, 16, 11),
        "surface_rgb": (36, 27, 19),
        "sidebar_rgb": (18, 13, 9),
        "dialog_bg": "#1a130d",
        "accent1": "#f59e0b",
        "accent2": "#f97316",
        "glow1": (245, 158, 11),
        "glow2": (249, 115, 22),
        "border_hex": "#785322",
    },
    "obsidian_mono": {
        "key": "obsidian_mono",
        "name": "极简黑曜",
        "desc": "纯净炭黑磨砂 + 冰银低干扰风格",
        "is_dark": True,
        "base_rgb": (12, 13, 16),
        "surface_rgb": (24, 26, 31),
        "sidebar_rgb": (10, 11, 14),
        "dialog_bg": "#101114",
        "accent1": "#64748b",
        "accent2": "#94a3b8",
        "glow1": (148, 163, 184),
        "glow2": (100, 116, 139),
        "border_hex": "#3f4652",
    },
    "frosted_light": {
        "key": "frosted_light",
        "name": "冰晶浅白",
        "desc": "通透亮色磨砂玻璃 + 晴空蓝点缀",
        "is_dark": False,
        "base_rgb": (240, 246, 255),
        "surface_rgb": (255, 255, 255),
        "sidebar_rgb": (232, 241, 252),
        "dialog_bg": "#f4f8ff",
        "accent1": "#2563eb",
        "accent2": "#0ea5e9",
        "glow1": (59, 130, 246),
        "glow2": (14, 165, 233),
        "border_hex": "#b8d0eb",
    },
}

DEFAULT_THEME_CONFIG: Dict[str, Any] = {
    "preset": "aurora_blue",
    "custom_accent": "",       # 留空使用预设强调色，如 '#ff5588' 则覆写
    "backdrop": "acrylic",     # acrylic | mica | mica_alt | none
    "bg_opacity": 70,          # 背景玻璃不透明度 45~100 (%)
    "card_opacity": 55,        # 卡片/表格磨砂浓度 30~95 (%)
    "window_opacity": 100,     # 整体窗口不透明度 75~100 (%)
    "aurora_glow": True,       # 是否开启极光折射光晕
    "compact_mode": False,     # 紧凑行高模式
}


def normalize_theme_config(raw: Dict[str, Any] | None) -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_THEME_CONFIG)
    if isinstance(raw, dict):
        cfg.update(raw)
    if cfg.get("preset") not in THEME_PRESETS:
        cfg["preset"] = "aurora_blue"
    if cfg.get("backdrop") not in ("acrylic", "mica", "mica_alt", "none"):
        cfg["backdrop"] = "acrylic"
    cfg["bg_opacity"] = max(45, min(100, int(cfg.get("bg_opacity", 70))))
    cfg["card_opacity"] = max(30, min(95, int(cfg.get("card_opacity", 55))))
    cfg["window_opacity"] = max(75, min(100, int(cfg.get("window_opacity", 100))))
    cfg["aurora_glow"] = bool(cfg.get("aurora_glow", True))
    cfg["compact_mode"] = bool(cfg.get("compact_mode", False))
    ca = str(cfg.get("custom_accent") or "").strip()
    cfg["custom_accent"] = ca if (ca.startswith("#") and len(ca) == 7) else ""
    return cfg


def resolve_theme_palette(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """合并预设 + 自定义强调色，输出完整渲染调色板"""
    norm = normalize_theme_config(cfg)
    p = copy.deepcopy(THEME_PRESETS[norm["preset"]])
    if norm["custom_accent"]:
        c1 = norm["custom_accent"]
        c2 = _shift_color(c1, hue_shift=22, val_scale=1.08)
        p["accent1"] = c1
        p["accent2"] = c2
        p["glow1"] = _hex_to_rgb(c1)
        p["glow2"] = _hex_to_rgb(c2)
        p["border_hex"] = _shift_color(c1, hue_shift=0, sat_scale=0.6, val_scale=0.55 if p["is_dark"] else 0.92)
    p["config"] = norm
    return p


def build_stylesheet(cfg: Dict[str, Any]) -> str:
    """根据主题配置动态生成轻量化 QSS 样式表（支持深色/浅色磨砂玻璃与任意强调色）"""
    pal = resolve_theme_palette(cfg)
    norm = pal["config"]
    is_dark = bool(pal["is_dark"])
    a1 = pal["accent1"]
    a2 = pal["accent2"]
    a1_rgb = _hex_to_rgb(a1)
    a2_rgb = _hex_to_rgb(a2)
    a1_hover = _shift_color(a1, hue_shift=0, val_scale=1.14 if is_dark else 0.92)
    a2_hover = _shift_color(a2, hue_shift=0, val_scale=1.14 if is_dark else 0.92)

    card_a = norm["card_opacity"] / 100.0
    surf = pal["surface_rgb"]
    side = pal["sidebar_rgb"]
    dlg_bg = pal["dialog_bg"]

    if is_dark:
        text_main = "#e2e8f0"
        text_strong = "#f8fafc"
        text_muted = "#94a3b8"
        text_sub = "#cbd5e1"
        sidebar_bg = _rgba(side, min(0.88, card_a + 0.08))
        card_bg = _rgba(surf, card_a)
        input_bg = _rgba(surf, min(0.90, card_a + 0.14))
        input_focus_bg = _rgba(surf, min(0.96, card_a + 0.25))
        table_hdr_bg = _rgba(side, min(0.92, card_a + 0.18))
        table_alt = "rgba(255, 255, 255, 0.025)"
        border_soft = "rgba(255, 255, 255, 0.12)"
        border_card = _rgba(a2_rgb, 0.22)
        btn_bg = "rgba(255, 255, 255, 0.07)"
        btn_hover = "rgba(255, 255, 255, 0.14)"
        ghost_bg = "rgba(255, 255, 255, 0.05)"
        nav_text = "#cbd5e1"
        nav_hover_bg = "rgba(255, 255, 255, 0.07)"
        nav_hover_text = "#ffffff"
        menu_bg = _rgba(surf, 0.96)
        status_bar_bg = _rgba(side, 0.65)
        tab_bg = "rgba(255, 255, 255, 0.05)"
        tab_sel_text = a2_hover
        accent_soft_text = a2_hover
    else:
        text_main = "#1e293b"
        text_strong = "#0f172a"
        text_muted = "#475569"
        text_sub = "#334155"
        sidebar_bg = _rgba(side, min(0.90, card_a + 0.15))
        card_bg = _rgba(surf, min(0.94, card_a + 0.18))
        input_bg = _rgba(surf, min(0.95, card_a + 0.22))
        input_focus_bg = "rgba(255, 255, 255, 0.98)"
        table_hdr_bg = _rgba(side, min(0.92, card_a + 0.20))
        table_alt = "rgba(15, 23, 42, 0.025)"
        border_soft = "rgba(15, 23, 42, 0.12)"
        border_card = _rgba(a1_rgb, 0.22)
        btn_bg = "rgba(255, 255, 255, 0.72)"
        btn_hover = "rgba(255, 255, 255, 0.94)"
        ghost_bg = "rgba(15, 23, 42, 0.04)"
        nav_text = "#334155"
        nav_hover_bg = "rgba(15, 23, 42, 0.06)"
        nav_hover_text = "#0f172a"
        menu_bg = "rgba(255, 255, 255, 0.96)"
        status_bar_bg = _rgba(side, 0.75)
        tab_bg = "rgba(15, 23, 42, 0.05)"
        tab_sel_text = a1
        accent_soft_text = a1

    return f"""
QWidget {{
    color: {text_main};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}

QMainWindow {{
    background: transparent;
}}

QDialog {{
    background-color: {dlg_bg};
    color: {text_main};
}}

QMessageBox {{
    background-color: {dlg_bg};
    color: {text_main};
}}

QMessageBox QLabel {{
    color: {text_main};
    background: transparent;
}}

QStatusBar {{
    background-color: {status_bar_bg};
    color: {text_muted};
    border-top: 1px solid {border_soft};
    padding: 2px 10px;
    font-size: 12px;
}}

/* ===== 左侧磨砂玻璃导航栏 ===== */
QFrame#Sidebar {{
    background-color: {sidebar_bg};
    border-right: 1px solid {border_soft};
}}

QLabel#BrandTitle {{
    color: {text_strong};
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 1.5px;
    background: transparent;
}}

QLabel#BrandSub {{
    color: {accent_soft_text};
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}}

QPushButton#NavBtn {{
    text-align: left;
    padding: 10px 15px;
    border: 1px solid transparent;
    border-radius: 10px;
    color: {nav_text};
    background-color: transparent;
    font-size: 13px;
    font-weight: 500;
}}

QPushButton#NavBtn:hover {{
    background-color: {nav_hover_bg};
    border: 1px solid {border_soft};
    color: {nav_hover_text};
}}

QPushButton#NavBtn[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {_rgba(a1_rgb, 0.92)},
        stop:1 {_rgba(a2_rgb, 0.88)});
    border: 1px solid rgba(255, 255, 255, 0.35);
    color: #ffffff;
    font-weight: 600;
}}

QFrame#SidebarStats {{
    background-color: {ghost_bg};
    border: 1px solid {border_soft};
    border-radius: 12px;
}}

/* ===== 磨砂玻璃卡片容器 ===== */
QFrame#Card {{
    background-color: {card_bg};
    border: 1px solid {border_card};
    border-radius: 12px;
}}

QLabel#PageTitle {{
    font-size: 20px;
    font-weight: 700;
    color: {text_strong};
    background: transparent;
}}

QLabel#PageSub {{
    font-size: 12px;
    color: {text_muted};
    background: transparent;
}}

/* ===== 玻璃质感按钮 ===== */
QPushButton {{
    background-color: {btn_bg};
    color: {text_strong};
    border: 1px solid {border_soft};
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {btn_hover};
    border-color: {_rgba(a1_rgb, 0.55)};
}}

QPushButton:pressed {{
    background-color: {ghost_bg};
}}

QPushButton:disabled {{
    color: {text_muted};
    background-color: {ghost_bg};
    border-color: {border_soft};
}}

QPushButton#PrimaryBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {a1}, stop:1 {a2});
    color: #ffffff;
    border: 1px solid rgba(255, 255, 255, 0.35);
    font-weight: 600;
}}

QPushButton#PrimaryBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {a1_hover}, stop:1 {a2_hover});
}}

QPushButton#SuccessBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #10b981, stop:1 #059669);
    color: #ffffff;
    border: 1px solid rgba(167, 243, 208, 0.38);
    font-weight: 600;
}}

QPushButton#SuccessBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #34d399, stop:1 #10b981);
}}

QPushButton#DangerBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(239, 68, 68, 0.90), stop:1 rgba(220, 38, 38, 0.90));
    color: #ffffff;
    border: 1px solid rgba(254, 202, 202, 0.35);
    font-weight: 600;
}}

QPushButton#DangerBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #f87171, stop:1 #ef4444);
}}

QPushButton#GhostBtn {{
    background-color: {ghost_bg};
    border: 1px solid {border_soft};
    color: {text_sub};
    padding: 3px 8px;
    border-radius: 7px;
    font-size: 12px;
}}

QPushButton#GhostBtn:hover {{
    background-color: {_rgba(a1_rgb, 0.18)};
    border-color: {_rgba(a1_rgb, 0.55)};
    color: {text_strong};
}}

QPushButton#TableStartBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {a1}, stop:1 {a2});
    color: #ffffff;
    border: 1px solid rgba(255, 255, 255, 0.35);
    border-radius: 7px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#TableStartBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {a1_hover}, stop:1 {a2_hover});
}}

QPushButton#TableStopBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(239, 68, 68, 0.90), stop:1 rgba(220, 38, 38, 0.90));
    color: #ffffff;
    border: 1px solid rgba(254, 202, 202, 0.35);
    border-radius: 7px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#TableStopBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #f87171, stop:1 #ef4444);
}}

/* ===== 主题预设卡片按钮 ===== */
QPushButton#PresetCard {{
    text-align: left;
    padding: 10px 12px;
    border-radius: 10px;
    background-color: {ghost_bg};
    border: 1px solid {border_soft};
    color: {text_strong};
}}

QPushButton#PresetCard:hover {{
    background-color: {_rgba(a1_rgb, 0.14)};
    border-color: {_rgba(a1_rgb, 0.50)};
}}

QPushButton#PresetCard[selected="true"] {{
    background-color: {_rgba(a1_rgb, 0.22)};
    border: 2px solid {a1};
}}

/* ===== 输入框 / 下拉框 ===== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {{
    background-color: {input_bg};
    border: 1px solid {border_soft};
    border-radius: 8px;
    padding: 6px 10px;
    color: {text_strong};
    selection-background-color: {a1};
    selection-color: #ffffff;
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1px solid {a1};
    background-color: {input_focus_bg};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox QAbstractItemView {{
    background-color: {dlg_bg};
    color: {text_strong};
    border: 1px solid {_rgba(a1_rgb, 0.40)};
    border-radius: 8px;
    selection-background-color: {_rgba(a1_rgb, 0.55)};
    selection-color: #ffffff;
    padding: 4px;
    outline: none;
}}

/* ===== 滑块 ===== */
QSlider::groove:horizontal {{
    height: 6px;
    border-radius: 3px;
    background: {border_soft};
}}

QSlider::sub-page:horizontal {{
    border-radius: 3px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {a1}, stop:1 {a2});
}}

QSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
    background: #ffffff;
    border: 2px solid {a1};
}}

QSlider::handle:horizontal:hover {{
    background: {a2};
}}

/* ===== 玻璃表格 ===== */
QTableWidget {{
    background-color: {card_bg};
    border: 1px solid {border_card};
    border-radius: 12px;
    gridline-color: {border_soft};
    selection-background-color: {_rgba(a1_rgb, 0.16)};
    selection-color: {text_strong};
    alternate-background-color: {table_alt};
    outline: none;
}}

QTableWidget::item {{
    padding: 6px 10px;
    border-bottom: 1px solid {border_soft};
}}

QTableWidget::item:hover {{
    background-color: {_rgba(a1_rgb, 0.09)};
}}

QHeaderView::section {{
    background-color: {table_hdr_bg};
    color: {text_muted};
    font-weight: 600;
    border: none;
    border-bottom: 1px solid {border_soft};
    padding: 10px 10px;
    font-size: 12px;
}}

QTableCornerButton::section {{
    background-color: {table_hdr_bg};
    border: none;
}}

/* ===== 列表与勾选框 ===== */
QListWidget {{
    background-color: {card_bg};
    border: 1px solid {border_card};
    border-radius: 10px;
    padding: 4px;
    outline: none;
}}

QListWidget::item {{
    padding: 7px 10px;
    border-radius: 6px;
}}

QListWidget::item:hover {{
    background-color: {ghost_bg};
}}

QListWidget::item:selected {{
    background-color: {_rgba(a1_rgb, 0.22)};
    color: {text_strong};
}}

QCheckBox {{
    spacing: 7px;
    color: {text_main};
    background: transparent;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid {border_soft};
    background-color: {input_bg};
}}

QCheckBox::indicator:hover {{
    border-color: {a1};
}}

QCheckBox::indicator:checked {{
    background-color: {a1};
    border-color: {a2};
}}

/* ===== 选项卡 & 分组框 ===== */
QTabWidget::pane {{
    border: 1px solid {border_card};
    border-radius: 10px;
    background-color: {card_bg};
    padding: 10px;
}}

QTabBar::tab {{
    background-color: {tab_bg};
    color: {text_muted};
    padding: 8px 18px;
    border: 1px solid {border_soft};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: {text_strong};
    background-color: {btn_hover};
}}

QTabBar::tab:selected {{
    background-color: {_rgba(a1_rgb, 0.18)};
    border-color: {_rgba(a1_rgb, 0.40)};
    color: {tab_sel_text};
    font-weight: 600;
}}

QGroupBox {{
    font-weight: 600;
    color: {accent_soft_text};
    background-color: {card_bg};
    border: 1px solid {border_card};
    border-radius: 12px;
    margin-top: 12px;
    padding: 14px 12px 12px 12px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 8px;
    background-color: transparent;
}}

QScrollArea {{
    background: transparent;
    border: none;
}}

QScrollArea > QWidget > QWidget {{
    background: transparent;
}}

/* ===== 右键/下拉菜单 ===== */
QMenu {{
    background-color: {menu_bg};
    border: 1px solid {_rgba(a1_rgb, 0.35)};
    border-radius: 10px;
    padding: 6px;
    color: {text_strong};
}}

QMenu::item {{
    padding: 7px 18px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    background-color: {_rgba(a1_rgb, 0.25)};
    color: {text_strong};
}}

QMenu::separator {{
    height: 1px;
    background: {border_soft};
    margin: 4px 8px;
}}

/* ===== 极简玻璃滚动条 ===== */
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 4px 2px;
}}
QScrollBar::handle:vertical {{
    background: rgba(148, 163, 184, 0.38);
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {_rgba(a1_rgb, 0.75)};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px 4px;
}}
QScrollBar::handle:horizontal {{
    background: rgba(148, 163, 184, 0.38);
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {_rgba(a1_rgb, 0.75)};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
"""


APP_STYLESHEET = build_stylesheet(DEFAULT_THEME_CONFIG)


def create_app_icon(
    size: int = 128,
    accent1: str = "#3b82f6",
    accent2: str = "#22d3ee",
    save_png: bool = False,
) -> QIcon:
    """绘制高质感霓虹玻璃盾牌图标"""
    ensure_dirs()
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(accent1))
    grad.setColorAt(1.0, QColor(accent2))
    path = QPainterPath()
    margin = size * 0.06
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    path.addRoundedRect(rect, size * 0.26, size * 0.26)
    p.fillPath(path, grad)

    gloss = QLinearGradient(0, margin, 0, size * 0.55)
    gloss.setColorAt(0.0, QColor(255, 255, 255, 95))
    gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
    gloss_path = QPainterPath()
    gloss_path.addRoundedRect(
        QRectF(margin + 2, margin + 2, size - 2 * margin - 4, (size - 2 * margin) * 0.48),
        size * 0.22,
        size * 0.22,
    )
    p.fillPath(gloss_path, gloss)

    pen = QPen(QColor(255, 255, 255, 90), max(2.0, size * 0.03))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    for scale in (0.72, 0.54):
        r = size * scale
        off = (size - r) / 2
        p.drawArc(QRectF(off, off, r, r), 35 * 16, 110 * 16)
        p.drawArc(QRectF(off, off, r, r), 215 * 16, 110 * 16)

    border_pen = QPen(QColor(255, 255, 255, 110), max(1.2, size * 0.018))
    p.setPen(border_pen)
    p.drawPath(path)

    font = QFont("Segoe UI", int(size * 0.34), QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "LY")
    p.end()

    if save_png:
        png_path = ASSETS_DIR / "lypower_icon.png"
        try:
            pm.save(str(png_path), "PNG")
        except Exception:
            pass
    return QIcon(pm)
