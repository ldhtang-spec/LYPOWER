"""内置轻量 Local API 服务（纯标准库 ThreadingHTTPServer，支持 Playwright/Selenium/自动化接入）"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from . import APP_NAME_CN, APP_NAME_EN, APP_VERSION
from .cdp_client import export_cookies_via_cdp, import_cookies_via_cdp, wait_for_cdp_ready
from .database import Database
from .launcher import BrowserLauncher
from .window_manager import tile_windows_grid


class LocalAPIServer:
    def __init__(self, db: Database, launcher: BrowserLauncher, host: str = "127.0.0.1", port: int = 50325) -> None:
        self.db = db
        self.launcher = launcher
        self.host = host
        self.port = port
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self, port: Optional[int] = None) -> Tuple[bool, str]:
        if port is not None:
            self.port = int(port)
        self.stop()

        db = self.db
        launcher = self.launcher

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return  # 静默日志，减少控制台开销

            def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8"))

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()

            def do_GET(self) -> None:
                path = urlparse(self.path).path.rstrip("/")
                try:
                    if path == "/api/v1/health":
                        self._send_json(200, {
                            "ok": True,
                            "app": APP_NAME_EN,
                            "name": APP_NAME_CN,
                            "version": APP_VERSION,
                            "running_count": len(launcher.list_sessions()),
                        })
                        return

                    if path == "/api/v1/profiles":
                        profiles = db.list_profiles()
                        items = []
                        for p in profiles:
                            sess = launcher.get_session(p["id"])
                            items.append({
                                "id": p["id"],
                                "serial_no": p["serial_no"],
                                "name": p["name"],
                                "group_id": p["group_id"],
                                "notes": p["notes"],
                                "kernel_type": p["kernel_type"],
                                "proxy_mode": p["proxy_mode"],
                                "running": sess is not None,
                                "session": sess.to_dict() if sess else None,
                            })
                        self._send_json(200, {"ok": True, "data": items})
                        return

                    parts = path.split("/")
                    # /api/v1/profiles/<id>
                    if len(parts) == 5 and parts[:4] == ["", "api", "v1", "profiles"]:
                        pid = parts[4]
                        prof = db.get_profile(pid)
                        if not prof:
                            self._send_json(404, {"ok": False, "error": "Profile not found"})
                            return
                        sess = launcher.get_session(pid)
                        self._send_json(200, {"ok": True, "data": prof, "session": sess.to_dict() if sess else None})
                        return

                    # /api/v1/profiles/<id>/cookies
                    if len(parts) == 6 and parts[:4] == ["", "api", "v1", "profiles"] and parts[5] == "cookies":
                        pid = parts[4]
                        sess = launcher.get_session(pid)
                        if not sess:
                            self._send_json(400, {"ok": False, "error": "环境未启动，无法通过 CDP 导出 Cookie"})
                            return
                        cookies = export_cookies_via_cdp(sess.cdp_port)
                        self._send_json(200, {"ok": True, "count": len(cookies), "cookies": cookies})
                        return

                    self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def do_POST(self) -> None:
                path = urlparse(self.path).path.rstrip("/")
                try:
                    body = self._read_json()

                    if path == "/api/v1/profiles":
                        created = db.create_profile(body)
                        self._send_json(200, {"ok": True, "data": created})
                        return

                    if path == "/api/v1/windows/tile":
                        cols = int(body.get("cols") or 0)
                        pids = [s.pid for s in launcher.list_sessions()]
                        count = tile_windows_grid(pids, cols=cols)
                        self._send_json(200, {"ok": True, "tiled": count})
                        return

                    parts = path.split("/")
                    if len(parts) == 6 and parts[:4] == ["", "api", "v1", "profiles"]:
                        pid, action = parts[4], parts[5]
                        if action == "start":
                            sess = launcher.start_profile(pid)
                            info = wait_for_cdp_ready(sess.cdp_port, timeout=8.0)
                            if info and info.get("webSocketDebuggerUrl"):
                                sess.ws_endpoint = info["webSocketDebuggerUrl"]
                            self._send_json(200, {"ok": True, "data": sess.to_dict()})
                            return

                        if action == "stop":
                            stopped = launcher.stop_profile(pid)
                            self._send_json(200, {"ok": True, "stopped": stopped})
                            return

                        if action == "cookies":
                            cookies = body.get("cookies") if isinstance(body, dict) else []
                            if not isinstance(cookies, list):
                                self._send_json(400, {"ok": False, "error": "cookies 字段必须是数组"})
                                return
                            sess = launcher.get_session(pid)
                            if sess:
                                n = import_cookies_via_cdp(sess.cdp_port, cookies)
                                self._send_json(200, {"ok": True, "imported": n, "mode": "live_cdp"})
                            else:
                                db.set_pending_cookies(pid, json.dumps(cookies, ensure_ascii=False))
                                self._send_json(200, {"ok": True, "imported": len(cookies), "mode": "queued_for_next_launch"})
                            return

                    self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def do_DELETE(self) -> None:
                path = urlparse(self.path).path.rstrip("/")
                parts = path.split("/")
                try:
                    if len(parts) == 5 and parts[:4] == ["", "api", "v1", "profiles"]:
                        pid = parts[4]
                        launcher.stop_profile(pid)
                        db.delete_profile(pid, remove_data_dir=True)
                        self._send_json(200, {"ok": True, "deleted": pid})
                        return
                    self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

        try:
            self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
            self._httpd.daemon_threads = True
            self._thread = threading.Thread(target=self._httpd.serve_forever, name="LYPowerLocalAPI", daemon=True)
            self._thread.start()
            return True, f"http://{self.host}:{self.port}"
        except OSError as exc:
            self._httpd = None
            return False, f"端口 {self.port} 启动失败: {exc}"

    def stop(self) -> None:
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
