"""轻量级本地异步代理中转服务（支持 HTTP/HTTPS/SOCKS5 含账密免弹窗）与代理测速/地理定位"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import re
import socket
import struct
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote, urlparse

import requests


def parse_proxy_line(raw: str, default_protocol: str = "http") -> Optional[Dict[str, Any]]:
    """
    智能解析常见代理字符串格式：
    - protocol://user:pass@host:port
    - protocol://host:port
    - host:port:user:pass
    - user:pass@host:port
    - host:port
    """
    line = raw.strip()
    if not line or line.startswith("#"):
        return None

    # 1. URL 形式
    if "://" in line:
        parsed = urlparse(line)
        proto = (parsed.scheme or default_protocol).lower()
        if proto == "socks5h":
            proto = "socks5"
        if proto not in ("http", "https", "socks5"):
            proto = default_protocol
        if not parsed.hostname or not parsed.port:
            return None
        return {
            "protocol": proto,
            "host": parsed.hostname,
            "port": int(parsed.port),
            "username": parsed.username or "",
            "password": parsed.password or "",
        }

    # 2. user:pass@host:port
    if "@" in line:
        creds, addr = line.rsplit("@", 1)
        if ":" not in addr:
            return None
        host, port_s = addr.rsplit(":", 1)
        if not port_s.isdigit():
            return None
        user, pwd = (creds.split(":", 1) + [""])[:2]
        return {
            "protocol": default_protocol,
            "host": host.strip(),
            "port": int(port_s),
            "username": user.strip(),
            "password": pwd.strip(),
        }

    # 3. host:port:user:pass 或 host:port
    parts = line.split(":")
    if len(parts) == 2 and parts[1].isdigit():
        return {
            "protocol": default_protocol,
            "host": parts[0].strip(),
            "port": int(parts[1]),
            "username": "",
            "password": "",
        }
    if len(parts) >= 4 and parts[1].isdigit():
        return {
            "protocol": default_protocol,
            "host": parts[0].strip(),
            "port": int(parts[1]),
            "username": parts[2].strip(),
            "password": ":".join(parts[3:]).strip(),
        }
    return None


def build_requests_proxy_url(protocol: str, host: str, port: int, username: str = "", password: str = "") -> str:
    proto = protocol.lower()
    if proto == "socks5":
        proto = "socks5h"  # 远程 DNS 解析，避免本地 DNS 泄漏
    auth = ""
    if username or password:
        auth = f"{quote(username, safe='')}:{quote(password, safe='')}@"
    return f"{proto}://{auth}{host}:{port}"


def check_proxy(
    protocol: str = "direct",
    host: str = "",
    port: int = 0,
    username: str = "",
    password: str = "",
    timeout: int = 10,
) -> Dict[str, Any]:
    """检测代理连通性、延迟以及出口 IP / 国家 / 时区 / 经纬度"""
    proxies = None
    if protocol != "direct" and host and port:
        purl = build_requests_proxy_url(protocol, host, port, username, password)
        proxies = {"http": purl, "https": purl}

    endpoints = [
        ("ipwho", "https://ipwho.is/"),
        ("ipapi", "http://ip-api.com/json/?fields=status,message,country,countryCode,city,lat,lon,timezone,query"),
    ]
    last_err = ""
    for kind, url in endpoints:
        t0 = time.perf_counter()
        try:
            resp = requests.get(
                url,
                proxies=proxies,
                timeout=timeout,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            latency = int((time.perf_counter() - t0) * 1000)
            data = resp.json()
            if kind == "ipwho" and data.get("success", True) and data.get("ip"):
                tz_obj = data.get("timezone") or {}
                tz_id = tz_obj.get("id", "") if isinstance(tz_obj, dict) else str(tz_obj)
                return {
                    "ok": True,
                    "ip": data.get("ip", ""),
                    "country": data.get("country", ""),
                    "country_code": data.get("country_code", ""),
                    "city": data.get("city", ""),
                    "timezone": tz_id,
                    "lat": data.get("latitude"),
                    "lon": data.get("longitude"),
                    "latency_ms": latency,
                    "error": "",
                }
            if kind == "ipapi" and data.get("status") == "success":
                return {
                    "ok": True,
                    "ip": data.get("query", ""),
                    "country": data.get("country", ""),
                    "country_code": data.get("countryCode", ""),
                    "city": data.get("city", ""),
                    "timezone": data.get("timezone", ""),
                    "lat": data.get("lat"),
                    "lon": data.get("lon"),
                    "latency_ms": latency,
                    "error": "",
                }
            last_err = data.get("message") or f"API 返回异常: {resp.status_code}"
        except Exception as exc:
            last_err = str(exc)

    return {
        "ok": False,
        "ip": "",
        "country": "",
        "country_code": "",
        "city": "",
        "timezone": "",
        "lat": None,
        "lon": None,
        "latency_ms": -1,
        "error": last_err or "连接失败",
    }


def find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(32768)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _open_socks5_tunnel(
    upstream_host: str,
    upstream_port: int,
    username: str,
    password: str,
    target_host: str,
    target_port: int,
    timeout: float = 15.0,
) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """与上游 SOCKS5 服务器完成 RFC1928 + RFC1929 握手，强制远程域名解析（防止本地 DNS 泄漏）"""
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(upstream_host, upstream_port), timeout=timeout
    )
    try:
        # 1. 协商认证方式
        if username or password:
            writer.write(b"\x05\x02\x00\x02")  # NO AUTH + USER/PASS
        else:
            writer.write(b"\x05\x01\x00")
        await writer.drain()
        ver, method = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
        if ver != 5 or method == 0xFF:
            raise ConnectionError("SOCKS5 认证协商失败")

        # 2. 账密认证
        if method == 0x02:
            u = username.encode("utf-8")
            p = password.encode("utf-8")
            writer.write(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
            await writer.drain()
            _, status = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
            if status != 0:
                raise ConnectionError("SOCKS5 用户名或密码错误")

        # 3. CONNECT 命令（IP 字面量用 ATYP=0x01/0x04，域名用 ATYP=0x03 由代理端解析防本地 DNS 泄漏）
        try:
            ip_obj = ipaddress.ip_address(target_host)
            if ip_obj.version == 4:
                addr_part = b"\x01" + ip_obj.packed
            else:
                addr_part = b"\x04" + ip_obj.packed
        except ValueError:
            host_bytes = target_host.encode("utf-8")
            addr_part = b"\x03" + bytes([len(host_bytes)]) + host_bytes
        req = b"\x05\x01\x00" + addr_part + struct.pack("!H", target_port)
        writer.write(req)
        await writer.drain()

        head = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
        if head[1] != 0:
            raise ConnectionError(f"SOCKS5 CONNECT 失败，状态码={head[1]}")
        atyp = head[3]
        if atyp == 1:  # IPv4
            await reader.readexactly(4 + 2)
        elif atyp == 3:  # Domain
            dlen = (await reader.readexactly(1))[0]
            await reader.readexactly(dlen + 2)
        elif atyp == 4:  # IPv6
            await reader.readexactly(16 + 2)
        return reader, writer
    except Exception:
        writer.close()
        raise


class _LocalRelayInstance:
    """单个浏览器环境专属的本地 HTTP/CONNECT 代理中转"""

    def __init__(self, upstream: Dict[str, Any]) -> None:
        self.protocol = upstream.get("protocol", "http").lower()
        self.host = upstream["host"]
        self.port = int(upstream["port"])
        self.username = upstream.get("username", "")
        self.password = upstream.get("password", "")
        self.server: Optional[asyncio.AbstractServer] = None
        self.local_port: int = 0

    def _basic_auth_header(self) -> str:
        if not (self.username or self.password):
            return ""
        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return f"Proxy-Authorization: Basic {token}\r\n"

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sockets = self.server.sockets
        self.local_port = sockets[0].getsockname()[1] if sockets else 0
        return self.local_port

    async def stop(self) -> None:
        if self.server:
            self.server.close()
            try:
                await self.server.wait_closed()
            except Exception:
                pass
            self.server = None

    async def _handle_client(self, c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
        u_writer: Optional[asyncio.StreamWriter] = None
        try:
            raw_head = await asyncio.wait_for(c_reader.readuntil(b"\r\n\r\n"), timeout=15.0)
        except Exception:
            c_writer.close()
            return

        try:
            head_text = raw_head.decode("latin1")
            lines = head_text.split("\r\n")
            req_line = lines[0]
            parts = req_line.split(" ", 2)
            if len(parts) < 3:
                c_writer.close()
                return
            method, target, http_ver = parts

            if method.upper() == "CONNECT":
                # HTTPS / WSS 隧道
                if ":" in target:
                    t_host, t_port_s = target.rsplit(":", 1)
                    t_port = int(t_port_s)
                else:
                    t_host, t_port = target, 443

                if self.protocol == "socks5":
                    u_reader, u_writer = await _open_socks5_tunnel(
                        self.host, self.port, self.username, self.password, t_host, t_port
                    )
                    c_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await c_writer.drain()
                else:
                    # 上游为 HTTP/HTTPS 代理
                    u_reader, u_writer = await asyncio.wait_for(
                        asyncio.open_connection(self.host, self.port), timeout=15.0
                    )
                    auth_line = self._basic_auth_header()
                    fwd = f"CONNECT {t_host}:{t_port} HTTP/1.1\r\nHost: {t_host}:{t_port}\r\n{auth_line}\r\n"
                    u_writer.write(fwd.encode("latin1"))
                    await u_writer.drain()
                    resp_head = await asyncio.wait_for(u_reader.readuntil(b"\r\n\r\n"), timeout=15.0)
                    first_resp = resp_head.split(b"\r\n", 1)[0]
                    if b" 200 " not in first_resp:
                        c_writer.write(resp_head)
                        await c_writer.drain()
                        u_writer.close()
                        c_writer.close()
                        return
                    c_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await c_writer.drain()

                await asyncio.gather(
                    _pipe(c_reader, u_writer),
                    _pipe(u_reader, c_writer),
                    return_exceptions=True,
                )
            else:
                # 明文 HTTP 请求
                parsed = urlparse(target)
                t_host = parsed.hostname or ""
                t_port = parsed.port or 80
                if not t_host:
                    for ln in lines[1:]:
                        if ln.lower().startswith("host:"):
                            hval = ln.split(":", 1)[1].strip()
                            if ":" in hval:
                                t_host, tp = hval.rsplit(":", 1)
                                t_port = int(tp)
                            else:
                                t_host = hval
                            break

                if self.protocol == "socks5":
                    u_reader, u_writer = await _open_socks5_tunnel(
                        self.host, self.port, self.username, self.password, t_host, t_port
                    )
                    path = parsed.path or "/"
                    if parsed.query:
                        path += "?" + parsed.query
                    clean_headers = [
                        ln
                        for ln in lines[1:]
                        if ln and not ln.lower().startswith(("proxy-connection:", "proxy-authorization:"))
                    ]
                    out_req = f"{method} {path} {http_ver}\r\n" + "\r\n".join(clean_headers) + "\r\n\r\n"
                    u_writer.write(out_req.encode("latin1"))
                    await u_writer.drain()
                else:
                    u_reader, u_writer = await asyncio.wait_for(
                        asyncio.open_connection(self.host, self.port), timeout=15.0
                    )
                    clean_headers = [
                        ln for ln in lines[1:] if ln and not ln.lower().startswith("proxy-authorization:")
                    ]
                    auth_line = self._basic_auth_header().strip()
                    if auth_line:
                        clean_headers.append(auth_line)
                    out_req = f"{req_line}\r\n" + "\r\n".join(clean_headers) + "\r\n\r\n"
                    u_writer.write(out_req.encode("latin1"))
                    await u_writer.drain()

                await asyncio.gather(
                    _pipe(c_reader, u_writer),
                    _pipe(u_reader, c_writer),
                    return_exceptions=True,
                )
        except Exception:
            try:
                c_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                await c_writer.drain()
            except Exception:
                pass
        finally:
            try:
                c_writer.close()
            except Exception:
                pass
            if u_writer:
                try:
                    u_writer.close()
                except Exception:
                    pass


class ProxyRelayManager:
    """单例后台事件循环线程，统一管理所有环境的本地代理中转，极低资源占用"""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="LYPowerProxyRelay", daemon=True)
        self._thread.start()
        self._relays: Dict[str, _LocalRelayInstance] = {}
        self._lock = threading.Lock()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def start_relay(self, key: str, upstream: Dict[str, Any]) -> int:
        self.stop_relay(key)
        inst = _LocalRelayInstance(upstream)
        fut = asyncio.run_coroutine_threadsafe(inst.start(), self._loop)
        port = fut.result(timeout=5)
        with self._lock:
            self._relays[key] = inst
        return port

    def stop_relay(self, key: str) -> None:
        with self._lock:
            inst = self._relays.pop(key, None)
        if inst:
            try:
                fut = asyncio.run_coroutine_threadsafe(inst.stop(), self._loop)
                fut.result(timeout=3)
            except Exception:
                pass

    def stop_all(self) -> None:
        with self._lock:
            keys = list(self._relays.keys())
        for k in keys:
            self.stop_relay(k)
