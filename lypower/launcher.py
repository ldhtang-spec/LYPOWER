"""浏览器环境启动、隔离、进程监控与生命周期管理"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .cdp_client import import_cookies_via_cdp, run_persistent_cdp_keeper, wait_for_cdp_ready
from .config import PROFILES_DIR, ensure_dirs, resolve_kernel
from .database import Database
from .fingerprint import build_fingerprint_chromium_args
from .proxy_relay import ProxyRelayManager, find_free_port
from .stealth_extension import build_stealth_js, write_stealth_extension


@dataclass
class RunningSession:
    profile_id: str
    profile_name: str
    pid: int
    cdp_port: int
    proxy_relay_port: int
    kernel_key: str
    kernel_path: str
    is_native_fp: bool
    user_data_dir: Path
    process: subprocess.Popen
    started_at: float = field(default_factory=time.time)
    ws_endpoint: str = ""

    def is_alive(self) -> bool:
        return self.process.poll() is None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "pid": self.pid,
            "cdp_port": self.cdp_port,
            "http_endpoint": f"http://127.0.0.1:{self.cdp_port}",
            "ws_endpoint": self.ws_endpoint,
            "proxy_relay_port": self.proxy_relay_port,
            "kernel_key": self.kernel_key,
            "is_native_fp": self.is_native_fp,
            "started_at": self.started_at,
            "alive": self.is_alive(),
        }


def _patch_chromium_preferences(user_data_dir: Path, fp: Dict[str, Any]) -> None:
    """预设 Chromium Default/Preferences，防止 WebRTC 泄漏并关闭烦人的首次运行弹窗"""
    default_dir = user_data_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    pref_file = default_dir / "Preferences"

    prefs: Dict[str, Any] = {}
    if pref_file.exists():
        try:
            prefs = json.loads(pref_file.read_text(encoding="utf-8"))
        except Exception:
            prefs = {}

    webrtc_mode = fp.get("webrtc_mode", "disabled")
    if webrtc_mode == "disabled":
        prefs["webrtc"] = {
            "ip_handling_policy": "disable_non_proxied_udp",
            "multiple_routes_enabled": False,
            "nonproxied_udp_enabled": False,
        }
    elif webrtc_mode == "public_only":
        prefs["webrtc"] = {
            "ip_handling_policy": "default_public_interface_only",
            "multiple_routes_enabled": False,
            "nonproxied_udp_enabled": False,
        }

    # 关闭保存密码提示、翻译弹窗、退出崩溃恢复弹窗
    prefs.setdefault("credentials_enable_service", False)
    prefs.setdefault("profile", {})
    if isinstance(prefs["profile"], dict):
        prefs["profile"]["password_manager_enabled"] = False
        prefs["profile"]["exit_type"] = "Normal"
        prefs["profile"]["exited_cleanly"] = True
    prefs.setdefault("translate", {})
    if isinstance(prefs["translate"], dict):
        prefs["translate"]["enabled"] = False

    # 语言首选项
    langs = fp.get("languages") or [fp.get("language", "en-US")]
    prefs.setdefault("intl", {})
    if isinstance(prefs["intl"], dict):
        prefs["intl"]["accept_languages"] = ",".join(langs)

    pref_file.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")


class BrowserLauncher:
    """负责多环境的启动、停止、代理中转绑定、CDP 注入与状态监控"""

    def __init__(self, db: Database, on_state_changed: Optional[Callable[[str, bool], None]] = None) -> None:
        ensure_dirs()
        self.db = db
        self.relay = ProxyRelayManager()
        self._sessions: Dict[str, RunningSession] = {}
        self._lock = threading.RLock()
        self.on_state_changed = on_state_changed

        # 轻量守护线程：检测用户手动关闭的浏览器窗口，自动释放端口与中转
        self._monitor_stop = threading.Event()
        self._monitor_thread = threading.Thread(target=self._monitor_loop, name="LYPowerMonitor", daemon=True)
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        while not self._monitor_stop.is_set():
            dead_ids: List[str] = []
            with self._lock:
                for pid, sess in list(self._sessions.items()):
                    if not sess.is_alive():
                        dead_ids.append(pid)
                        self._sessions.pop(pid, None)
            for pid in dead_ids:
                self.relay.stop_relay(pid)
                if self.on_state_changed:
                    try:
                        self.on_state_changed(pid, False)
                    except Exception:
                        pass
            self._monitor_stop.wait(1.5)

    def get_session(self, profile_id: str) -> Optional[RunningSession]:
        with self._lock:
            s = self._sessions.get(profile_id)
            if s and s.is_alive():
                return s
            return None

    def list_sessions(self) -> List[RunningSession]:
        with self._lock:
            return [s for s in self._sessions.values() if s.is_alive()]

    def is_running(self, profile_id: str) -> bool:
        return self.get_session(profile_id) is not None

    def start_profile(self, profile_id: str, extra_args: Optional[List[str]] = None) -> RunningSession:
        with self._lock:
            existing = self.get_session(profile_id)
            if existing:
                return existing

        prof = self.db.get_profile(profile_id)
        if not prof:
            raise ValueError(f"找不到环境: {profile_id}")

        fp = prof["fingerprint"]
        configured_fp_path = self.db.get_setting("fp_chromium_path", "")
        kernel_key, exe_path, is_native_fp = resolve_kernel(
            prof.get("kernel_type", "auto"),
            prof.get("kernel_path", ""),
            configured_fp_path,
        )

        user_data_dir = PROFILES_DIR / profile_id
        user_data_dir.mkdir(parents=True, exist_ok=True)
        _patch_chromium_preferences(user_data_dir, fp)

        # 生成专属 MV3 隐身扩展 + 收集预装扩展
        stealth_ext = write_stealth_extension(user_data_dir, fp, is_native_fp=is_native_fp)
        user_ext_paths: List[str] = []

        enabled_ext_ids = set(prof.get("extensions") or [])
        if enabled_ext_ids:
            for ext in self.db.list_extensions():
                if ext["id"] in enabled_ext_ids:
                    ep = Path(ext["path"])
                    if (ep / "manifest.json").is_file():
                        user_ext_paths.append(str(ep))

        # 品牌版 Chrome 137+ 已逐步禁用 --load-extension，隐身脚本改由持久 CDP 自动注入，避免无意义告警
        ext_paths: List[str] = []
        if is_native_fp or kernel_key != "chrome":
            ext_paths.append(str(stealth_ext))
        ext_paths.extend(user_ext_paths)

        # 代理配置：只要配置了代理，SOCKS5 或含账密的一律通过内置本地异步中转（免弹窗且防本地 DNS 泄漏）
        proxy_cfg = self.db.resolve_effective_proxy(prof)
        relay_port = 0
        proxy_arg = ""
        if proxy_cfg:
            proto = proxy_cfg.get("protocol", "http").lower()
            has_auth = bool(proxy_cfg.get("username") or proxy_cfg.get("password"))
            if proto == "socks5" or has_auth:
                relay_port = self.relay.start_relay(profile_id, proxy_cfg)
                proxy_arg = f"http://127.0.0.1:{relay_port}"
            else:
                proxy_arg = f"{proto}://{proxy_cfg['host']}:{proxy_cfg['port']}"

        cdp_port = find_free_port()
        low_mem = self.db.get_setting("low_memory_mode", "1") == "1"

        cmd: List[str] = [
            exe_path,
            f"--user-data-dir={str(user_data_dir)}",
            f"--remote-debugging-port={cdp_port}",
            "--remote-allow-origins=*",
            f"--window-size={int(prof.get('window_width') or 1280)},{int(prof.get('window_height') or 860)}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-domain-reliability",
            "--metrics-recording-only",
            "--password-store=basic",
            f"--lang={fp.get('language', 'en-US')}",
        ]
        if ext_paths:
            cmd.append(f"--load-extension={','.join(ext_paths)}")

        if low_mem:
            cmd.extend([
                "--enable-features=HighEfficiencyModeAvailable",
                "--renderer-process-limit=4",
            ])

        if fp.get("user_agent") and not (is_native_fp and fp.get("prefer_native_kernel_fp", True)):
            cmd.append(f"--user-agent={fp['user_agent']}")

        if proxy_arg:
            cmd.append(f"--proxy-server={proxy_arg}")
            cmd.append("--proxy-bypass-list=<-loopback>")

        webrtc_mode = fp.get("webrtc_mode", "disabled")
        if webrtc_mode == "disabled":
            cmd.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
            cmd.append("--enforce-webrtc-ip-permission-check")
        elif webrtc_mode == "public_only":
            cmd.append("--force-webrtc-ip-handling-policy=default_public_interface_only")

        if is_native_fp:
            cmd.extend(build_fingerprint_chromium_args(fp))

        if extra_args:
            cmd.extend(extra_args)

        # 启动打开的网址：先以 about:blank 启动，等 CDP 挂接完成指纹与预置 Cookie 后再自动跳转，彻底消除首屏竞态
        raw_urls = (prof.get("startup_urls") or "").strip()
        if not raw_urls:
            raw_urls = self.db.get_setting("default_startup_url", "").strip()
        startup_urls = [u.strip() for u in raw_urls.splitlines() if u.strip()]
        cmd.append("about:blank")

        env = os.environ.copy()
        if fp.get("timezone"):
            env["TZ"] = str(fp["timezone"])

        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        session = RunningSession(
            profile_id=profile_id,
            profile_name=prof["name"],
            pid=proc.pid,
            cdp_port=cdp_port,
            proxy_relay_port=relay_port,
            kernel_key=kernel_key,
            kernel_path=exe_path,
            is_native_fp=is_native_fp,
            user_data_dir=user_data_dir,
            process=proc,
        )
        with self._lock:
            self._sessions[profile_id] = session

        self.db.mark_profile_opened(profile_id)

        # 后台挂载 CDP（应用时区/语言/地理/UA-CH 覆盖 + 自动导入待写入 Cookie + 导航启动页）
        threading.Thread(
            target=self._post_launch_cdp,
            args=(session, prof, startup_urls),
            name=f"LYPowerCDP-{profile_id}",
            daemon=True,
        ).start()

        if self.on_state_changed:
            try:
                self.on_state_changed(profile_id, True)
            except Exception:
                pass
        return session

    def _post_launch_cdp(self, session: RunningSession, prof: Dict[str, Any], startup_urls: List[str]) -> None:
        fp = prof["fingerprint"]
        stealth_js = build_stealth_js(fp, is_native_fp=session.is_native_fp)

        def _on_ready(ws_url: str) -> None:
            session.ws_endpoint = ws_url
            pending = (prof.get("pending_cookies_json") or "").strip()
            if pending:
                try:
                    cookies = json.loads(pending)
                    if isinstance(cookies, list) and cookies:
                        import_cookies_via_cdp(session.cdp_port, cookies)
                        self.db.set_pending_cookies(prof["id"], "")
                except Exception:
                    pass

        run_persistent_cdp_keeper(
            cdp_port=session.cdp_port,
            fp=fp,
            is_native_fp=session.is_native_fp,
            stealth_js=stealth_js,
            is_alive_fn=session.is_alive,
            stop_event=self._monitor_stop,
            on_ready=_on_ready,
            startup_urls=startup_urls,
        )

    def stop_profile(self, profile_id: str) -> bool:
        with self._lock:
            sess = self._sessions.pop(profile_id, None)
        if not sess:
            self.relay.stop_relay(profile_id)
            return False

        try:
            if sess.is_alive():
                sess.process.terminate()
                try:
                    sess.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    sess.process.kill()
        except Exception:
            pass
        finally:
            self.relay.stop_relay(profile_id)

        if self.on_state_changed:
            try:
                self.on_state_changed(profile_id, False)
            except Exception:
                pass
        return True

    def stop_all(self) -> None:
        with self._lock:
            ids = list(self._sessions.keys())
        for pid in ids:
            self.stop_profile(pid)
        self.relay.stop_all()

    def shutdown(self) -> None:
        self._monitor_stop.set()
        self.stop_all()
