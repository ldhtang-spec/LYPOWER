"""核心业务弹窗：新建/编辑环境、Cookie 管理器、批量导入代理"""

from __future__ import annotations

import json
import random
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..cdp_client import (
    export_cookies_via_cdp,
    format_cookies_netscape,
    import_cookies_via_cdp,
    parse_cookies_text,
)
from ..database import Database
from ..fingerprint import (
    COMMON_LANGUAGES,
    COMMON_TIMEZONES,
    GPU_PROFILES,
    apply_ip_info_to_fingerprint,
    generate_fingerprint,
)
from ..launcher import BrowserLauncher
from ..proxy_relay import check_proxy, parse_proxy_line
from .glass import apply_win11_titlebar


def _sync_dialog_titlebar(dlg: QDialog, parent: Optional[QWidget]) -> None:
    is_dark = True
    cap_hex = "#0b1222"
    if parent is not None and hasattr(parent, "current_theme_palette"):
        pal = parent.current_theme_palette()
        is_dark = bool(pal.get("is_dark", True))
        cap_hex = str(pal.get("dialog_bg", "#0b1222"))
    apply_win11_titlebar(dlg, is_dark=is_dark, caption_hex=cap_hex)


class ProxyCheckWorker(QThread):
    finished = Signal(dict)

    def __init__(self, protocol: str, host: str, port: int, user: str, pwd: str) -> None:
        super().__init__()
        self.args = (protocol, host, port, user, pwd)

    def run(self) -> None:
        res = check_proxy(*self.args, timeout=10)
        self.finished.emit(res)


