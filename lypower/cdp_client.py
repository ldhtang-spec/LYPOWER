"""Chrome DevTools Protocol (CDP) 客户端：指纹覆盖、Cookie 导入导出、窗口动作广播"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

import requests
from websockets.sync.client import connect as ws_connect

from .fingerprint import build_cdp_ua_metadata


def _local_http() -> requests.Session:
    """创建绕过系统代理的本地 HTTP 会话，防止本机代理软件劫持 127.0.0.1"""
    s = requests.Session()
    s.trust_env = False
    return s


def wait_for_cdp_ready(cdp_port: int, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
    url = f"http://127.0.0.1:{cdp_port}/json/version"
    deadline = time.time() + timeout
    sess = _local_http()
    while time.time() < deadline:
        try:
            r = sess.get(url, timeout=1.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        time.sleep(0.25)
    return None


def list_cdp_pages(cdp_port: int) -> List[Dict[str, Any]]:
    sess = _local_http()
    try:
        r = sess.get(f"http://127.0.0.1:{cdp_port}/json/list", timeout=2.5)
        if r.status_code == 200:
            items = r.json()
            return [i for i in items if i.get("type") == "page" and i.get("webSocketDebuggerUrl")]
    except Exception:
        pass
    return []


def cdp_call_batch(ws_url: str, commands: List[tuple[str, Dict[str, Any]]], timeout: float = 5.0) -> List[Dict[str, Any]]:
    """在单次 WebSocket 连接上批量执行 CDP 命令，极低延迟"""
    results: List[Dict[str, Any]] = []
    with ws_connect(ws_url, open_timeout=timeout, close_timeout=2.0, max_size=32 * 1024 * 1024) as ws:
        for idx, (method, params) in enumerate(commands, start=1):
            ws.send(json.dumps({"id": idx, "method": method, "params": params or {}}))
            while True:
                raw = ws.recv(timeout=timeout)
                msg = json.loads(raw)
                if msg.get("id") == idx:
                    results.append(msg.get("result") or {})
                    break
    return results


def cdp_call(ws_url: str, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 5.0) -> Dict[str, Any]:
    res = cdp_call_batch(ws_url, [(method, params or {})], timeout=timeout)
    return res[0] if res else {}


def run_persistent_cdp_keeper(
    cdp_port: int,
    fp: Dict[str, Any],
    is_native_fp: bool,
    stealth_js: str,
    is_alive_fn,
    stop_event,
    on_ready=None,
    startup_urls: Optional[List[str]] = None,
) -> None:
    """
    维持单个极轻量的 Browser 级 CDP WebSocket 连接（Target.setAutoAttach + waitForDebuggerOnStart）。
    1. 覆盖 page / iframe / worker / service_worker，彻底消除 WebWorker 时区与 UA 不一致漏洞。
    2. 新开标签页在执行首行页面 JS 前即完成指纹覆写再放行（零竞态）。
    3. 初始页面就绪并写入预置 Cookie 后再自动导航到 startup_urls，确保首屏即 100% 带完整指纹与 Cookie。
    """
    info = wait_for_cdp_ready(cdp_port, timeout=10.0)
    if not info or not info.get("webSocketDebuggerUrl"):
        return
    browser_ws = info["webSocketDebuggerUrl"]

    emulation_cmds: List[tuple[str, Dict[str, Any]]] = []
    tz = fp.get("timezone")
    if tz:
        emulation_cmds.append(("Emulation.setTimezoneOverride", {"timezoneId": tz}))
    lang = fp.get("language")
    if lang:
        emulation_cmds.append(("Emulation.setLocaleOverride", {"locale": lang}))
    if fp.get("geolocation_mode") == "allow":
        emulation_cmds.append((
            "Emulation.setGeolocationOverride",
            {
                "latitude": float(fp.get("geo_latitude", 40.7128)),
                "longitude": float(fp.get("geo_longitude", -74.0060)),
                "accuracy": float(fp.get("geo_accuracy", 50)),
            },
        ))
    if not (is_native_fp and fp.get("prefer_native_kernel_fp", True)) and fp.get("user_agent"):
        langs = fp.get("languages") or [lang or "en-US"]
        emulation_cmds.append((
            "Emulation.setUserAgentOverride",
            {
                "userAgent": fp["user_agent"],
                "acceptLanguage": ",".join(langs),
                "platform": fp.get("platform", "Win32"),
                "userAgentMetadata": build_cdp_ua_metadata(fp),
            },
        ))

    page_cmds: List[tuple[str, Dict[str, Any]]] = []
    if stealth_js:
        page_cmds.append(("Page.enable", {}))
        page_cmds.append(("Page.addScriptToEvaluateOnNewDocument", {"source": stealth_js}))
        page_cmds.append(("Runtime.evaluate", {"expression": stealth_js, "silent": True}))
    page_cmds.extend(emulation_cmds)

    msg_id = 1

    def _send(ws, method: str, params: Dict[str, Any], session_id: Optional[str] = None) -> int:
        nonlocal msg_id
        cid = msg_id
        msg_id += 1
        payload: Dict[str, Any] = {"id": cid, "method": method, "params": params}
        if session_id:
            payload["sessionId"] = session_id
        ws.send(json.dumps(payload))
        return cid

    try:
        with ws_connect(browser_ws, open_timeout=5.0, close_timeout=2.0, max_size=16 * 1024 * 1024) as ws:
            _send(ws, "Target.setDiscoverTargets", {"discover": True})
            _send(ws, "Target.setAutoAttach", {
                "autoAttach": True,
                "waitForDebuggerOnStart": True,
                "flatten": True,
            })
            # 主动附着启动时已存在的初始页面
            for page in list_cdp_pages(cdp_port):
                if page.get("id"):
                    _send(ws, "Target.attachToTarget", {"targetId": page["id"], "flatten": True})

            attached_sessions: set[str] = set()
            handled_targets: set[str] = set()
            startup_done = False
            pending_startup: Optional[tuple[int, str]] = None  # (ack_msg_id, session_id)

            def _run_startup_once(first_sid: str) -> None:
                nonlocal startup_done
                if startup_done:
                    return
                startup_done = True
                if on_ready:
                    try:
                        on_ready(browser_ws)
                    except Exception:
                        pass
                urls = [u.strip() for u in (startup_urls or []) if u.strip() and u.strip() != "about:blank"]
                if urls:
                    first_url = urls[0]
                    if not first_url.startswith(("http://", "https://", "about:", "chrome://", "data:")):
                        first_url = "https://" + first_url
                    _send(ws, "Page.navigate", {"url": first_url}, session_id=first_sid)
                    for extra_u in urls[1:]:
                        if not extra_u.startswith(("http://", "https://", "about:", "chrome://", "data:")):
                            extra_u = "https://" + extra_u
                        _send(ws, "Target.createTarget", {"url": extra_u})

            while is_alive_fn() and not stop_event.is_set():
                try:
                    raw = ws.recv(timeout=1.0)
                except TimeoutError:
                    if pending_startup and not startup_done:
                        _run_startup_once(pending_startup[1])
                        pending_startup = None
                    elif not startup_done and on_ready:
                        startup_done = True
                        try:
                            on_ready(browser_ws)
                        except Exception:
                            pass
                    continue
                except Exception:
                    break
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue

                # 等待首屏所有指纹/时区命令被 Chrome 确认后再导航，彻底杜绝首屏竞态
                if pending_startup and msg.get("id") == pending_startup[0]:
                    sid_to_nav = pending_startup[1]
                    pending_startup = None
                    _run_startup_once(sid_to_nav)
                    continue

                if msg.get("method") == "Target.attachedToTarget":
                    p = msg.get("params") or {}
                    sid = p.get("sessionId")
                    tinfo = p.get("targetInfo") or {}
                    tid = tinfo.get("targetId") or sid
                    ttype = tinfo.get("type", "")
                    waiting = bool(p.get("waitingForDebugger"))
                    if sid and sid not in attached_sessions:
                        attached_sessions.add(sid)
                        last_cid = 0
                        already_handled = tid in handled_targets
                        if not already_handled:
                            handled_targets.add(tid)
                        try:
                            if not already_handled:
                                if ttype in ("page", "iframe"):
                                    # 子级也开启 autoAttach，确保页面内 WebWorker/OOPIF 同步继承时区与 UA
                                    _send(ws, "Target.setAutoAttach", {
                                        "autoAttach": True,
                                        "waitForDebuggerOnStart": True,
                                        "flatten": True,
                                    }, session_id=sid)
                                    for m, prm in page_cmds:
                                        last_cid = _send(ws, m, prm, session_id=sid)
                                elif ttype in ("worker", "service_worker", "shared_worker"):
                                    for m, prm in emulation_cmds:
                                        last_cid = _send(ws, m, prm, session_id=sid)
                        finally:
                            if waiting:
                                last_cid = _send(ws, "Runtime.runIfWaitingForDebugger", {}, session_id=sid)
                        if not already_handled and ttype == "page" and not startup_done and pending_startup is None:
                            if last_cid:
                                pending_startup = (last_cid, sid)
                            else:
                                _run_startup_once(sid)
                elif msg.get("method") == "Target.detachedFromTarget":
                    sid = (msg.get("params") or {}).get("sessionId")
                    if sid:
                        attached_sessions.discard(sid)
    except Exception:
        pass


def apply_cdp_overrides(
    cdp_port: int,
    fp: Dict[str, Any],
    is_native_fp: bool = False,
    stealth_js: str = "",
    patched_target_ids: Optional[set] = None,
) -> set:
    """对已打开的页面应用引擎级时区、语言、地理位置、UA Client Hints 与隐身脚本覆写（兼容 Chrome 137+）"""
    patched = patched_target_ids if patched_target_ids is not None else set()
    pages = list_cdp_pages(cdp_port)
    if not pages:
        return patched

    cmds: List[tuple[str, Dict[str, Any]]] = []
    if stealth_js:
        cmds.append(("Page.enable", {}))
        cmds.append(("Page.addScriptToEvaluateOnNewDocument", {"source": stealth_js}))
        cmds.append(("Runtime.evaluate", {"expression": stealth_js, "silent": True}))
    tz = fp.get("timezone")
    if tz:
        cmds.append(("Emulation.setTimezoneOverride", {"timezoneId": tz}))
    lang = fp.get("language")
    if lang:
        cmds.append(("Emulation.setLocaleOverride", {"locale": lang}))
    if fp.get("geolocation_mode") == "allow":
        cmds.append((
            "Emulation.setGeolocationOverride",
            {
                "latitude": float(fp.get("geo_latitude", 40.7128)),
                "longitude": float(fp.get("geo_longitude", -74.0060)),
                "accuracy": float(fp.get("geo_accuracy", 50)),
            },
        ))
    if not (is_native_fp and fp.get("prefer_native_kernel_fp", True)) and fp.get("user_agent"):
        langs = fp.get("languages") or [lang or "en-US"]
        cmds.append((
            "Emulation.setUserAgentOverride",
            {
                "userAgent": fp["user_agent"],
                "acceptLanguage": ",".join(langs),
                "platform": fp.get("platform", "Win32"),
                "userAgentMetadata": build_cdp_ua_metadata(fp),
            },
        ))

    if not cmds:
        return patched

    for page in pages:
        tid = page.get("id") or page.get("webSocketDebuggerUrl")
        if tid in patched:
            continue
        try:
            cdp_call_batch(page["webSocketDebuggerUrl"], cmds, timeout=4.0)
            patched.add(tid)
        except Exception:
            pass
    return patched


# ---------------- Cookie 管理 ----------------
def export_cookies_via_cdp(cdp_port: int) -> List[Dict[str, Any]]:
    """通过 CDP 导出浏览器全部 Cookie（支持 HttpOnly 与 Secure）"""
    pages = list_cdp_pages(cdp_port)
    if pages:
        ws_url = pages[0]["webSocketDebuggerUrl"]
        res = cdp_call(ws_url, "Network.getAllCookies", {})
        cookies = res.get("cookies")
        if isinstance(cookies, list):
            return cookies

    # 退回到 Browser-level Storage.getCookies
    ver = wait_for_cdp_ready(cdp_port, timeout=2.0)
    if ver and ver.get("webSocketDebuggerUrl"):
        res = cdp_call(ver["webSocketDebuggerUrl"], "Storage.getCookies", {})
        return res.get("cookies") or []
    return []


def normalize_cookie_for_cdp(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = str(c.get("name") or "").strip()
    if not name:
        return None
    val = str(c.get("value") if c.get("value") is not None else "")
    domain = str(c.get("domain") or "").strip()
    url = str(c.get("url") or "").strip()
    if not domain and not url:
        return None

    out: Dict[str, Any] = {
        "name": name,
        "value": val,
        "path": str(c.get("path") or "/"),
        "secure": bool(c.get("secure", False)),
        "httpOnly": bool(c.get("httpOnly", False)),
    }
    if domain:
        out["domain"] = domain
    if url:
        out["url"] = url

    exp = c.get("expires") if c.get("expires") is not None else c.get("expirationDate")
    if exp is not None:
        try:
            exp_f = float(exp)
            if exp_f > 0:
                out["expires"] = exp_f
        except (TypeError, ValueError):
            pass

    ss = str(c.get("sameSite") or "").lower()
    if ss in ("strict", "lax", "none"):
        out["sameSite"] = ss.capitalize()
        if ss == "none":
            out["secure"] = True
    return out


def import_cookies_via_cdp(cdp_port: int, cookies: List[Dict[str, Any]]) -> int:
    cleaned = [nc for c in cookies if (nc := normalize_cookie_for_cdp(c)) is not None]
    if not cleaned:
        return 0

    pages = list_cdp_pages(cdp_port)
    if pages:
        ws_url = pages[0]["webSocketDebuggerUrl"]
        cdp_call(ws_url, "Network.setCookies", {"cookies": cleaned}, timeout=8.0)
        return len(cleaned)

    ver = wait_for_cdp_ready(cdp_port, timeout=2.0)
    if ver and ver.get("webSocketDebuggerUrl"):
        cdp_call(ver["webSocketDebuggerUrl"], "Storage.setCookies", {"cookies": cleaned}, timeout=8.0)
        return len(cleaned)
    return 0


def parse_cookies_text(text: str) -> List[Dict[str, Any]]:
    """自动识别 JSON（EditThisCookie/Cookie-Editor/CDP）或 Netscape cookies.txt 格式"""
    raw = text.strip()
    if not raw:
        return []
    # 尝试 JSON
    if raw.startswith("[") or raw.startswith("{"):
        data = json.loads(raw)
        if isinstance(data, list):
            return [c for c in data if isinstance(c, dict)]
        if isinstance(data, dict) and isinstance(data.get("cookies"), list):
            return [c for c in data["cookies"] if isinstance(c, dict)]
        raise ValueError("JSON Cookie 格式应为数组或包含 cookies 字段的对象")

    # 尝试 Netscape cookies.txt
    cookies: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        ln = line.strip()
        if not ln or (ln.startswith("#") and not ln.startswith("#HttpOnly_")):
            continue
        http_only = False
        if ln.startswith("#HttpOnly_"):
            http_only = True
            ln = ln[len("#HttpOnly_"):]
        parts = ln.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, secure, expires, name, value = parts[:7]
        c: Dict[str, Any] = {
            "domain": domain,
            "path": path or "/",
            "secure": secure.upper() == "TRUE",
            "httpOnly": http_only,
            "name": name,
            "value": value,
        }
        try:
            exp_val = float(expires)
            if exp_val > 0:
                c["expires"] = exp_val
        except ValueError:
            pass
        cookies.append(c)
    if not cookies:
        raise ValueError("未能识别有效的 JSON 或 Netscape Cookie 内容")
    return cookies


def format_cookies_netscape(cookies: List[Dict[str, Any]]) -> str:
    lines = ["# Netscape HTTP Cookie File", "# Exported by LYPOWER (乐游指纹浏览器)", ""]
    for c in cookies:
        domain = str(c.get("domain") or "")
        if not domain:
            continue
        prefix = "#HttpOnly_" if c.get("httpOnly") else ""
        flag = "TRUE" if domain.startswith(".") else "FALSE"
        path = str(c.get("path") or "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        exp = int(float(c.get("expires") or c.get("expirationDate") or 0))
        name = str(c.get("name") or "")
        val = str(c.get("value") or "")
        lines.append(f"{prefix}{domain}\t{flag}\t{path}\t{secure}\t{exp}\t{name}\t{val}")
    return "\n".join(lines) + "\n"


# ---------------- 窗口同步动作（基于 CDP，不抢焦点） ----------------
def get_active_page_ws(cdp_port: int) -> Optional[str]:
    pages = list_cdp_pages(cdp_port)
    return pages[0]["webSocketDebuggerUrl"] if pages else None


def cdp_navigate(cdp_port: int, url: str) -> None:
    if not url.startswith(("http://", "https://", "about:", "chrome://", "data:")):
        url = "https://" + url
    ws = get_active_page_ws(cdp_port)
    if ws:
        cdp_call(ws, "Page.navigate", {"url": url})


def cdp_new_tab(cdp_port: int, url: str = "about:blank") -> None:
    if url and url != "about:blank" and not url.startswith(("http://", "https://", "about:", "chrome://", "data:")):
        url = "https://" + url
    sess = _local_http()
    try:
        sess.put(f"http://127.0.0.1:{cdp_port}/json/new?{url}", timeout=2.5)
    except Exception:
        ws = get_active_page_ws(cdp_port)
        if ws:
            cdp_call(ws, "Target.createTarget", {"url": url or "about:blank"})


def cdp_reload(cdp_port: int) -> None:
    ws = get_active_page_ws(cdp_port)
    if ws:
        cdp_call(ws, "Page.reload", {"ignoreCache": False})


def cdp_history_step(cdp_port: int, delta: int) -> None:
    ws = get_active_page_ws(cdp_port)
    if not ws:
        return
    hist = cdp_call(ws, "Page.getNavigationHistory", {})
    idx = hist.get("currentIndex", 0)
    entries = hist.get("entries") or []
    target_idx = idx + delta
    if 0 <= target_idx < len(entries):
        cdp_call(ws, "Page.navigateToHistoryEntry", {"entryId": entries[target_idx]["id"]})


def cdp_insert_text(cdp_port: int, text: str) -> None:
    ws = get_active_page_ws(cdp_port)
    if ws and text:
        cdp_call(ws, "Input.insertText", {"text": text})


def cdp_dispatch_mouse_ratio(
    cdp_port: int,
    event_type: str,
    rx: float,
    ry: float,
    button: str = "left",
    click_count: int = 1,
    delta_y: float = 0.0,
) -> None:
    """按视口比例 (rx, ry) 派发鼠标事件到目标窗口（兼容不同分辨率）"""
    ws = get_active_page_ws(cdp_port)
    if not ws:
        return
    metrics = cdp_call(ws, "Page.getLayoutMetrics", {})
    vp = metrics.get("cssVisualViewport") or metrics.get("visualViewport") or {}
    vw = float(vp.get("clientWidth") or 1200)
    vh = float(vp.get("clientHeight") or 800)
    x = max(1.0, min(vw - 1.0, rx * vw))
    y = max(1.0, min(vh - 1.0, ry * vh))

    params: Dict[str, Any] = {
        "type": event_type,
        "x": x,
        "y": y,
    }
    if event_type == "mouseWheel":
        params["deltaX"] = 0
        params["deltaY"] = delta_y
    else:
        params["button"] = button
        params["clickCount"] = click_count
    cdp_call(ws, "Input.dispatchMouseEvent", params)


def cdp_dispatch_key(cdp_port: int, event_type: str, vk_code: int, text: str = "", key: str = "") -> None:
    ws = get_active_page_ws(cdp_port)
    if not ws:
        return
    params: Dict[str, Any] = {
        "type": event_type,
        "windowsVirtualKeyCode": vk_code,
        "nativeVirtualKeyCode": vk_code,
    }
    if key:
        params["key"] = key
    if text:
        params["text"] = text
        params["unmodifiedText"] = text
    cdp_call(ws, "Input.dispatchKeyEvent", params)
