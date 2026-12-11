"""乐游指纹浏览器 (LYPOWER) 主窗口"""

from __future__ import annotations

import json
import os
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QPointF, QThread, Signal
from PySide6.QtGui import QAction, QColor, QCloseEvent, QPainter, QPaintEvent, QRadialGradient, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME_CN, APP_NAME_EN, APP_VERSION
from ..cdp_client import cdp_new_tab
from ..config import DATA_DIR, KERNELS_DIR, detect_kernels
from ..database import Database
from ..launcher import BrowserLauncher
from ..local_api import LocalAPIServer
from ..proxy_relay import check_proxy
from ..window_manager import (
    WindowSynchronizer,
    focus_window,
    minimize_all_windows,
    restore_all_windows,
    tile_windows_cascade,
    tile_windows_grid,
)
from .dialogs import CookieManagerDialog, ProfileEditDialog, ProxyBatchImportDialog
from .glass import apply_win11_glass
from .theme import (
    DEFAULT_THEME_CONFIG,
    THEME_PRESETS,
    build_stylesheet,
    create_app_icon,
    normalize_theme_config,
    resolve_theme_palette,
)


class BatchProxyTestWorker(QThread):
    progress = Signal(str, dict)
    finished_all = Signal(int)

    def __init__(self, proxies: List[Dict[str, Any]]) -> None:
        super().__init__()
        self.proxies = proxies

    def run(self) -> None:
        ok_cnt = 0
        for p in self.proxies:
            res = check_proxy(
                p["protocol"],
                p["host"],
                int(p["port"]),
                p.get("username", ""),
                p.get("password", ""),
                timeout=8,
            )
            if res.get("ok"):
                ok_cnt += 1
            self.progress.emit(p["id"], res)
        self.finished_all.emit(ok_cnt)