class ProfileEditDialog(QDialog):
    """新建 / 编辑指纹环境对话框（基础、代理、硬件指纹、扩展与Cookie）"""

    def __init__(self, db: Database, profile: Optional[Dict[str, Any]] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.profile = profile
        self.is_edit = profile is not None
        self.fp: Dict[str, Any] = dict(profile["fingerprint"]) if profile else generate_fingerprint()
        self._last_ip_info: Dict[str, Any] = {}
        self._check_worker: Optional[ProxyCheckWorker] = None

        self.setWindowTitle("编辑指纹环境" if self.is_edit else "新建指纹环境 · 乐游 LYPOWER")
        self.resize(780, 650)
        _sync_dialog_titlebar(self, parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        self._build_basic_tab()
        self._build_proxy_tab()
        self._build_fingerprint_tab()
        self._build_ext_cookie_tab()

        # 底部按钮栏
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存环境" if self.is_edit else "创建环境")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.setMinimumWidth(110)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

        self._load_initial_values()

    # ---------------- Tab 1: 基础与内核 ----------------
    def _build_basic_tab(self) -> None:
        w = QWidget()
        form = QFormLayout(w)
        form.setSpacing(12)
        form.setContentsMargins(14, 14, 14, 14)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("留空自动编号，例如：乐游环境-001")
        form.addRow("环境名称：", self.name_edit)

        grp_row = QHBoxLayout()
        self.group_combo = QComboBox()
        self._reload_groups()
        add_grp_btn = QPushButton("+ 新建分组")
        add_grp_btn.clicked.connect(self._create_group_inline)
        grp_row.addWidget(self.group_combo, 1)
        grp_row.addWidget(add_grp_btn)
        form.addRow("所属分组：", grp_row)

        self.kernel_combo = QComboBox()
        self.kernel_combo.addItem("自动优选（有 Fingerprint-Chromium 优先，否则 Chrome/Edge）", "auto")
        self.kernel_combo.addItem("Fingerprint-Chromium（C++ 内核级防检测）", "fingerprint_chromium")
        self.kernel_combo.addItem("Google Chrome（本机内核 + 隐身注入）", "chrome")
        self.kernel_combo.addItem("Microsoft Edge（本机内核 + 隐身注入）", "edge")
        self.kernel_combo.addItem("自定义 Chromium 可执行文件", "custom")
        self.kernel_combo.currentIndexChanged.connect(self._on_kernel_changed)
        form.addRow("浏览器内核：", self.kernel_combo)

        kpath_row = QHBoxLayout()
        self.kernel_path_edit = QLineEdit()
        self.kernel_path_edit.setPlaceholderText("仅在自定义内核模式下需要指定 chrome.exe 路径")
        browse_k_btn = QPushButton("浏览...")
        browse_k_btn.clicked.connect(self._browse_kernel)
        kpath_row.addWidget(self.kernel_path_edit, 1)
        kpath_row.addWidget(browse_k_btn)
        self.kpath_widget = QWidget()
        self.kpath_widget.setLayout(kpath_row)
        form.addRow("自定义路径：", self.kpath_widget)

        win_row = QHBoxLayout()
        self.win_w_spin = QSpinBox()
        self.win_w_spin.setRange(600, 3840)
        self.win_w_spin.setValue(1280)
        self.win_h_spin = QSpinBox()
        self.win_h_spin.setRange(480, 2160)
        self.win_h_spin.setValue(860)
        win_row.addWidget(QLabel("宽"))
        win_row.addWidget(self.win_w_spin)
        win_row.addWidget(QLabel("× 高"))
        win_row.addWidget(self.win_h_spin)
        win_row.addStretch()
        form.addRow("启动窗口尺寸：", win_row)

        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("可选标签，用逗号分隔，如：美区, 社媒, 主号")
        form.addRow("标签：", self.tags_edit)

        self.startup_urls_edit = QPlainTextEdit()
        self.startup_urls_edit.setMaximumHeight(80)
        self.startup_urls_edit.setPlaceholderText("启动后自动打开的网址，每行一个（留空使用全局默认网址）")
        form.addRow("启动网址：", self.startup_urls_edit)

        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setMaximumHeight(90)
        self.notes_edit.setPlaceholderText("记录账号信息、用途备注等（仅本地保存）")
        form.addRow("备注说明：", self.notes_edit)

        self.tabs.addTab(w, "基础信息")

    # ---------------- Tab 2: 代理配置 ----------------
    def _build_proxy_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("代理模式："))
        self.proxy_mode_combo = QComboBox()
        self.proxy_mode_combo.addItem("直连（不使用独立代理）", "direct")
        self.proxy_mode_combo.addItem("自定义代理（HTTP / HTTPS / SOCKS5 含账密）", "custom")
        self.proxy_mode_combo.addItem("从代理池选择", "pool")
        self.proxy_mode_combo.currentIndexChanged.connect(self._update_proxy_visibility)
        mode_row.addWidget(self.proxy_mode_combo, 1)
        lay.addLayout(mode_row)

        # 代理池面板
        self.pool_box = QGroupBox("选择已有代理")
        pool_lay = QHBoxLayout(self.pool_box)
        self.proxy_pool_combo = QComboBox()
        for p in self.db.list_proxies():
            label = f"{p['name']} [{p['protocol'].upper()} {p['host']}:{p['port']}]"
            if p.get("last_country"):
                label += f" - {p['last_country']} ({p['last_ip']})"
            self.proxy_pool_combo.addItem(label, p["id"])
        pool_lay.addWidget(self.proxy_pool_combo)
        lay.addWidget(self.pool_box)

        # 自定义代理面板
        self.custom_proxy_box = QGroupBox("自定义代理参数（SOCKS5 与账密均自动走内置本地中转，免弹窗不漏 DNS）")
        cform = QFormLayout(self.custom_proxy_box)

        quick_row = QHBoxLayout()
        self.quick_proxy_edit = QLineEdit()
        self.quick_proxy_edit.setPlaceholderText("支持一键粘贴解析：socks5://user:pass@host:port 或 host:port:user:pass")
        parse_btn = QPushButton("智能解析")
        parse_btn.clicked.connect(self._parse_quick_proxy)
        quick_row.addWidget(self.quick_proxy_edit, 1)
        quick_row.addWidget(parse_btn)
        cform.addRow("快捷粘贴：", quick_row)

        self.proxy_proto_combo = QComboBox()
        self.proxy_proto_combo.addItems(["http", "https", "socks5"])
        cform.addRow("协议类型：", self.proxy_proto_combo)

        hp_row = QHBoxLayout()
        self.proxy_host_edit = QLineEdit()
        self.proxy_host_edit.setPlaceholderText("如 127.0.0.1 或 proxy.example.com")
        self.proxy_port_spin = QSpinBox()
        self.proxy_port_spin.setRange(0, 65535)
        self.proxy_port_spin.setValue(7890)
        hp_row.addWidget(self.proxy_host_edit, 2)
        hp_row.addWidget(QLabel("端口："))
        hp_row.addWidget(self.proxy_port_spin, 1)
        cform.addRow("主机/端口：", hp_row)

        self.proxy_user_edit = QLineEdit()
        self.proxy_user_edit.setPlaceholderText("可选")
        self.proxy_pass_edit = QLineEdit()
        self.proxy_pass_edit.setPlaceholderText("可选")
        cform.addRow("代理账号：", self.proxy_user_edit)
        cform.addRow("代理密码：", self.proxy_pass_edit)
        lay.addWidget(self.custom_proxy_box)

        # 检测区
        test_row = QHBoxLayout()
        self.test_proxy_btn = QPushButton("🔍 检测代理连通性并自动匹配时区/语言")
        self.test_proxy_btn.setObjectName("SuccessBtn")
        self.test_proxy_btn.clicked.connect(self._test_proxy)
        test_row.addWidget(self.test_proxy_btn)
        test_row.addStretch()
        lay.addLayout(test_row)

        self.proxy_status_label = QLabel("提示：点击上方检测按钮，可自动获取出口 IP、地区、延迟并同步到指纹时区和语言。")
        self.proxy_status_label.setWordWrap(True)
        self.proxy_status_label.setStyleSheet(
            "color: #94a3b8; padding: 9px 12px; background: rgba(255, 255, 255, 0.05); "
            "border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px;"
        )
        lay.addWidget(self.proxy_status_label)
        lay.addStretch()

        self.tabs.addTab(w, "代理网络")

    # ---------------- Tab 3: 指纹配置 ----------------
    def _build_fingerprint_tab(self) -> None:
        outer = QWidget()
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(6, 6, 6, 6)

        top_bar = QHBoxLayout()
        self.fp_os_combo = QComboBox()
        self.fp_os_combo.addItems(["Windows", "macOS", "Linux"])
        rand_btn = QPushButton("🎲 一键随机生成全新真实指纹")
        rand_btn.setObjectName("PrimaryBtn")
        rand_btn.clicked.connect(self._randomize_fp)
        top_bar.addWidget(QLabel("目标系统："))
        top_bar.addWidget(self.fp_os_combo)
        top_bar.addSpacing(8)
        top_bar.addWidget(rand_btn)
        top_bar.addStretch()
        outer_lay.addLayout(top_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        form = QFormLayout(inner)
        form.setSpacing(10)
        form.setContentsMargins(10, 10, 10, 10)

        self.fp_seed_spin = QSpinBox()
        self.fp_seed_spin.setRange(1, 2147483647)
        form.addRow("指纹种子 (Seed)：", self.fp_seed_spin)

        self.fp_ua_edit = QLineEdit()
        form.addRow("User-Agent：", self.fp_ua_edit)

        res_row = QHBoxLayout()
        self.fp_sw_spin = QSpinBox()
        self.fp_sw_spin.setRange(800, 3840)
        self.fp_sh_spin = QSpinBox()
        self.fp_sh_spin.setRange(600, 2160)
        self.fp_dpr_spin = QDoubleSpinBox()
        self.fp_dpr_spin.setRange(1.0, 3.0)
        self.fp_dpr_spin.setSingleStep(0.25)
        res_row.addWidget(QLabel("宽"))
        res_row.addWidget(self.fp_sw_spin)
        res_row.addWidget(QLabel("× 高"))
        res_row.addWidget(self.fp_sh_spin)
        res_row.addWidget(QLabel("DPR"))
        res_row.addWidget(self.fp_dpr_spin)
        form.addRow("屏幕分辨率：", res_row)

        hw_row = QHBoxLayout()
        self.fp_cpu_combo = QComboBox()
        self.fp_cpu_combo.addItems(["4", "6", "8", "10", "12", "16"])
        self.fp_mem_combo = QComboBox()
        self.fp_mem_combo.addItems(["4", "8", "16", "32"])
        hw_row.addWidget(QLabel("CPU 核数："))
        hw_row.addWidget(self.fp_cpu_combo)
        hw_row.addSpacing(12)
        hw_row.addWidget(QLabel("内存 (GB)："))
        hw_row.addWidget(self.fp_mem_combo)
        hw_row.addStretch()
        form.addRow("硬件并发/内存：", hw_row)

        self.fp_gpu_vendor_edit = QLineEdit()
        self.fp_gpu_renderer_edit = QLineEdit()
        form.addRow("WebGL Vendor：", self.fp_gpu_vendor_edit)
        form.addRow("WebGL Renderer：", self.fp_gpu_renderer_edit)

        tz_row = QHBoxLayout()
        self.fp_tz_mode = QComboBox()
        self.fp_tz_mode.addItem("跟随代理 IP 自动匹配", "auto")
        self.fp_tz_mode.addItem("自定义时区", "custom")
        self.fp_tz_combo = QComboBox()
        self.fp_tz_combo.setEditable(True)
        self.fp_tz_combo.addItems(COMMON_TIMEZONES)
        tz_row.addWidget(self.fp_tz_mode)
        tz_row.addWidget(self.fp_tz_combo, 1)
        form.addRow("时区 (Timezone)：", tz_row)

        lang_row = QHBoxLayout()
        self.fp_lang_mode = QComboBox()
        self.fp_lang_mode.addItem("跟随代理 IP 自动匹配", "auto")
        self.fp_lang_mode.addItem("自定义语言", "custom")
        self.fp_lang_combo = QComboBox()
        self.fp_lang_combo.setEditable(True)
        self.fp_lang_combo.addItems(COMMON_LANGUAGES)
        lang_row.addWidget(self.fp_lang_mode)
        lang_row.addWidget(self.fp_lang_combo, 1)
        form.addRow("语言 (Language)：", lang_row)

        self.fp_webrtc_combo = QComboBox()
        self.fp_webrtc_combo.addItem("禁用非代理 UDP（最安全，防本地 IP 泄漏）", "disabled")
        self.fp_webrtc_combo.addItem("仅公网接口", "public_only")
        self.fp_webrtc_combo.addItem("默认允许", "allow")
        form.addRow("WebRTC 策略：", self.fp_webrtc_combo)

        geo_row = QHBoxLayout()
        self.fp_geo_mode = QComboBox()
        self.fp_geo_mode.addItem("询问 (Prompt)", "prompt")
        self.fp_geo_mode.addItem("允许并伪装经纬度", "allow")
        self.fp_geo_mode.addItem("禁止 (Block)", "block")
        self.fp_lat_spin = QDoubleSpinBox()
        self.fp_lat_spin.setRange(-90.0, 90.0)
        self.fp_lat_spin.setDecimals(5)
        self.fp_lon_spin = QDoubleSpinBox()
        self.fp_lon_spin.setRange(-180.0, 180.0)
        self.fp_lon_spin.setDecimals(5)
        geo_row.addWidget(self.fp_geo_mode)
        geo_row.addWidget(QLabel("纬:"))
        geo_row.addWidget(self.fp_lat_spin)
        geo_row.addWidget(QLabel("经:"))
        geo_row.addWidget(self.fp_lon_spin)
        form.addRow("地理位置：", geo_row)

        noise_row = QHBoxLayout()
        self.cb_canvas = QCheckBox("Canvas 噪点")
        self.cb_webgl = QCheckBox("WebGL 噪点")
        self.cb_audio = QCheckBox("Audio 噪点")
        self.cb_rects = QCheckBox("ClientRects 噪点")
        noise_row.addWidget(self.cb_canvas)
        noise_row.addWidget(self.cb_webgl)
        noise_row.addWidget(self.cb_audio)
        noise_row.addWidget(self.cb_rects)
        form.addRow("高级防追踪：", noise_row)

        extra_row = QHBoxLayout()
        self.cb_media = QCheckBox("伪装媒体设备 ID")
        self.cb_battery = QCheckBox("隐藏电池状态")
        self.cb_native_prefer = QCheckBox("Fingerprint-Chromium 优先使用 C++ 原生指纹")
        extra_row.addWidget(self.cb_media)
        extra_row.addWidget(self.cb_battery)
        extra_row.addWidget(self.cb_native_prefer)
        form.addRow("附加隐身项：", extra_row)

        scroll.setWidget(inner)
        outer_lay.addWidget(scroll)
        self.tabs.addTab(outer, "指纹参数")

    # ---------------- Tab 4: 扩展与预设 Cookie ----------------
    def _build_ext_cookie_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        ext_box = QGroupBox("预装浏览器扩展（请先在「扩展中心」添加解压后的插件文件夹）")
        ext_lay = QVBoxLayout(ext_box)
        self.ext_list = QListWidget()
        self.ext_list.setMaximumHeight(160)
        for ext in self.db.list_extensions():
            item = QListWidgetItem(f"{ext['name']}  ({ext['path']})")
            item.setData(Qt.ItemDataRole.UserRole, ext["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if ext.get("enabled_by_default") else Qt.CheckState.Unchecked
            )
            self.ext_list.addItem(item)
        ext_lay.addWidget(self.ext_list)
        lay.addWidget(ext_box)

        ck_box = QGroupBox("预设导入 Cookie（支持 JSON 或 Netscape cookies.txt，启动环境时自动写入）")
        ck_lay = QVBoxLayout(ck_box)
        self.cookie_edit = QPlainTextEdit()
        self.cookie_edit.setPlaceholderText("可留空。粘贴 EditThisCookie JSON 数组或 Netscape cookies.txt...")
        ck_lay.addWidget(self.cookie_edit)
        lay.addWidget(ck_box, 1)

        self.tabs.addTab(w, "扩展与 Cookie")

    # ---------------- 加载与事件处理 ----------------
    def _reload_groups(self) -> None:
        cur = self.group_combo.currentData()
        self.group_combo.clear()
        for g in self.db.list_groups():
            self.group_combo.addItem(g["name"], g["id"])
        if cur:
            idx = self.group_combo.findData(cur)
            if idx >= 0:
                self.group_combo.setCurrentIndex(idx)

    def _create_group_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "新建分组", "请输入分组名称：")
        if ok and name.strip():
            try:
                g = self.db.create_group(name.strip())
                self._reload_groups()
                idx = self.group_combo.findData(g["id"])
                if idx >= 0:
                    self.group_combo.setCurrentIndex(idx)
            except Exception as exc:
                QMessageBox.warning(self, "提示", f"创建分组失败：{exc}")

    def _on_kernel_changed(self) -> None:
        is_custom = self.kernel_combo.currentData() == "custom"
        self.kpath_widget.setEnabled(is_custom)

    def _browse_kernel(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择浏览器可执行文件", "", "Executable (*.exe)")
        if path:
            self.kernel_path_edit.setText(path)

    def _update_proxy_visibility(self) -> None:
        mode = self.proxy_mode_combo.currentData()
        self.custom_proxy_box.setVisible(mode == "custom")
        self.pool_box.setVisible(mode == "pool")

    def _parse_quick_proxy(self) -> None:
        parsed = parse_proxy_line(self.quick_proxy_edit.text(), self.proxy_proto_combo.currentText())
        if not parsed:
            QMessageBox.warning(self, "格式无法识别", "请输入如 socks5://user:pass@host:port 或 host:port:user:pass")
            return
        self.proxy_proto_combo.setCurrentText(parsed["protocol"])
        self.proxy_host_edit.setText(parsed["host"])
        self.proxy_port_spin.setValue(parsed["port"])
        self.proxy_user_edit.setText(parsed["username"])
        self.proxy_pass_edit.setText(parsed["password"])

    def _test_proxy(self) -> None:
        mode = self.proxy_mode_combo.currentData()
        proto, host, port, user, pwd = "direct", "", 0, "", ""
        if mode == "custom":
            proto = self.proxy_proto_combo.currentText()
            host = self.proxy_host_edit.text().strip()
            port = self.proxy_port_spin.value()
            user = self.proxy_user_edit.text().strip()
            pwd = self.proxy_pass_edit.text().strip()
            if not host or not port:
                QMessageBox.warning(self, "提示", "请先填写代理主机和端口")
                return
        elif mode == "pool":
            pid = self.proxy_pool_combo.currentData()
            p = self.db.get_proxy(pid) if pid else None
            if not p:
                QMessageBox.warning(self, "提示", "代理池为空，请先在「代理管理」添加代理")
                return
            proto, host, port, user, pwd = p["protocol"], p["host"], int(p["port"]), p.get("username", ""), p.get("password", "")

        self.test_proxy_btn.setEnabled(False)
        self.proxy_status_label.setText("⏳ 正在检测代理连通性与出口地理信息，请稍候...")
        self._check_worker = ProxyCheckWorker(proto, host, port, user, pwd)
        self._check_worker.finished.connect(self._on_proxy_tested)
        self._check_worker.start()

    def _on_proxy_tested(self, info: Dict[str, Any]) -> None:
        self.test_proxy_btn.setEnabled(True)
        if not info.get("ok"):
            self.proxy_status_label.setStyleSheet(
                "color: #fca5a5; padding: 9px 12px; background: rgba(239, 68, 68, 0.16); "
                "border: 1px solid rgba(248, 113, 113, 0.35); border-radius: 8px;"
            )
            self.proxy_status_label.setText(f"❌ 检测失败：{info.get('error')}")
            return

        self._last_ip_info = info
        self.proxy_status_label.setStyleSheet(
            "color: #6ee7b7; padding: 9px 12px; background: rgba(16, 185, 129, 0.16); "
            "border: 1px solid rgba(52, 211, 153, 0.35); border-radius: 8px;"
        )
        self.proxy_status_label.setText(
            f"✅ 连通成功 | 出口 IP: {info['ip']} | 地区: {info['country']} {info['city']} | "
            f"时区: {info['timezone']} | 延迟: {info['latency_ms']} ms（已自动同步到指纹参数）"
        )
        self.fp = apply_ip_info_to_fingerprint(self._collect_fp_from_ui(), info)
        self._apply_fp_to_ui(self.fp)

    def _randomize_fp(self) -> None:
        os_type = self.fp_os_combo.currentText()
        tz = self.fp_tz_combo.currentText() or "America/New_York"
        lang = self.fp_lang_combo.currentText() or "en-US"
        self.fp = generate_fingerprint(os_type=os_type, timezone=tz, language=lang)
        self._apply_fp_to_ui(self.fp)

    def _apply_fp_to_ui(self, fp: Dict[str, Any]) -> None:
        self.fp_os_combo.setCurrentText(fp.get("os", "Windows"))
        self.fp_seed_spin.setValue(int(fp.get("seed", random.randint(100000, 99999999))))
        self.fp_ua_edit.setText(fp.get("user_agent", ""))
        self.fp_sw_spin.setValue(int(fp.get("screen_width", 1920)))
        self.fp_sh_spin.setValue(int(fp.get("screen_height", 1080)))
        self.fp_dpr_spin.setValue(float(fp.get("device_pixel_ratio", 1.0)))
        self.fp_cpu_combo.setCurrentText(str(fp.get("hardware_concurrency", 8)))
        self.fp_mem_combo.setCurrentText(str(fp.get("device_memory", 8)))
        self.fp_gpu_vendor_edit.setText(fp.get("webgl_vendor", ""))
        self.fp_gpu_renderer_edit.setText(fp.get("webgl_renderer", ""))

        idx = self.fp_tz_mode.findData(fp.get("timezone_mode", "auto"))
        if idx >= 0:
            self.fp_tz_mode.setCurrentIndex(idx)
        self.fp_tz_combo.setCurrentText(fp.get("timezone", "America/New_York"))

        idx = self.fp_lang_mode.findData(fp.get("language_mode", "auto"))
        if idx >= 0:
            self.fp_lang_mode.setCurrentIndex(idx)
        self.fp_lang_combo.setCurrentText(fp.get("language", "en-US"))

        idx = self.fp_webrtc_combo.findData(fp.get("webrtc_mode", "disabled"))
        if idx >= 0:
            self.fp_webrtc_combo.setCurrentIndex(idx)

        idx = self.fp_geo_mode.findData(fp.get("geolocation_mode", "prompt"))
        if idx >= 0:
            self.fp_geo_mode.setCurrentIndex(idx)
        self.fp_lat_spin.setValue(float(fp.get("geo_latitude", 40.7128)))
        self.fp_lon_spin.setValue(float(fp.get("geo_longitude", -74.0060)))

        self.cb_canvas.setChecked(fp.get("canvas_mode", "noise") == "noise")
        self.cb_webgl.setChecked(fp.get("webgl_mode", "noise") == "noise")
        self.cb_audio.setChecked(fp.get("audio_mode", "noise") == "noise")
        self.cb_rects.setChecked(fp.get("client_rects_mode", "noise") == "noise")
        self.cb_media.setChecked(bool(fp.get("media_devices_spoof", True)))
        self.cb_battery.setChecked(bool(fp.get("battery_spoof", True)))
        self.cb_native_prefer.setChecked(bool(fp.get("prefer_native_kernel_fp", True)))

    def _collect_fp_from_ui(self) -> Dict[str, Any]:
        fp = dict(self.fp)
        os_type = self.fp_os_combo.currentText()
        plat_map = {"Windows": "Win32", "macOS": "MacIntel", "Linux": "Linux x86_64"}
        lang = self.fp_lang_combo.currentText().strip() or "en-US"
        short = lang.split("-")[0]
        langs = [lang] if lang == short else [lang, short]
        if short != "en":
            langs.append("en-US")

        fp.update({
            "os": os_type,
            "platform": plat_map.get(os_type, "Win32"),
            "seed": self.fp_seed_spin.value(),
            "user_agent": self.fp_ua_edit.text().strip(),
            "screen_width": self.fp_sw_spin.value(),
            "screen_height": self.fp_sh_spin.value(),
            "device_pixel_ratio": round(self.fp_dpr_spin.value(), 2),
            "hardware_concurrency": int(self.fp_cpu_combo.currentText()),
            "device_memory": int(self.fp_mem_combo.currentText()),
            "webgl_vendor": self.fp_gpu_vendor_edit.text().strip(),
            "webgl_renderer": self.fp_gpu_renderer_edit.text().strip(),
            "timezone_mode": self.fp_tz_mode.currentData(),
            "timezone": self.fp_tz_combo.currentText().strip() or "America/New_York",
            "language_mode": self.fp_lang_mode.currentData(),
            "language": lang,
            "languages": langs,
            "webrtc_mode": self.fp_webrtc_combo.currentData(),
            "geolocation_mode": self.fp_geo_mode.currentData(),
            "geo_latitude": self.fp_lat_spin.value(),
            "geo_longitude": self.fp_lon_spin.value(),
            "canvas_mode": "noise" if self.cb_canvas.isChecked() else "off",
            "webgl_mode": "noise" if self.cb_webgl.isChecked() else "off",
            "audio_mode": "noise" if self.cb_audio.isChecked() else "off",
            "client_rects_mode": "noise" if self.cb_rects.isChecked() else "off",
            "media_devices_spoof": self.cb_media.isChecked(),
            "battery_spoof": self.cb_battery.isChecked(),
            "prefer_native_kernel_fp": self.cb_native_prefer.isChecked(),
        })
        return fp

    def _load_initial_values(self) -> None:
        if self.profile:
            p = self.profile
            self.name_edit.setText(p.get("name", ""))
            idx = self.group_combo.findData(p.get("group_id", "default"))
            if idx >= 0:
                self.group_combo.setCurrentIndex(idx)
            idx = self.kernel_combo.findData(p.get("kernel_type", "auto"))
            if idx >= 0:
                self.kernel_combo.setCurrentIndex(idx)
            self.kernel_path_edit.setText(p.get("kernel_path", ""))
            self.win_w_spin.setValue(int(p.get("window_width") or 1280))
            self.win_h_spin.setValue(int(p.get("window_height") or 860))
            self.tags_edit.setText(p.get("tags", ""))
            self.startup_urls_edit.setPlainText(p.get("startup_urls", ""))
            self.notes_edit.setPlainText(p.get("notes", ""))

            idx = self.proxy_mode_combo.findData(p.get("proxy_mode", "direct"))
            if idx >= 0:
                self.proxy_mode_combo.setCurrentIndex(idx)
            if p.get("proxy_id"):
                pidx = self.proxy_pool_combo.findData(p["proxy_id"])
                if pidx >= 0:
                    self.proxy_pool_combo.setCurrentIndex(pidx)
            self.proxy_proto_combo.setCurrentText(p.get("proxy_protocol", "http"))
            self.proxy_host_edit.setText(p.get("proxy_host", ""))
            self.proxy_port_spin.setValue(int(p.get("proxy_port") or 0))
            self.proxy_user_edit.setText(p.get("proxy_user", ""))
            self.proxy_pass_edit.setText(p.get("proxy_pass", ""))

            enabled_exts = set(p.get("extensions") or [])
            for i in range(self.ext_list.count()):
                it = self.ext_list.item(i)
                eid = it.data(Qt.ItemDataRole.UserRole)
                it.setCheckState(Qt.CheckState.Checked if eid in enabled_exts else Qt.CheckState.Unchecked)

            if p.get("pending_cookies_json"):
                self.cookie_edit.setPlainText(p["pending_cookies_json"])

        self._apply_fp_to_ui(self.fp)
        self._on_kernel_changed()
        self._update_proxy_visibility()

    def _on_save(self) -> None:
        pending_ck = ""
        raw_ck = self.cookie_edit.toPlainText().strip()
        if raw_ck:
            try:
                parsed = parse_cookies_text(raw_ck)
                pending_ck = json.dumps(parsed, ensure_ascii=False)
            except Exception as exc:
                QMessageBox.warning(self, "Cookie 格式错误", str(exc))
                return

        selected_exts = []
        for i in range(self.ext_list.count()):
            it = self.ext_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                selected_exts.append(it.data(Qt.ItemDataRole.UserRole))

        payload: Dict[str, Any] = {
            "name": self.name_edit.text().strip(),
            "group_id": self.group_combo.currentData() or "default",
            "kernel_type": self.kernel_combo.currentData() or "auto",
            "kernel_path": self.kernel_path_edit.text().strip(),
            "window_width": self.win_w_spin.value(),
            "window_height": self.win_h_spin.value(),
            "tags": self.tags_edit.text().strip(),
            "startup_urls": self.startup_urls_edit.toPlainText().strip(),
            "notes": self.notes_edit.toPlainText().strip(),
            "proxy_mode": self.proxy_mode_combo.currentData() or "direct",
            "proxy_id": self.proxy_pool_combo.currentData() or "",
            "proxy_protocol": self.proxy_proto_combo.currentText(),
            "proxy_host": self.proxy_host_edit.text().strip(),
            "proxy_port": self.proxy_port_spin.value(),
            "proxy_user": self.proxy_user_edit.text().strip(),
            "proxy_pass": self.proxy_pass_edit.text().strip(),
            "fingerprint": self._collect_fp_from_ui(),
            "extensions": selected_exts,
            "pending_cookies_json": pending_ck,
        }
        if self._last_ip_info.get("ok"):
            payload["last_ip"] = self._last_ip_info.get("ip", "")
            payload["last_country"] = self._last_ip_info.get("country", "")

        if self.is_edit and self.profile:
            if not payload["name"]:
                payload["name"] = self.profile["name"]
            self.db.update_profile(self.profile["id"], payload)
        else:
            self.db.create_profile(payload)
        self.accept()


class CookieManagerDialog(QDialog):
    """环境 Cookie 导入与导出管理器（支持实时 CDP 与离线预置）"""

    def __init__(self, db: Database, launcher: BrowserLauncher, profile_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.launcher = launcher
        self.profile_id = profile_id
        self.prof = db.get_profile(profile_id) or {}
        self.setWindowTitle(f"Cookie 管理 · {self.prof.get('name', profile_id)}")
        self.resize(700, 520)
        _sync_dialog_titlebar(self, parent)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        sess = self.launcher.get_session(profile_id)
        if sess:
            tip = QLabel(f"🟢 当前环境运行中（CDP 端口 {sess.cdp_port}）：支持一键实时导出与实时写入 Cookie。")
            tip.setStyleSheet(
                "color: #6ee7b7; background: rgba(16, 185, 129, 0.15); "
                "border: 1px solid rgba(52, 211, 153, 0.30); padding: 9px 12px; border-radius: 8px;"
            )
        else:
            tip = QLabel("⚪ 当前环境未启动：导出的话请先启动环境；导入时会保存为预置 Cookie，下次启动自动注入。")
            tip.setStyleSheet(
                "color: #94a3b8; background: rgba(255, 255, 255, 0.05); "
                "border: 1px solid rgba(255, 255, 255, 0.10); padding: 9px 12px; border-radius: 8px;"
            )
        lay.addWidget(tip)

        top_btns = QHBoxLayout()
        exp_json_btn = QPushButton("📤 实时导出 (JSON)")
        exp_json_btn.clicked.connect(lambda: self._export("json"))
        exp_ns_btn = QPushButton("📤 实时导出 (Netscape)")
        exp_ns_btn.clicked.connect(lambda: self._export("netscape"))
        load_file_btn = QPushButton("📂 从文件读取")
        load_file_btn.clicked.connect(self._load_file)
        save_file_btn = QPushButton("💾 保存为文件")
        save_file_btn.clicked.connect(self._save_file)
        copy_btn = QPushButton("📋 复制全部")
        copy_btn.clicked.connect(self._copy_all)
        for b in (exp_json_btn, exp_ns_btn, load_file_btn, save_file_btn, copy_btn):
            top_btns.addWidget(b)
        lay.addLayout(top_btns)

        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("在此粘贴 JSON Cookie 数组或 Netscape cookies.txt，或点击上方导出...")
        if self.prof.get("pending_cookies_json"):
            self.text.setPlainText(self.prof["pending_cookies_json"])
        lay.addWidget(self.text, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        imp_btn = QPushButton("📥 写入 Cookie 到环境")
        imp_btn.setObjectName("PrimaryBtn")
        imp_btn.clicked.connect(self._import)
        bottom.addWidget(close_btn)
        bottom.addWidget(imp_btn)
        lay.addLayout(bottom)

    def _export(self, fmt: str) -> None:
        sess = self.launcher.get_session(self.profile_id)
        if not sess:
            QMessageBox.information(self, "提示", "请先启动该环境后再实时导出 Cookie。")
            return
        try:
            cookies = export_cookies_via_cdp(sess.cdp_port)
            if fmt == "netscape":
                self.text.setPlainText(format_cookies_netscape(cookies))
            else:
                self.text.setPlainText(json.dumps(cookies, ensure_ascii=False, indent=2))
            QMessageBox.information(self, "导出成功", f"共导出 {len(cookies)} 条 Cookie。")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def _import(self) -> None:
        raw = self.text.toPlainText().strip()
        if not raw:
            QMessageBox.warning(self, "提示", "请先输入或读取 Cookie 内容。")
            return
        try:
            cookies = parse_cookies_text(raw)
        except Exception as exc:
            QMessageBox.warning(self, "解析失败", str(exc))
            return

        sess = self.launcher.get_session(self.profile_id)
        if sess:
            try:
                cnt = import_cookies_via_cdp(sess.cdp_port, cookies)
                QMessageBox.information(self, "导入成功", f"已实时写入 {cnt} 条 Cookie 到运行中的浏览器！")
            except Exception as exc:
                QMessageBox.warning(self, "写入失败", str(exc))
        else:
            self.db.set_pending_cookies(self.profile_id, json.dumps(cookies, ensure_ascii=False))
            QMessageBox.information(self, "已保存预置", f"已暂存 {len(cookies)} 条 Cookie，下次启动该环境时将自动写入。")

    def _load_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Cookie 文件", "", "Cookie Files (*.json *.txt);;All (*.*)")
        if path:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                self.text.setPlainText(f.read())

    def _save_file(self) -> None:
        content = self.text.toPlainText()
        if not content.strip():
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存 Cookie", f"{self.prof.get('name', 'cookies')}.json", "JSON (*.json);;Text (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

    def _copy_all(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())


class ProxyBatchImportDialog(QDialog):
    """批量导入代理对话框"""

    def __init__(self, db: Database, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("添加 / 批量导入代理")
        self.resize(580, 420)
        _sync_dialog_titlebar(self, parent)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        row = QHBoxLayout()
        row.addWidget(QLabel("默认协议（未写协议前缀时使用）："))
        self.proto_combo = QComboBox()
        self.proto_combo.addItems(["socks5", "http", "https"])
        row.addWidget(self.proto_combo)
        row.addStretch()
        lay.addLayout(row)

        tip = QLabel(
            "每行一条，支持以下任意格式：\n"
            "• socks5://user:pass@1.2.3.4:1080\n"
            "• http://1.2.3.4:8080\n"
            "• 1.2.3.4:8080:user:pass\n"
            "• 1.2.3.4:8080"
        )
        tip.setStyleSheet(
            "color: #cbd5e1; background: rgba(255, 255, 255, 0.05); "
            "border: 1px solid rgba(255, 255, 255, 0.10); padding: 10px 12px; border-radius: 8px;"
        )
        lay.addWidget(tip)

        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("在此粘贴代理列表，每行一条...")
        lay.addWidget(self.text, 1)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("导入到代理池")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.clicked.connect(self._on_import)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        lay.addLayout(btns)

    def _on_import(self) -> None:
        default_proto = self.proto_combo.currentText()
        added = 0
        for line in self.text.toPlainText().splitlines():
            parsed = parse_proxy_line(line, default_proto)
            if parsed:
                self.db.upsert_proxy(parsed)
                added += 1
        if added == 0:
            QMessageBox.warning(self, "提示", "未识别到有效的代理记录，请检查格式。")
            return
        QMessageBox.information(self, "导入成功", f"已成功导入 {added} 条代理。")
        self.accept()