class MainWindow(QMainWindow):
    state_changed_signal = Signal(str, bool)

    def __init__(self) -> None:
        super().__init__()
        self.db = Database()
        self.launcher = BrowserLauncher(
            self.db,
            on_state_changed=lambda pid, running: self.state_changed_signal.emit(pid, running),
        )
        api_port = int(self.db.get_setting("api_port", "50325") or 50325)
        self.api_server = LocalAPIServer(self.db, self.launcher, port=api_port)
        self.syncer = WindowSynchronizer()
        self._proxy_worker: Optional[BatchProxyTestWorker] = None
        self._cached_kernels: Dict[str, Dict[str, str]] = detect_kernels(self.db.get_setting("fp_chromium_path", ""))

        self.app_icon = create_app_icon(128)
        self.setWindowIcon(self.app_icon)
        self.setWindowTitle(f"{APP_NAME_CN} · {APP_NAME_EN} v{APP_VERSION}")
        self.resize(1260, 790)
        self.setMinimumSize(1020, 660)
        self._glass_applied = False
        self.theme_cfg: Dict[str, Any] = self._load_theme_config()
        self._theme_pal: Dict[str, Any] = resolve_theme_palette(self.theme_cfg)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self.state_changed_signal.connect(self._on_profile_state_changed)

        self._build_ui()
        self._setup_tray()
        self._apply_theme(save=False)

        # 按设置自动启动 Local API
        if self.db.get_setting("api_enabled", "1") == "1":
            self.api_server.start(api_port)

        self._refresh_all()

    def _load_theme_config(self) -> Dict[str, Any]:
        raw = self.db.get_setting("theme_config_json", "")
        if raw:
            try:
                return normalize_theme_config(json.loads(raw))
            except Exception:
                pass
        # 兼容旧版 glass_mode 设置
        old_mode = self.db.get_setting("glass_mode", "acrylic")
        cfg = dict(DEFAULT_THEME_CONFIG)
        if old_mode in ("acrylic", "mica", "mica_alt", "none"):
            cfg["backdrop"] = old_mode
        return normalize_theme_config(cfg)

    def current_theme_palette(self) -> Dict[str, Any]:
        return self._theme_pal

    def _apply_theme(self, save: bool = True) -> None:
        self.theme_cfg = normalize_theme_config(self.theme_cfg)
        self._theme_pal = resolve_theme_palette(self.theme_cfg)
        pal = self._theme_pal

        # 全局应用动态样式表（主窗口、所有弹窗、菜单实时同步）
        qss = build_stylesheet(self.theme_cfg)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(qss)
        else:
            self.setStyleSheet(qss)

        # 整体窗口透明度
        self.setWindowOpacity(self.theme_cfg["window_opacity"] / 100.0)

        # 同步动态主题图标色
        themed_icon = create_app_icon(128, accent1=pal["accent1"], accent2=pal["accent2"])
        if hasattr(self, "logo_lbl"):
            self.logo_lbl.setPixmap(themed_icon.pixmap(36, 36))

        # 紧凑/舒适行高
        row_h = 42 if self.theme_cfg["compact_mode"] else 52
        if hasattr(self, "profile_table"):
            self.profile_table.verticalHeader().setDefaultSectionSize(row_h)
        if hasattr(self, "proxy_table"):
            self.proxy_table.verticalHeader().setDefaultSectionSize(max(38, row_h - 6))
        if hasattr(self, "ext_table"):
            self.ext_table.verticalHeader().setDefaultSectionSize(max(38, row_h - 6))

        # 更新侧边栏概览文字颜色以适配深/浅主题
        if hasattr(self, "lbl_stat_running"):
            strong = "#f1f5f9" if pal["is_dark"] else "#0f172a"
            muted = "#94a3b8" if pal["is_dark"] else "#475569"
            self.lbl_stat_running.setStyleSheet(f"color: {strong}; font-size: 12px; font-weight: 600; background: transparent;")
            self.lbl_stat_api.setStyleSheet(f"color: {muted}; font-size: 11px; background: transparent;")
            self.lbl_stat_kernel.setStyleSheet(f"color: {muted}; font-size: 11px; background: transparent;")

        # 动态刷新 Windows 11 原生 DWM 毛玻璃材质
        if self._glass_applied:
            apply_win11_glass(
                self,
                backdrop=self.theme_cfg["backdrop"],
                is_dark=bool(pal["is_dark"]),
                border_hex=pal["border_hex"],
            )

        # 同步主题页按钮选中态
        if hasattr(self, "_preset_buttons"):
            cur_key = self.theme_cfg["preset"]
            for k, btn in self._preset_buttons.items():
                btn.setProperty("selected", "true" if k == cur_key else "false")
                btn.style().unpolish(btn)
                btn.style().polish(btn)

        self.update()
        if save:
            self.db.set_setting("theme_config_json", json.dumps(self.theme_cfg, ensure_ascii=False))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._glass_applied:
            self._glass_applied = True
            pal = self._theme_pal
            apply_win11_glass(
                self,
                backdrop=self.theme_cfg["backdrop"],
                is_dark=bool(pal["is_dark"]),
                border_hex=pal["border_hex"],
            )

    def paintEvent(self, event: QPaintEvent) -> None:
        """绘制轻量级半透明玻璃底色与可选极光光晕，与 Windows 11 原生 DWM 毛玻璃硬件合成"""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        pal = self._theme_pal
        br, bg, bb = pal["base_rgb"]
        is_dark = bool(pal["is_dark"])

        # 关闭毛玻璃时强制使用 100% 不透明纯色底（最省 GPU）
        if self.theme_cfg["backdrop"] == "none":
            alpha = 255
        else:
            alpha = int(round(self.theme_cfg["bg_opacity"] * 2.55))

        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(br, bg, bb, alpha))

        # 可选极光折射光晕（关闭时跳过绘制，进一步降低资源占用）
        if self.theme_cfg.get("aurora_glow", True):
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            g1r, g1g, g1b = pal["glow1"]
            g2r, g2g, g2b = pal["glow2"]
            a_peak = 52 if is_dark else 36
            a_mid = 16 if is_dark else 12

            g1 = QRadialGradient(QPointF(w * 0.18, h * 0.12), max(w, h) * 0.55)
            g1.setColorAt(0.0, QColor(g1r, g1g, g1b, a_peak))
            g1.setColorAt(0.6, QColor(g1r, g1g, g1b, a_mid))
            g1.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(self.rect(), g1)

            g2 = QRadialGradient(QPointF(w * 0.88, h * 0.85), max(w, h) * 0.52)
            g2.setColorAt(0.0, QColor(g2r, g2g, g2b, a_peak - 6))
            g2.setColorAt(0.55, QColor(g2r, g2g, g2b, a_mid))
            g2.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(self.rect(), g2)
        p.end()

    # =========================================================================
    # 主框架布局
    # =========================================================================
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 左侧导航栏
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(216)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(14, 18, 14, 14)
        side_lay.setSpacing(6)

        brand_row = QHBoxLayout()
        self.logo_lbl = QLabel()
        self.logo_lbl.setPixmap(self.app_icon.pixmap(36, 36))
        brand_col = QVBoxLayout()
        brand_col.setSpacing(1)
        t_lbl = QLabel(APP_NAME_EN)
        t_lbl.setObjectName("BrandTitle")
        s_lbl = QLabel(f"{APP_NAME_CN} v{APP_VERSION}")
        s_lbl.setObjectName("BrandSub")
        brand_col.addWidget(t_lbl)
        brand_col.addWidget(s_lbl)
        brand_row.addWidget(self.logo_lbl)
        brand_row.addSpacing(6)
        brand_row.addLayout(brand_col)
        brand_row.addStretch()
        side_lay.addLayout(brand_row)
        side_lay.addSpacing(18)

        self.nav_buttons: List[QPushButton] = []
        nav_items = [
            ("🧭  环境管理", 0),
            ("🌐  代理管理", 1),
            ("🧩  扩展中心", 2),
            ("🪟  窗口同步", 3),
            ("⚡  Local API", 4),
            ("🎨  主题外观", 5),
            ("⚙️  内核与设置", 6),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
            side_lay.addWidget(btn)
            self.nav_buttons.append(btn)

        side_lay.addStretch()

        # 左下角状态概览卡片
        stats_card = QFrame()
        stats_card.setObjectName("SidebarStats")
        sc_lay = QVBoxLayout(stats_card)
        sc_lay.setContentsMargins(10, 10, 10, 10)
        sc_lay.setSpacing(4)
        self.lbl_stat_running = QLabel("运行中环境：0 个")
        self.lbl_stat_running.setStyleSheet("color: #e2e8f0; font-size: 12px; font-weight: 600;")
        self.lbl_stat_api = QLabel("Local API：已关闭")
        self.lbl_stat_api.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.lbl_stat_kernel = QLabel("内核：检测中...")
        self.lbl_stat_kernel.setStyleSheet("color: #94a3b8; font-size: 11px;")
        sc_lay.addWidget(self.lbl_stat_running)
        sc_lay.addWidget(self.lbl_stat_api)
        sc_lay.addWidget(self.lbl_stat_kernel)
        side_lay.addWidget(stats_card)

        root.addWidget(sidebar)

        # 右侧多页面堆叠区
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_profiles_page())
        self.stack.addWidget(self._build_proxies_page())
        self.stack.addWidget(self._build_extensions_page())
        self.stack.addWidget(self._build_sync_page())
        self.stack.addWidget(self._build_api_page())
        self.stack.addWidget(self._build_theme_page())
        self.stack.addWidget(self._build_settings_page())

        self._switch_page(0)

    def _switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for idx, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", "true" if idx == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 0:
            self._refresh_profiles()
        elif index == 1:
            self._refresh_proxies()
        elif index == 2:
            self._refresh_extensions()
        elif index == 3:
            self._refresh_sync_lists()
        elif index == 4:
            self._refresh_api_page()
        elif index == 5:
            self._refresh_theme_page()
        elif index == 6:
            self._refresh_settings_page()

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip(f"{APP_NAME_CN} ({APP_NAME_EN})")
        menu = QMenu()
        act_show = QAction("显示主界面", self)
        act_show.triggered.connect(self._restore_from_tray)
        act_tile = QAction("一键平铺所有窗口", self)
        act_tile.triggered.connect(self._tile_running_grid)
        act_quit = QAction("退出乐游指纹浏览器", self)
        act_quit.triggered.connect(self._quit_app)
        menu.addAction(act_show)
        menu.addAction(act_tile)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        self.tray.show()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    # =========================================================================
    # Page 0: 环境管理
    # =========================================================================
    def _build_profiles_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        # 标题行
        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t = QLabel("环境管理")
        t.setObjectName("PageTitle")
        s = QLabel("每个环境拥有完全独立的缓存目录、指纹参数与代理通道，数据全部保存在本地")
        s.setObjectName("PageSub")
        title_col.addWidget(t)
        title_col.addWidget(s)
        hdr.addLayout(title_col)
        hdr.addStretch()

        new_btn = QPushButton("＋ 新建环境")
        new_btn.setObjectName("PrimaryBtn")
        new_btn.setMinimumHeight(34)
        new_btn.clicked.connect(self._create_profile)
        imp_bak_btn = QPushButton("📦 导入备份")
        imp_bak_btn.setMinimumHeight(34)
        imp_bak_btn.clicked.connect(self._import_backup)
        hdr.addWidget(imp_bak_btn)
        hdr.addWidget(new_btn)
        lay.addLayout(hdr)

        # 筛选与批量工具栏
        bar_card = QFrame()
        bar_card.setObjectName("Card")
        bar = QHBoxLayout(bar_card)
        bar.setContentsMargins(12, 10, 12, 10)
        bar.setSpacing(8)

        self.filter_group_combo = QComboBox()
        self.filter_group_combo.setMinimumWidth(130)
        self.filter_group_combo.currentIndexChanged.connect(self._refresh_profiles)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索环境名称 / 备注 / 标签 / IP...")
        self.search_edit.setMaximumWidth(250)
        self.search_edit.textChanged.connect(self._refresh_profiles)

        grp_mgr_btn = QPushButton("管理分组")
        grp_mgr_btn.clicked.connect(self._manage_groups)

        btn_batch_start = QPushButton("▶ 批量启动")
        btn_batch_start.setObjectName("SuccessBtn")
        btn_batch_start.clicked.connect(self._batch_start_profiles)

        btn_batch_stop = QPushButton("■ 批量关闭")
        btn_batch_stop.clicked.connect(self._batch_stop_profiles)

        btn_tile = QPushButton("🪟 平铺窗口")
        btn_tile.clicked.connect(self._tile_running_grid)

        btn_batch_del = QPushButton("删除选中")
        btn_batch_del.clicked.connect(self._batch_delete_profiles)

        self.cb_select_all = QCheckBox("全选")
        self.cb_select_all.stateChanged.connect(self._toggle_select_all_profiles)

        bar.addWidget(self.cb_select_all)
        bar.addWidget(QLabel("分组："))
        bar.addWidget(self.filter_group_combo)
        bar.addWidget(grp_mgr_btn)
        bar.addWidget(self.search_edit)
        bar.addStretch()
        bar.addWidget(btn_batch_start)
        bar.addWidget(btn_batch_stop)
        bar.addWidget(btn_tile)
        bar.addWidget(btn_batch_del)
        lay.addWidget(bar_card)

        # 环境列表表格
        self.profile_table = QTableWidget(0, 7)
        self.profile_table.setHorizontalHeaderLabels([
            "选择", "序号 / 环境名称", "状态", "内核与指纹", "代理 / 出口", "备注", "操作"
        ])
        self.profile_table.setAlternatingRowColors(True)
        self.profile_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.profile_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.profile_table.verticalHeader().setVisible(False)
        self.profile_table.verticalHeader().setDefaultSectionSize(52)
        self.profile_table.cellDoubleClicked.connect(self._on_profile_double_clicked)

        hh = self.profile_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.profile_table.setColumnWidth(0, 42)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.profile_table.setColumnWidth(1, 185)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.profile_table.setColumnWidth(2, 108)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.profile_table.setColumnWidth(3, 175)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.profile_table.setColumnWidth(4, 155)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.profile_table.setColumnWidth(6, 260)

        lay.addWidget(self.profile_table, 1)
        return page

    def _reload_group_filter(self) -> None:
        cur = self.filter_group_combo.currentData()
        self.filter_group_combo.blockSignals(True)
        self.filter_group_combo.clear()
        self.filter_group_combo.addItem("全部分组", "all")
        for g in self.db.list_groups():
            self.filter_group_combo.addItem(g["name"], g["id"])
        idx = self.filter_group_combo.findData(cur)
        if idx >= 0:
            self.filter_group_combo.setCurrentIndex(idx)
        self.filter_group_combo.blockSignals(False)

    def _refresh_profiles(self) -> None:
        groups_map = {g["id"]: g["name"] for g in self.db.list_groups()}
        gid = self.filter_group_combo.currentData() or "all"
        kw = self.search_edit.text().strip()
        profiles = self.db.list_profiles(group_id=gid, keyword=kw)

        self.profile_table.setRowCount(0)
        self.profile_table.setRowCount(len(profiles))
        for row, p in enumerate(profiles):
            pid = p["id"]
            sess = self.launcher.get_session(pid)
            running = sess is not None

            # 列0：勾选框
            chk_wrap = QWidget()
            chk_wrap.setStyleSheet("background: transparent;")
            chk_lay = QHBoxLayout(chk_wrap)
            chk_lay.setContentsMargins(0, 0, 0, 0)
            chk_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chk = QCheckBox()
            chk.setProperty("profile_id", pid)
            chk_lay.addWidget(chk)
            self.profile_table.setCellWidget(row, 0, chk_wrap)

            # 列1：序号 + 名称 + 分组
            gname = groups_map.get(p["group_id"], "默认分组")
            name_item = QTableWidgetItem(f"#{p['serial_no']}  {p['name']}\n[{gname}]")
            name_item.setData(Qt.ItemDataRole.UserRole, pid)
            self.profile_table.setItem(row, 1, name_item)

            # 列2：玻璃胶囊状态徽章
            st_wrap = QWidget()
            st_wrap.setStyleSheet("background: transparent;")
            st_lay = QHBoxLayout(st_wrap)
            st_lay.setContentsMargins(6, 6, 6, 6)
            st_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pill = QLabel(f"● 运行 :{sess.cdp_port}" if running and sess else "● 已停止")
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if running:
                pill.setStyleSheet(
                    "color: #6ee7b7; background: rgba(16, 185, 129, 0.18); "
                    "border: 1px solid rgba(52, 211, 153, 0.40); "
                    "border-radius: 11px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
                )
            else:
                pill.setStyleSheet(
                    "color: #94a3b8; background: rgba(255, 255, 255, 0.06); "
                    "border: 1px solid rgba(255, 255, 255, 0.10); "
                    "border-radius: 11px; padding: 3px 10px; font-size: 11px;"
                )
            st_lay.addWidget(pill)
            self.profile_table.setCellWidget(row, 2, st_wrap)

            # 列3：内核与指纹
            fp = p["fingerprint"]
            klabel = {
                "auto": "自动优选",
                "fingerprint_chromium": "FP-Chromium",
                "chrome": "Chrome",
                "edge": "Edge",
                "custom": "自定义",
            }.get(p.get("kernel_type", "auto"), "自动")
            fp_summary = f"{klabel} | {fp.get('os', 'Win')} {fp.get('screen_width')}×{fp.get('screen_height')}\n{fp.get('timezone', '')} / Seed:{str(fp.get('seed', ''))[:6]}"
            self.profile_table.setItem(row, 3, QTableWidgetItem(fp_summary))

            # 列4：代理信息
            eff = self.db.resolve_effective_proxy(p)
            if not eff:
                px_text = "直连 (Direct)"
            else:
                auth_flag = "🔐" if (eff.get("username") or eff.get("password")) else ""
                px_text = f"{eff['protocol'].upper()} {auth_flag} {eff['host']}:{eff['port']}"
                if p.get("last_ip"):
                    px_text += f"\n{p['last_ip']} {p.get('last_country', '')}"
            self.profile_table.setItem(row, 4, QTableWidgetItem(px_text))

            # 列5：备注
            note_txt = p.get("notes") or p.get("tags") or "-"
            self.profile_table.setItem(row, 5, QTableWidgetItem(note_txt))

            # 列6：快捷操作按钮
            act_w = QWidget()
            act_w.setStyleSheet("background: transparent;")
            act_lay = QHBoxLayout(act_w)
            act_lay.setContentsMargins(4, 4, 4, 4)
            act_lay.setSpacing(4)

            if running:
                b_toggle = QPushButton("关闭")
                b_toggle.setObjectName("TableStopBtn")
                b_toggle.setFixedHeight(28)
                b_toggle.clicked.connect(lambda _=False, x=pid: self._stop_profile(x))
            else:
                b_toggle = QPushButton("启动")
                b_toggle.setObjectName("TableStartBtn")
                b_toggle.setFixedHeight(28)
                b_toggle.clicked.connect(lambda _=False, x=pid: self._start_profile(x))

            b_edit = QPushButton("编辑")
            b_edit.setObjectName("GhostBtn")
            b_edit.setFixedHeight(28)
            b_edit.clicked.connect(lambda _=False, x=pid: self._edit_profile(x))

            b_ck = QPushButton("Cookie")
            b_ck.setObjectName("GhostBtn")
            b_ck.setFixedHeight(28)
            b_ck.clicked.connect(lambda _=False, x=pid: self._open_cookie_dialog(x))

            b_more = QPushButton("更多▾")
            b_more.setObjectName("GhostBtn")
            b_more.setFixedHeight(28)
            b_more.clicked.connect(lambda _=False, x=pid, btn=b_more: self._show_profile_more_menu(x, btn))

            act_lay.addWidget(b_toggle)
            act_lay.addWidget(b_edit)
            act_lay.addWidget(b_ck)
            act_lay.addWidget(b_more)
            self.profile_table.setCellWidget(row, 6, act_w)

        self._update_sidebar_stats()

    def _toggle_select_all_profiles(self, state: int) -> None:
        checked = state == Qt.CheckState.Checked.value
        for row in range(self.profile_table.rowCount()):
            w = self.profile_table.cellWidget(row, 0)
            if w:
                chk = w.findChild(QCheckBox)
                if chk:
                    chk.setChecked(checked)

    def _selected_profile_ids(self) -> List[str]:
        ids: List[str] = []
        for row in range(self.profile_table.rowCount()):
            w = self.profile_table.cellWidget(row, 0)
            if w:
                chk = w.findChild(QCheckBox)
                if chk and chk.isChecked():
                    ids.append(chk.property("profile_id"))
        return ids

    def _on_profile_double_clicked(self, row: int, _col: int) -> None:
        it = self.profile_table.item(row, 1)
        if not it:
            return
        pid = it.data(Qt.ItemDataRole.UserRole)
        sess = self.launcher.get_session(pid)
        if sess:
            focus_window(sess.pid)
        else:
            self._start_profile(pid)

    def _create_profile(self) -> None:
        dlg = ProfileEditDialog(self.db, None, self)
        if dlg.exec():
            self._reload_group_filter()
            self._refresh_profiles()

    def _edit_profile(self, pid: str) -> None:
        prof = self.db.get_profile(pid)
        if not prof:
            return
        dlg = ProfileEditDialog(self.db, prof, self)
        if dlg.exec():
            self._reload_group_filter()
            self._refresh_profiles()

    def _start_profile(self, pid: str) -> None:
        try:
            self.launcher.start_profile(pid)
        except Exception as exc:
            QMessageBox.critical(self, "启动失败", str(exc))
        self._refresh_profiles()

    def _stop_profile(self, pid: str) -> None:
        self.launcher.stop_profile(pid)
        self._refresh_profiles()

    def _open_cookie_dialog(self, pid: str) -> None:
        dlg = CookieManagerDialog(self.db, self.launcher, pid, self)
        dlg.exec()

    def _show_profile_more_menu(self, pid: str, btn: QPushButton) -> None:
        menu = QMenu(self)
        sess = self.launcher.get_session(pid)
        if sess:
            a_focus = menu.addAction("🪟 置顶显示窗口")
            a_focus.triggered.connect(lambda: focus_window(sess.pid))
            a_check = menu.addAction("🔍 打开指纹检测页 (BrowserLeaks)")
            a_check.triggered.connect(lambda: cdp_new_tab(sess.cdp_port, "https://browserleaks.com/javascript"))
        a_clone_new = menu.addAction("📄 克隆环境（生成全新指纹）")
        a_clone_new.triggered.connect(lambda: self._clone_profile(pid, copy_data=False))
        a_clone_data = menu.addAction("📑 完整克隆（含本地缓存数据）")
        a_clone_data.triggered.connect(lambda: self._clone_profile(pid, copy_data=True))
        a_bak = menu.addAction("💾 导出备份为 ZIP")
        a_bak.triggered.connect(lambda: self._export_backup(pid))
        menu.addSeparator()
        a_del = menu.addAction("🗑 删除环境及本地数据")
        a_del.triggered.connect(lambda: self._delete_profile(pid))
        menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _clone_profile(self, pid: str, copy_data: bool) -> None:
        self.db.clone_profile(pid, copy_user_data=copy_data, new_fingerprint=True)
        self._refresh_profiles()

    def _export_backup(self, pid: str) -> None:
        prof = self.db.get_profile(pid)
        if not prof:
            return
        if self.launcher.is_running(pid):
            QMessageBox.warning(self, "提示", "建议先关闭运行中的环境再导出完整备份，避免缓存文件被占用。")
            return
        default_name = f"lypower_{prof['name']}.zip"
        dest, _ = QFileDialog.getSaveFileName(self, "导出环境备份", default_name, "ZIP Archive (*.zip)")
        if not dest:
            return
        try:
            out = self.db.export_profile_backup(pid, Path(dest), include_user_data=True)
            QMessageBox.information(self, "备份成功", f"环境已打包备份到：\n{out}")
        except Exception as exc:
            QMessageBox.critical(self, "备份失败", str(exc))

    def _import_backup(self) -> None:
        src, _ = QFileDialog.getOpenFileName(self, "导入环境备份 ZIP", "", "ZIP Archive (*.zip)")
        if not src:
            return
        try:
            created = self.db.import_profile_backup(Path(src))
            self._reload_group_filter()
            self._refresh_profiles()
            QMessageBox.information(self, "导入成功", f"已恢复环境：{created['name']}")
        except Exception as exc:
            QMessageBox.critical(self, "导入失败", str(exc))

    def _delete_profile(self, pid: str) -> None:
        prof = self.db.get_profile(pid)
        if not prof:
            return
        ans = QMessageBox.question(
            self,
            "确认删除",
            f"确定要删除环境「{prof['name']}」及其所有本地缓存和 Cookie 吗？此操作不可恢复。",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.launcher.stop_profile(pid)
            self.db.delete_profile(pid, remove_data_dir=True)
            self._refresh_profiles()

    def _batch_start_profiles(self) -> None:
        ids = self._selected_profile_ids()
        if not ids:
            QMessageBox.information(self, "提示", "请先勾选要启动的环境。")
            return
        for pid in ids:
            try:
                self.launcher.start_profile(pid)
            except Exception as exc:
                QMessageBox.warning(self, "启动异常", f"环境 {pid} 启动失败：{exc}")
        self._refresh_profiles()

    def _batch_stop_profiles(self) -> None:
        ids = self._selected_profile_ids()
        if not ids:
            # 未勾选时询问是否关闭全部运行中的环境
            sessions = self.launcher.list_sessions()
            if not sessions:
                return
            if QMessageBox.question(self, "批量关闭", f"未勾选特定环境，是否关闭当前全部 {len(sessions)} 个运行中的窗口？") == QMessageBox.StandardButton.Yes:
                self.launcher.stop_all()
        else:
            for pid in ids:
                self.launcher.stop_profile(pid)
        self._refresh_profiles()

    def _batch_delete_profiles(self) -> None:
        ids = self._selected_profile_ids()
        if not ids:
            QMessageBox.information(self, "提示", "请先勾选要删除的环境。")
            return
        if QMessageBox.question(self, "批量删除", f"确定删除选中的 {len(ids)} 个环境及本地数据吗？") != QMessageBox.StandardButton.Yes:
            return
        for pid in ids:
            self.launcher.stop_profile(pid)
            self.db.delete_profile(pid, remove_data_dir=True)
        self._refresh_profiles()

    def _manage_groups(self) -> None:
        menu = QMenu(self)
        a_add = menu.addAction("➕ 新建分组")
        a_add.triggered.connect(self._add_group_dialog)
        for g in self.db.list_groups():
            if g["id"] != "default":
                act = menu.addAction(f"🗑 删除分组：{g['name']}")
                act.triggered.connect(lambda _=False, gid=g["id"]: self._delete_group(gid))
        menu.exec(self.cursor().pos())

    def _add_group_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "新建分组", "分组名称：")
        if ok and name.strip():
            try:
                self.db.create_group(name.strip())
                self._reload_group_filter()
            except Exception as exc:
                QMessageBox.warning(self, "提示", f"创建失败：{exc}")

    def _delete_group(self, gid: str) -> None:
        self.db.delete_group(gid)
        self._reload_group_filter()
        self._refresh_profiles()

    # =========================================================================
    # Page 1: 代理管理
    # =========================================================================
    def _build_proxies_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        tc = QVBoxLayout()
        t = QLabel("代理管理")
        t.setObjectName("PageTitle")
        s = QLabel("支持 HTTP / HTTPS / SOCKS5 含账号密码代理，内置异步中转自动免弹窗、防本地 DNS 泄漏")
        s.setObjectName("PageSub")
        tc.addWidget(t)
        tc.addWidget(s)
        hdr.addLayout(tc)
        hdr.addStretch()

        self.btn_test_all_proxies = QPushButton("🔍 一键全部测速")
        self.btn_test_all_proxies.setObjectName("SuccessBtn")
        self.btn_test_all_proxies.clicked.connect(self._test_all_proxies)
        btn_add_px = QPushButton("＋ 添加 / 批量导入代理")
        btn_add_px.setObjectName("PrimaryBtn")
        btn_add_px.clicked.connect(self._open_proxy_import)
        hdr.addWidget(self.btn_test_all_proxies)
        hdr.addWidget(btn_add_px)
        lay.addLayout(hdr)

        self.proxy_table = QTableWidget(0, 7)
        self.proxy_table.setHorizontalHeaderLabels([
            "名称", "协议", "代理地址", "认证", "出口 IP / 地区", "时区 / 延迟", "操作"
        ])
        self.proxy_table.setAlternatingRowColors(True)
        self.proxy_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.proxy_table.verticalHeader().setVisible(False)
        self.proxy_table.verticalHeader().setDefaultSectionSize(42)
        hh = self.proxy_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.proxy_table.setColumnWidth(0, 150)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.proxy_table.setColumnWidth(1, 75)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.proxy_table.setColumnWidth(3, 65)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.proxy_table.setColumnWidth(4, 180)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        self.proxy_table.setColumnWidth(5, 160)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.proxy_table.setColumnWidth(6, 130)
        lay.addWidget(self.proxy_table, 1)
        return page

    def _refresh_proxies(self) -> None:
        proxies = self.db.list_proxies()
        self.proxy_table.setRowCount(0)
        self.proxy_table.setRowCount(len(proxies))
        for r, p in enumerate(proxies):
            pid = p["id"]
            self.proxy_table.setItem(r, 0, QTableWidgetItem(p["name"]))
            self.proxy_table.setItem(r, 1, QTableWidgetItem(p["protocol"].upper()))
            self.proxy_table.setItem(r, 2, QTableWidgetItem(f"{p['host']}:{p['port']}"))
            has_auth = "🔐 有" if (p.get("username") or p.get("password")) else "无"
            self.proxy_table.setItem(r, 3, QTableWidgetItem(has_auth))
            ip_geo = f"{p['last_ip']} ({p['last_country']})" if p.get("last_ip") else "未检测"
            self.proxy_table.setItem(r, 4, QTableWidgetItem(ip_geo))
            lat = p.get("last_latency_ms", -1)
            tz_lat = f"{p.get('last_timezone', '-')}\n{lat} ms" if lat >= 0 else "-"
            lat_item = QTableWidgetItem(tz_lat)
            if 0 <= lat < 400:
                lat_item.setForeground(QColor("#34d399"))
            elif lat >= 400:
                lat_item.setForeground(QColor("#fbbf24"))
            self.proxy_table.setItem(r, 5, lat_item)

            w = QWidget()
            w.setStyleSheet("background: transparent;")
            hl = QHBoxLayout(w)
            hl.setContentsMargins(4, 4, 4, 4)
            hl.setSpacing(4)
            b_test = QPushButton("检测")
            b_test.setObjectName("GhostBtn")
            b_test.clicked.connect(lambda _=False, item=p: self._test_single_proxy(item))
            b_del = QPushButton("删除")
            b_del.setObjectName("GhostBtn")
            b_del.clicked.connect(lambda _=False, x=pid: self._delete_proxy(x))
            hl.addWidget(b_test)
            hl.addWidget(b_del)
            self.proxy_table.setCellWidget(r, 6, w)

    def _open_proxy_import(self) -> None:
        if ProxyBatchImportDialog(self.db, self).exec():
            self._refresh_proxies()

    def _test_single_proxy(self, proxy_item: Dict[str, Any]) -> None:
        self._run_proxy_batch([proxy_item])

    def _test_all_proxies(self) -> None:
        proxies = self.db.list_proxies()
        if not proxies:
            QMessageBox.information(self, "提示", "代理池为空，请先导入代理。")
            return
        self._run_proxy_batch(proxies)

    def _run_proxy_batch(self, items: List[Dict[str, Any]]) -> None:
        if self._proxy_worker and self._proxy_worker.isRunning():
            return
        self.btn_test_all_proxies.setEnabled(False)
        self.btn_test_all_proxies.setText("⏳ 检测中...")
        self._proxy_worker = BatchProxyTestWorker(items)
        self._proxy_worker.progress.connect(self._on_proxy_progress)
        self._proxy_worker.finished_all.connect(self._on_proxy_batch_done)
        self._proxy_worker.start()

    def _on_proxy_progress(self, proxy_id: str, res: Dict[str, Any]) -> None:
        if res.get("ok"):
            self.db.update_proxy_check_result(proxy_id, res)
        self._refresh_proxies()

    def _on_proxy_batch_done(self, ok_cnt: int) -> None:
        self.btn_test_all_proxies.setEnabled(True)
        self.btn_test_all_proxies.setText("🔍 一键全部测速")
        self._refresh_proxies()
        self.statusBar().showMessage(f"代理检测完成，可用 {ok_cnt} 条", 4000)

    def _delete_proxy(self, pid: str) -> None:
        self.db.delete_proxy(pid)
        self._refresh_proxies()

    # =========================================================================
    # Page 2: 扩展中心
    # =========================================================================
    def _build_extensions_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        tc = QVBoxLayout()
        t = QLabel("扩展中心")
        t.setObjectName("PageTitle")
        s = QLabel("添加解压后的 Chrome 扩展目录（包含 manifest.json），可一键批量预装到任意指纹环境")
        s.setObjectName("PageSub")
        tc.addWidget(t)
        tc.addWidget(s)
        hdr.addLayout(tc)
        hdr.addStretch()

        add_ext_btn = QPushButton("＋ 添加本地扩展文件夹")
        add_ext_btn.setObjectName("PrimaryBtn")
        add_ext_btn.clicked.connect(self._add_extension_folder)
        hdr.addWidget(add_ext_btn)
        lay.addLayout(hdr)

        self.ext_table = QTableWidget(0, 4)
        self.ext_table.setHorizontalHeaderLabels(["扩展名称", "本地目录", "新建环境默认预装", "操作"])
        self.ext_table.setAlternatingRowColors(True)
        self.ext_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ext_table.verticalHeader().setVisible(False)
        self.ext_table.verticalHeader().setDefaultSectionSize(42)
        hh = self.ext_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.ext_table.setColumnWidth(0, 200)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.ext_table.setColumnWidth(2, 130)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.ext_table.setColumnWidth(3, 120)
        lay.addWidget(self.ext_table, 1)
        return page

    def _refresh_extensions(self) -> None:
        exts = self.db.list_extensions()
        self.ext_table.setRowCount(0)
        self.ext_table.setRowCount(len(exts))
        for r, e in enumerate(exts):
            eid = e["id"]
            self.ext_table.setItem(r, 0, QTableWidgetItem(e["name"]))
            self.ext_table.setItem(r, 1, QTableWidgetItem(e["path"]))

            chk_w = QWidget()
            chk_w.setStyleSheet("background: transparent;")
            cl = QHBoxLayout(chk_w)
            cl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cl.setContentsMargins(0, 0, 0, 0)
            cb = QCheckBox()
            cb.setChecked(bool(e.get("enabled_by_default")))
            cb.stateChanged.connect(lambda st, x=eid: self.db.toggle_extension_default(x, st == Qt.CheckState.Checked.value))
            cl.addWidget(cb)
            self.ext_table.setCellWidget(r, 2, chk_w)

            act_w = QWidget()
            act_w.setStyleSheet("background: transparent;")
            al = QHBoxLayout(act_w)
            al.setContentsMargins(4, 4, 4, 4)
            b_del = QPushButton("移除")
            b_del.setObjectName("GhostBtn")
            b_del.clicked.connect(lambda _=False, x=eid: self._delete_extension(x))
            al.addWidget(b_del)
            self.ext_table.setCellWidget(r, 3, act_w)

    def _add_extension_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择包含 manifest.json 的扩展目录")
        if not folder:
            return
        mfile = Path(folder) / "manifest.json"
        if not mfile.is_file():
            QMessageBox.warning(self, "无效扩展", "所选目录中未找到 manifest.json，请先将 CRX/ZIP 解压到文件夹。")
            return
        name = Path(folder).name
        try:
            meta = json.loads(mfile.read_text(encoding="utf-8", errors="ignore"))
            raw_name = meta.get("name", "")
            if raw_name and not raw_name.startswith("__MSG_"):
                name = raw_name
        except Exception:
            pass
        self.db.add_extension(name, folder, enabled_by_default=True)
        self._refresh_extensions()

    def _delete_extension(self, eid: str) -> None:
        self.db.delete_extension(eid)
        self._refresh_extensions()

    # =========================================================================
    # Page 3: 窗口排布与同步
    # =========================================================================
    def _build_sync_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        t = QLabel("多窗口平铺与实时同步")
        t.setObjectName("PageTitle")
        s = QLabel("一键自动排列多个运行中的浏览器窗口，并支持 1 控 N 实时键鼠同步与动作广播")
        s.setObjectName("PageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        # 排布卡片
        tile_box = QGroupBox("窗口自动排布（Windows 原生 API）")
        tile_lay = QHBoxLayout(tile_box)
        b_grid = QPushButton("⊞ 自动网格平铺")
        b_grid.setObjectName("PrimaryBtn")
        b_grid.clicked.connect(lambda: self._tile_running_grid(0))
        b_2col = QPushButton("2 列平铺")
        b_2col.clicked.connect(lambda: self._tile_running_grid(2))
        b_3col = QPushButton("3 列平铺")
        b_3col.clicked.connect(lambda: self._tile_running_grid(3))
        b_casc = QPushButton("❐ 层叠排列")
        b_casc.clicked.connect(self._tile_cascade)
        b_rest = QPushButton("全部还原")
        b_rest.clicked.connect(lambda: restore_all_windows([s.pid for s in self.launcher.list_sessions()]))
        b_min = QPushButton("全部最小化")
        b_min.clicked.connect(lambda: minimize_all_windows([s.pid for s in self.launcher.list_sessions()]))
        for b in (b_grid, b_2col, b_3col, b_casc, b_rest, b_min):
            tile_lay.addWidget(b)
        tile_lay.addStretch()
        lay.addWidget(tile_box)

        # 实时键鼠同步卡片
        sync_box = QGroupBox("主控 -> 受控 实时键鼠同步（基于比例坐标 + CDP 派发，不抢焦点）")
        sync_lay = QVBoxLayout(sync_box)

        top_sync = QHBoxLayout()
        top_sync.addWidget(QLabel("主控窗口 (Master)："))
        self.sync_master_combo = QComboBox()
        self.sync_master_combo.setMinimumWidth(240)
        b_ref = QPushButton("刷新运行中窗口")
        b_ref.clicked.connect(self._refresh_sync_lists)
        self.btn_toggle_sync = QPushButton("▶ 开启实时键鼠同步")
        self.btn_toggle_sync.setObjectName("SuccessBtn")
        self.btn_toggle_sync.clicked.connect(self._toggle_realtime_sync)
        top_sync.addWidget(self.sync_master_combo)
        top_sync.addWidget(b_ref)
        top_sync.addSpacing(12)
        top_sync.addWidget(self.btn_toggle_sync)
        top_sync.addStretch()
        sync_lay.addLayout(top_sync)

        self.sync_status_lbl = QLabel("当前状态：未开启同步。请先启动至少 2 个环境，选择主控窗口并勾选下方受控窗口。")
        self.sync_status_lbl.setStyleSheet(
            "color: #94a3b8; padding: 8px 12px; background: rgba(255, 255, 255, 0.05); "
            "border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px;"
        )
        sync_lay.addWidget(self.sync_status_lbl)

        sync_lay.addWidget(QLabel("勾选受控窗口 (Slaves)："))
        self.sync_slaves_list = QListWidget()
        self.sync_slaves_list.setMaximumHeight(170)
        sync_lay.addWidget(self.sync_slaves_list)
        lay.addWidget(sync_box)

        # 一键动作广播卡片
        bc_box = QGroupBox("快捷动作广播（一键群控所有勾选窗口 + 主控窗口）")
        bc_lay = QVBoxLayout(bc_box)

        url_row = QHBoxLayout()
        self.bc_url_edit = QLineEdit()
        self.bc_url_edit.setPlaceholderText("输入要同步打开的网址，例如：https://browserleaks.com/javascript")
        b_go = QPushButton("同步跳转")
        b_go.setObjectName("PrimaryBtn")
        b_go.clicked.connect(lambda: self._broadcast("navigate", self.bc_url_edit.text().strip()))
        b_newtab = QPushButton("同步新标签页打开")
        b_newtab.clicked.connect(lambda: self._broadcast("new_tab", self.bc_url_edit.text().strip()))
        url_row.addWidget(self.bc_url_edit, 1)
        url_row.addWidget(b_go)
        url_row.addWidget(b_newtab)
        bc_lay.addLayout(url_row)

        txt_row = QHBoxLayout()
        self.bc_text_edit = QLineEdit()
        self.bc_text_edit.setPlaceholderText("输入要同步群发到当前焦点的文本内容...")
        b_send_txt = QPushButton("同步输入文本")
        b_send_txt.clicked.connect(lambda: self._broadcast("text", self.bc_text_edit.text()))
        b_reload = QPushButton("🔄 同步刷新")
        b_reload.clicked.connect(lambda: self._broadcast("reload"))
        b_back = QPushButton("⬅ 同步后退")
        b_back.clicked.connect(lambda: self._broadcast("back"))
        b_fwd = QPushButton("➡ 同步前进")
        b_fwd.clicked.connect(lambda: self._broadcast("forward"))
        txt_row.addWidget(self.bc_text_edit, 1)
        txt_row.addWidget(b_send_txt)
        txt_row.addWidget(b_reload)
        txt_row.addWidget(b_back)
        txt_row.addWidget(b_fwd)
        bc_lay.addLayout(txt_row)

        lay.addWidget(bc_box)
        lay.addStretch()
        return page

    def _refresh_sync_lists(self) -> None:
        sessions = self.launcher.list_sessions()
        prev_master = self.sync_master_combo.currentData()
        self.sync_master_combo.clear()
        self.sync_slaves_list.clear()

        for s in sessions:
            label = f"{s.profile_name} (PID:{s.pid} / CDP:{s.cdp_port})"
            self.sync_master_combo.addItem(label, s.profile_id)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, s.profile_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.sync_slaves_list.addItem(item)

        if prev_master:
            idx = self.sync_master_combo.findData(prev_master)
            if idx >= 0:
                self.sync_master_combo.setCurrentIndex(idx)

    def _toggle_realtime_sync(self) -> None:
        if self.syncer.active:
            self.syncer.stop_realtime_sync()
            self.btn_toggle_sync.setText("▶ 开启实时键鼠同步")
            self.btn_toggle_sync.setObjectName("SuccessBtn")
            self.btn_toggle_sync.style().unpolish(self.btn_toggle_sync)
            self.btn_toggle_sync.style().polish(self.btn_toggle_sync)
            self.sync_status_lbl.setStyleSheet(
                "color: #94a3b8; padding: 8px 12px; background: rgba(255, 255, 255, 0.05); "
                "border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px;"
            )
            self.sync_status_lbl.setText("当前状态：已停止实时同步。")
            return

        master_id = self.sync_master_combo.currentData()
        if not master_id:
            QMessageBox.information(self, "提示", "请先启动至少 2 个浏览器环境。")
            return
        master_sess = self.launcher.get_session(master_id)
        if not master_sess:
            QMessageBox.warning(self, "提示", "主控环境未运行。")
            return

        slave_ports: List[int] = []
        for i in range(self.sync_slaves_list.count()):
            it = self.sync_slaves_list.item(i)
            pid = it.data(Qt.ItemDataRole.UserRole)
            if pid != master_id and it.checkState() == Qt.CheckState.Checked:
                ss = self.launcher.get_session(pid)
                if ss:
                    slave_ports.append(ss.cdp_port)

        ok, msg = self.syncer.start_realtime_sync(master_sess.pid, slave_ports)
        if not ok:
            QMessageBox.warning(self, "无法开启同步", msg)
            return
        self.btn_toggle_sync.setText("■ 停止实时同步")
        self.btn_toggle_sync.setObjectName("DangerBtn")
        self.btn_toggle_sync.style().unpolish(self.btn_toggle_sync)
        self.btn_toggle_sync.style().polish(self.btn_toggle_sync)
        self.sync_status_lbl.setStyleSheet(
            "color: #6ee7b7; padding: 8px 12px; background: rgba(16, 185, 129, 0.16); "
            "border: 1px solid rgba(52, 211, 153, 0.35); border-radius: 8px;"
        )
        self.sync_status_lbl.setText(f"🟢 {msg}（在主控窗口内点击、滚动、打字将实时同步到受控窗口）")

    def _broadcast(self, action: str, arg: str = "") -> None:
        ports: List[int] = []
        for i in range(self.sync_slaves_list.count()):
            it = self.sync_slaves_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                ss = self.launcher.get_session(it.data(Qt.ItemDataRole.UserRole))
                if ss:
                    ports.append(ss.cdp_port)
        if not ports:
            QMessageBox.information(self, "提示", "请先启动环境并在上方列表中勾选窗口。")
            return
        if action in ("navigate", "text") and not arg:
            return
        cnt = self.syncer.broadcast_action(ports, action, arg)
        self.statusBar().showMessage(f"已向 {cnt} 个窗口广播动作：{action}", 3000)

    def _tile_running_grid(self, cols: int = 0) -> None:
        pids = [s.pid for s in self.launcher.list_sessions()]
        if not pids:
            QMessageBox.information(self, "提示", "当前没有运行中的浏览器窗口。")
            return
        n = tile_windows_grid(pids, cols=cols)
        self.statusBar().showMessage(f"已网格平铺 {n} 个浏览器窗口", 3000)

    def _tile_cascade(self) -> None:
        pids = [s.pid for s in self.launcher.list_sessions()]
        if not pids:
            return
        n = tile_windows_cascade(pids)
        self.statusBar().showMessage(f"已层叠排列 {n} 个浏览器窗口", 3000)

    # =========================================================================
    # Page 4: Local API 与自动化
    # =========================================================================
    def _build_api_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        t = QLabel("Local API 与自动化 (CDP / Playwright / Selenium)")
        t.setObjectName("PageTitle")
        s = QLabel("所有接口仅监听 127.0.0.1 本机地址，可随时通过脚本批量启停环境、读写 Cookie 与接管浏览器")
        s.setObjectName("PageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        cl = QHBoxLayout(ctrl_card)
        cl.setContentsMargins(14, 12, 14, 12)
        self.api_status_lbl = QLabel("状态：...")
        self.api_port_spin = QSpinBox()
        self.api_port_spin.setRange(1024, 65535)
        self.api_port_spin.setValue(int(self.db.get_setting("api_port", "50325") or 50325))
        self.btn_api_toggle = QPushButton("重启 / 应用端口")
        self.btn_api_toggle.setObjectName("PrimaryBtn")
        self.btn_api_toggle.clicked.connect(self._apply_api_settings)
        self.btn_api_stop = QPushButton("停止 API")
        self.btn_api_stop.clicked.connect(self._stop_api_service)
        cl.addWidget(self.api_status_lbl)
        cl.addStretch()
        cl.addWidget(QLabel("本地端口："))
        cl.addWidget(self.api_port_spin)
        cl.addWidget(self.btn_api_toggle)
        cl.addWidget(self.btn_api_stop)
        lay.addWidget(ctrl_card)

        code_box = QGroupBox("Playwright / Selenium 快速接入代码示例（选择环境自动生成）")
        cb_lay = QVBoxLayout(code_box)
        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel("选择环境："))
        self.api_profile_combo = QComboBox()
        self.api_profile_combo.setMinimumWidth(260)
        self.api_profile_combo.currentIndexChanged.connect(self._update_api_snippet)
        b_copy_code = QPushButton("📋 复制示例代码")
        b_copy_code.clicked.connect(lambda: QApplication.clipboard().setText(self.api_code_edit.toPlainText()))
        sel_row.addWidget(self.api_profile_combo)
        sel_row.addWidget(b_copy_code)
        sel_row.addStretch()
        cb_lay.addLayout(sel_row)

        self.api_code_edit = QPlainTextEdit()
        self.api_code_edit.setReadOnly(True)
        self.api_code_edit.setStyleSheet("font-family: Consolas, monospace; font-size: 12px; background: #0f172a; color: #e2e8f0;")
        cb_lay.addWidget(self.api_code_edit, 1)
        lay.addWidget(code_box, 1)
        return page

    def _refresh_api_page(self) -> None:
        if self.api_server.running:
            self.api_status_lbl.setText(f"🟢 Local API 运行中：http://127.0.0.1:{self.api_server.port}")
            self.api_status_lbl.setStyleSheet("color: #34d399; font-weight: 600; background: transparent;")
        else:
            self.api_status_lbl.setText("⚪ Local API 已停止")
            self.api_status_lbl.setStyleSheet("color: #94a3b8; font-weight: 600; background: transparent;")

        cur = self.api_profile_combo.currentData()
        self.api_profile_combo.blockSignals(True)
        self.api_profile_combo.clear()
        for p in self.db.list_profiles():
            self.api_profile_combo.addItem(f"#{p['serial_no']} {p['name']} ({p['id']})", p["id"])
        idx = self.api_profile_combo.findData(cur)
        if idx >= 0:
            self.api_profile_combo.setCurrentIndex(idx)
        self.api_profile_combo.blockSignals(False)
        self._update_api_snippet()
        self._update_sidebar_stats()

    def _update_api_snippet(self) -> None:
        pid = self.api_profile_combo.currentData() or "<profile_id>"
        port = self.api_server.port
        snippet = f"""# === 乐游指纹浏览器 (LYPOWER) Local API 自动化示例 ===
# 接口列表:
#   GET    http://127.0.0.1:{port}/api/v1/health
#   GET    http://127.0.0.1:{port}/api/v1/profiles
#   POST   http://127.0.0.1:{port}/api/v1/profiles/<id>/start
#   POST   http://127.0.0.1:{port}/api/v1/profiles/<id>/stop
#   GET    http://127.0.0.1:{port}/api/v1/profiles/<id>/cookies
#   POST   http://127.0.0.1:{port}/api/v1/profiles/<id>/cookies
#   POST   http://127.0.0.1:{port}/api/v1/windows/tile

import requests
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:{port}/api/v1"
PROFILE_ID = "{pid}"

# 1. 通过 Local API 启动指定指纹环境（绕过系统代理）
s = requests.Session()
s.trust_env = False
resp = s.post(f"{{API}}/profiles/{{PROFILE_ID}}/start").json()
ws_url = resp["data"]["ws_endpoint"]
cdp_http = resp["data"]["http_endpoint"]
print("CDP 地址:", cdp_http)

# 2. 使用 Playwright 接管该指纹浏览器窗口
with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp(cdp_http)
    ctx = browser.contexts[0]
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://browserleaks.com/javascript")
    print("页面标题:", page.title())
    # 注意：自动化结束后不要调用 browser.close()，如需关闭窗口调用下方 stop 接口：
    # s.post(f"{{API}}/profiles/{{PROFILE_ID}}/stop")
"""
        self.api_code_edit.setPlainText(snippet)

    def _apply_api_settings(self) -> None:
        port = self.api_port_spin.value()
        self.db.set_setting("api_port", str(port))
        self.db.set_setting("api_enabled", "1")
        ok, msg = self.api_server.start(port)
        if not ok:
            QMessageBox.warning(self, "启动失败", msg)
        self._refresh_api_page()

    def _stop_api_service(self) -> None:
        self.api_server.stop()
        self.db.set_setting("api_enabled", "0")
        self._refresh_api_page()

    # =========================================================================
    # Page 5: 主题与毛玻璃外观工坊
    # =========================================================================
    def _build_theme_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(14)

        hdr = QHBoxLayout()
        tc = QVBoxLayout()
        t = QLabel("主题与毛玻璃设置")
        t.setObjectName("PageTitle")
        s = QLabel("所有毛玻璃特效均由 Windows 11 GPU 原生 DWM 硬件合成，零额外 CPU 占用，所有调节实时生效")
        s.setObjectName("PageSub")
        tc.addWidget(t)
        tc.addWidget(s)
        hdr.addLayout(tc)
        hdr.addStretch()

        b_reset = QPushButton("↺ 恢复默认主题")
        b_reset.clicked.connect(self._reset_theme_defaults)
        hdr.addWidget(b_reset)
        lay.addLayout(hdr)

        # 1. 预设主题网格（3×2）
        preset_box = QGroupBox("精选玻璃主题预设（点击即刻切换）")
        grid = QGridLayout(preset_box)
        grid.setSpacing(10)
        self._preset_buttons: Dict[str, QPushButton] = {}

        for idx, (key, meta) in enumerate(THEME_PRESETS.items()):
            btn = QPushButton()
            btn.setObjectName("PresetCard")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(74)
            btn.clicked.connect(lambda _=False, k=key: self._select_theme_preset(k))

            bl = QVBoxLayout(btn)
            bl.setContentsMargins(10, 8, 10, 8)
            bl.setSpacing(5)

            # 顶部渐变色条预览
            bar = QFrame()
            bar.setFixedHeight(8)
            bar.setStyleSheet(
                f"border-radius: 4px; border: none; "
                f"background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {meta['accent1']}, stop:1 {meta['accent2']});"
            )
            bl.addWidget(bar)

            mode_tag = "亮色" if not meta["is_dark"] else "深色"
            name_lbl = QLabel(f"{meta['name']}  ·  {mode_tag}")
            name_lbl.setStyleSheet("font-weight: 700; font-size: 13px; background: transparent;")
            desc_lbl = QLabel(meta["desc"])
            desc_lbl.setStyleSheet("font-size: 11px; opacity: 0.78; background: transparent;")
            bl.addWidget(name_lbl)
            bl.addWidget(desc_lbl)

            self._preset_buttons[key] = btn
            grid.addWidget(btn, idx // 3, idx % 3)

        lay.addWidget(preset_box)

        # 2. 自定义强调色 + 毛玻璃与透明度滑块
        ctrl_box = QGroupBox("毛玻璃材质、透明度与自定义配色（实时预览）")
        form = QFormLayout(ctrl_box)
        form.setSpacing(12)

        # 自定义主题色
        acc_row = QHBoxLayout()
        self.accent_preview = QFrame()
        self.accent_preview.setFixedSize(28, 28)
        self.accent_hex_lbl = QLabel("使用预设默认色")
        self.accent_hex_lbl.setStyleSheet("background: transparent;")
        b_pick_color = QPushButton("🎨 选择自定义主题色")
        b_pick_color.setObjectName("PrimaryBtn")
        b_pick_color.clicked.connect(self._pick_custom_accent)
        b_clear_color = QPushButton("清除自定义色")
        b_clear_color.clicked.connect(self._clear_custom_accent)
        acc_row.addWidget(self.accent_preview)
        acc_row.addWidget(self.accent_hex_lbl)
        acc_row.addSpacing(8)
        acc_row.addWidget(b_pick_color)
        acc_row.addWidget(b_clear_color)
        acc_row.addStretch()
        form.addRow("自定义强调色：", acc_row)

        # 毛玻璃材质
        self.theme_backdrop_combo = QComboBox()
        self.theme_backdrop_combo.addItem("通透亚克力毛玻璃 (Win11 Acrylic，模糊质感最强)", "acrylic")
        self.theme_backdrop_combo.addItem("柔和云母 (Win11 Mica，随桌面壁纸变色)", "mica")
        self.theme_backdrop_combo.addItem("丝滑标签云母 (Win11 Mica Alt，质感更深邃)", "mica_alt")
        self.theme_backdrop_combo.addItem("纯色极速模式 (关闭毛玻璃，最省 GPU 资源)", "none")
        self.theme_backdrop_combo.currentIndexChanged.connect(self._on_theme_control_changed)
        form.addRow("毛玻璃效果：", self.theme_backdrop_combo)

        # 背景玻璃不透明度
        bg_row = QHBoxLayout()
        self.sl_bg_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_bg_opacity.setRange(45, 100)
        self.sl_bg_opacity.valueChanged.connect(self._on_bg_opacity_live)
        self.sl_bg_opacity.sliderReleased.connect(self._save_theme_config)
        self.lbl_bg_opacity = QLabel("70%")
        self.lbl_bg_opacity.setFixedWidth(52)
        self.lbl_bg_opacity.setStyleSheet("background: transparent; font-weight: 600;")
        bg_row.addWidget(self.sl_bg_opacity, 1)
        bg_row.addWidget(self.lbl_bg_opacity)
        form.addRow("背景玻璃浓度：", bg_row)

        # 卡片与表格磨砂浓度
        card_row = QHBoxLayout()
        self.sl_card_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_card_opacity.setRange(30, 95)
        self.sl_card_opacity.valueChanged.connect(self._on_card_opacity_live)
        self.sl_card_opacity.sliderReleased.connect(self._save_theme_config)
        self.lbl_card_opacity = QLabel("55%")
        self.lbl_card_opacity.setFixedWidth(52)
        self.lbl_card_opacity.setStyleSheet("background: transparent; font-weight: 600;")
        card_row.addWidget(self.sl_card_opacity, 1)
        card_row.addWidget(self.lbl_card_opacity)
        form.addRow("卡片磨砂浓度：", card_row)

        # 整体窗口透明度
        win_row = QHBoxLayout()
        self.sl_win_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_win_opacity.setRange(75, 100)
        self.sl_win_opacity.valueChanged.connect(self._on_win_opacity_live)
        self.sl_win_opacity.sliderReleased.connect(self._save_theme_config)
        self.lbl_win_opacity = QLabel("100%")
        self.lbl_win_opacity.setFixedWidth(52)
        self.lbl_win_opacity.setStyleSheet("background: transparent; font-weight: 600;")
        win_row.addWidget(self.sl_win_opacity, 1)
        win_row.addWidget(self.lbl_win_opacity)
        form.addRow("整体窗口不透明度：", win_row)

        # 轻量视觉选项
        opt_row = QHBoxLayout()
        self.cb_aurora_glow = QCheckBox("开启极光氛围光晕（关闭可更极致省电）")
        self.cb_aurora_glow.stateChanged.connect(self._on_theme_control_changed)
        self.cb_compact_mode = QCheckBox("紧凑表格密度（同屏显示更多环境）")
        self.cb_compact_mode.stateChanged.connect(self._on_theme_control_changed)
        opt_row.addWidget(self.cb_aurora_glow)
        opt_row.addSpacing(18)
        opt_row.addWidget(self.cb_compact_mode)
        opt_row.addStretch()
        form.addRow("显示与省电：", opt_row)

        lay.addWidget(ctrl_box)
        lay.addStretch()
        return page

    def _refresh_theme_page(self) -> None:
        cfg = self.theme_cfg
        pal = self._theme_pal

        for w in (
            self.theme_backdrop_combo,
            self.sl_bg_opacity,
            self.sl_card_opacity,
            self.sl_win_opacity,
            self.cb_aurora_glow,
            self.cb_compact_mode,
        ):
            w.blockSignals(True)

        idx = self.theme_backdrop_combo.findData(cfg["backdrop"])
        if idx >= 0:
            self.theme_backdrop_combo.setCurrentIndex(idx)
        self.sl_bg_opacity.setValue(cfg["bg_opacity"])
        self.lbl_bg_opacity.setText(f"{cfg['bg_opacity']}%")
        self.sl_card_opacity.setValue(cfg["card_opacity"])
        self.lbl_card_opacity.setText(f"{cfg['card_opacity']}%")
        self.sl_win_opacity.setValue(cfg["window_opacity"])
        self.lbl_win_opacity.setText(f"{cfg['window_opacity']}%")
        self.cb_aurora_glow.setChecked(cfg["aurora_glow"])
        self.cb_compact_mode.setChecked(cfg["compact_mode"])

        for w in (
            self.theme_backdrop_combo,
            self.sl_bg_opacity,
            self.sl_card_opacity,
            self.sl_win_opacity,
            self.cb_aurora_glow,
            self.cb_compact_mode,
        ):
            w.blockSignals(False)

        self.accent_preview.setStyleSheet(
            f"border-radius: 7px; border: 1px solid rgba(255,255,255,0.35); "
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {pal['accent1']}, stop:1 {pal['accent2']});"
        )
        self.accent_hex_lbl.setText(cfg["custom_accent"] if cfg["custom_accent"] else f"预设色 ({pal['accent1']})")

        for k, btn in self._preset_buttons.items():
            btn.setProperty("selected", "true" if k == cfg["preset"] else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _select_theme_preset(self, preset_key: str) -> None:
        self.theme_cfg["preset"] = preset_key
        self.theme_cfg["custom_accent"] = ""
        self._apply_theme(save=True)
        self._refresh_theme_page()
        self.statusBar().showMessage(f"已切换主题：{THEME_PRESETS[preset_key]['name']}", 2500)

    def _pick_custom_accent(self) -> None:
        initial = QColor(self._theme_pal["accent1"])
        color = QColorDialog.getColor(initial, self, "选择自定义强调色")
        if color.isValid():
            self.theme_cfg["custom_accent"] = color.name()
            self._apply_theme(save=True)
            self._refresh_theme_page()

    def _clear_custom_accent(self) -> None:
        self.theme_cfg["custom_accent"] = ""
        self._apply_theme(save=True)
        self._refresh_theme_page()

    def _save_theme_config(self) -> None:
        self.db.set_setting("theme_config_json", json.dumps(self.theme_cfg, ensure_ascii=False))

    def _on_bg_opacity_live(self, val: int) -> None:
        self.theme_cfg["bg_opacity"] = val
        self.lbl_bg_opacity.setText(f"{val}%")
        self.update()
        if not self.sl_bg_opacity.isSliderDown():
            self._save_theme_config()

    def _on_card_opacity_live(self, val: int) -> None:
        self.theme_cfg["card_opacity"] = val
        self.lbl_card_opacity.setText(f"{val}%")
        self._apply_theme(save=not self.sl_card_opacity.isSliderDown())

    def _on_win_opacity_live(self, val: int) -> None:
        self.theme_cfg["window_opacity"] = val
        self.lbl_win_opacity.setText(f"{val}%")
        self.setWindowOpacity(val / 100.0)
        if not self.sl_win_opacity.isSliderDown():
            self._save_theme_config()

    def _on_theme_control_changed(self) -> None:
        self.theme_cfg["backdrop"] = self.theme_backdrop_combo.currentData() or "acrylic"
        self.theme_cfg["aurora_glow"] = self.cb_aurora_glow.isChecked()
        self.theme_cfg["compact_mode"] = self.cb_compact_mode.isChecked()
        self._apply_theme(save=True)

    def _reset_theme_defaults(self) -> None:
        self.theme_cfg = normalize_theme_config(DEFAULT_THEME_CONFIG)
        self._apply_theme(save=True)
        self._refresh_theme_page()
        self.statusBar().showMessage("已恢复默认「极光深海」毛玻璃主题", 2500)

    # =========================================================================
    # Page 6: 内核与系统设置
    # =========================================================================
    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(14)

        t = QLabel("内核管理与系统设置")
        t.setObjectName("PageTitle")
        s = QLabel("支持双模式内核：开箱即用本机 Chrome/Edge，放入开源 Fingerprint-Chromium 即自动解锁 C++ 引擎级防检测")
        s.setObjectName("PageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        # 内核探测卡片
        k_box = QGroupBox("已探测到的浏览器内核")
        k_lay = QVBoxLayout(k_box)
        self.kernel_info_lbl = QLabel("正在检测...")
        self.kernel_info_lbl.setWordWrap(True)
        self.kernel_info_lbl.setStyleSheet("line-height: 1.6; padding: 6px;")
        k_lay.addWidget(self.kernel_info_lbl)

        fp_row = QHBoxLayout()
        self.fp_path_edit = QLineEdit()
        self.fp_path_edit.setPlaceholderText(f"指定 Fingerprint-Chromium 的 chrome.exe，或直接解压到 {KERNELS_DIR / 'fingerprint-chromium'}")
        b_browse_fp = QPushButton("选择 chrome.exe")
        b_browse_fp.clicked.connect(self._browse_fp_chromium)
        b_save_fp = QPushButton("保存并重新探测")
        b_save_fp.setObjectName("PrimaryBtn")
        b_save_fp.clicked.connect(self._save_fp_path)
        b_dl_fp = QPushButton("🌐 打开 Fingerprint-Chromium 官方开源下载页")
        b_dl_fp.clicked.connect(lambda: webbrowser.open("https://github.com/adryfish/fingerprint-chromium/releases"))
        fp_row.addWidget(self.fp_path_edit, 1)
        fp_row.addWidget(b_browse_fp)
        fp_row.addWidget(b_save_fp)
        k_lay.addLayout(fp_row)

        dl_row = QHBoxLayout()
        dl_row.addWidget(b_dl_fp)
        b_open_kdir = QPushButton("📂 打开内核存放目录")
        b_open_kdir.clicked.connect(lambda: os.startfile(str(KERNELS_DIR)))
        dl_row.addWidget(b_open_kdir)
        dl_row.addStretch()
        k_lay.addLayout(dl_row)
        lay.addWidget(k_box)

        # 性能与常规设置
        opt_box = QGroupBox("资源占用优化与默认配置")
        oform = QFormLayout(opt_box)
        self.cb_low_mem = QCheckBox("开启低内存优化模式（限制单窗口渲染进程数、启用内存节省模式、禁用后台遥测与同步）")
        oform.addRow("低资源模式：", self.cb_low_mem)

        self.default_url_edit = QLineEdit()
        self.default_url_edit.setPlaceholderText("新建环境未填写启动网址时的默认打开页面，留空则打开空白页")
        oform.addRow("默认启动网址：", self.default_url_edit)

        save_opt_row = QHBoxLayout()
        b_save_opt = QPushButton("保存系统设置")
        b_save_opt.setObjectName("PrimaryBtn")
        b_save_opt.clicked.connect(self._save_general_settings)
        b_open_data = QPushButton("📂 打开本地数据目录")
        b_open_data.clicked.connect(lambda: os.startfile(str(DATA_DIR)))
        save_opt_row.addWidget(b_save_opt)
        save_opt_row.addWidget(b_open_data)
        save_opt_row.addStretch()
        oform.addRow("", save_opt_row)
        lay.addWidget(opt_box)

        lay.addStretch()
        return page

    def _refresh_settings_page(self) -> None:
        fp_cfg = self.db.get_setting("fp_chromium_path", "")
        self.fp_path_edit.setText(fp_cfg)
        self.cb_low_mem.setChecked(self.db.get_setting("low_memory_mode", "1") == "1")
        self.default_url_edit.setText(self.db.get_setting("default_startup_url", ""))

        self._cached_kernels = detect_kernels(fp_cfg)
        kernels = self._cached_kernels
        is_dark = bool(self._theme_pal.get("is_dark", True))
        c_title = "#f8fafc" if is_dark else "#0f172a"
        c_path = "#94a3b8" if is_dark else "#475569"
        c_dim = "#cbd5e1" if is_dark else "#334155"
        lines = []
        for k in ("fingerprint_chromium", "chrome", "edge"):
            info = kernels[k]
            if info["installed"] == "1":
                ver = f" (v{info['version']})" if info["version"] else ""
                lines.append(f"✅ <b style='color:{c_title}'>{info['name']}</b>{ver}<br><span style='color:{c_path}'>{info['path']}</span>")
            else:
                lines.append(f"⚪ <b style='color:{c_dim}'>{info['name']}</b> — <span style='color:{c_path}'>未安装（可点击下方按钮免费下载开源版）</span>")
        self.kernel_info_lbl.setText("<br><br>".join(lines))
        self._update_sidebar_stats()

    def _browse_fp_chromium(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Fingerprint-Chromium 可执行文件", "", "Executable (*.exe)")
        if path:
            self.fp_path_edit.setText(path)

    def _save_fp_path(self) -> None:
        self.db.set_setting("fp_chromium_path", self.fp_path_edit.text().strip())
        self._refresh_settings_page()
        QMessageBox.information(self, "已保存", "内核路径已更新并重新探测完成。")

    def _save_general_settings(self) -> None:
        self.db.set_setting("low_memory_mode", "1" if self.cb_low_mem.isChecked() else "0")
        self.db.set_setting("default_startup_url", self.default_url_edit.text().strip())
        QMessageBox.information(self, "已保存", "系统设置已保存，将在下次启动环境时生效。")

    # =========================================================================
    # 状态刷新与退出清理
    # =========================================================================
    def _refresh_all(self) -> None:
        self._reload_group_filter()
        self._refresh_profiles()
        self._refresh_proxies()
        self._refresh_extensions()
        self._refresh_sync_lists()
        self._refresh_api_page()
        self._refresh_theme_page()
        self._refresh_settings_page()

    def _update_sidebar_stats(self) -> None:
        rc = len(self.launcher.list_sessions())
        self.lbl_stat_running.setText(f"运行中环境：{rc} 个")
        if self.api_server.running:
            self.lbl_stat_api.setText(f"Local API：:{self.api_server.port} 🟢")
        else:
            self.lbl_stat_api.setText("Local API：已关闭")

        kernels = self._cached_kernels
        if kernels["fingerprint_chromium"]["installed"] == "1":
            self.lbl_stat_kernel.setText("首选内核：FP-Chromium 🟢")
        elif kernels["chrome"]["installed"] == "1":
            self.lbl_stat_kernel.setText("首选内核：Chrome 🟡")
        elif kernels["edge"]["installed"] == "1":
            self.lbl_stat_kernel.setText("首选内核：Edge 🟡")
        else:
            self.lbl_stat_kernel.setText("首选内核：未检测到 🔴")

    def _on_profile_state_changed(self, _pid: str, _running: bool) -> None:
        self._refresh_profiles()
        if self.stack.currentIndex() == 3:
            self._refresh_sync_lists()

    def _quit_app(self) -> None:
        self.syncer.stop_realtime_sync()
        self.api_server.stop()
        sessions = self.launcher.list_sessions()
        if sessions:
            ans = QMessageBox.question(
                self,
                "退出乐游指纹浏览器",
                f"当前还有 {len(sessions)} 个浏览器环境正在运行，是否一并关闭所有窗口？\n（提示：若使用了账密代理中转，退出主程序后代理中转也会停止）",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.launcher.shutdown()
            else:
                self.launcher.relay.stop_all()
        else:
            self.launcher.shutdown()
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        sessions = self.launcher.list_sessions()
        if sessions:
            box = QMessageBox(self)
            box.setWindowTitle(f"关闭 {APP_NAME_CN}")
            box.setText(f"当前还有 {len(sessions)} 个浏览器环境正在运行。")
            box.setInformativeText("建议最小化到系统托盘，以保持内置代理中转和持久指纹覆写正常运行。")
            btn_tray = box.addButton("最小化到托盘（推荐）", QMessageBox.ButtonRole.AcceptRole)
            btn_quit = box.addButton("关闭所有窗口并退出", QMessageBox.ButtonRole.DestructiveRole)
            btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(btn_tray)
            box.exec()
            clicked = box.clickedButton()
            if clicked == btn_cancel:
                event.ignore()
                return
            if clicked == btn_tray:
                event.ignore()
                self.hide()
                self.tray.showMessage(
                    APP_NAME_CN,
                    "已最小化到系统托盘，双击托盘图标可随时恢复主窗口。",
                    QSystemTrayIcon.MessageIcon.Information,
                    2500,
                )
                return
        self._quit_app()
        event.accept()
