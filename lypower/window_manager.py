"""Windows 原生多窗口自动平铺排列与实时键鼠/动作同步器（纯 ctypes，零额外依赖）"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple

from .cdp_client import (
    cdp_dispatch_key,
    cdp_dispatch_mouse_ratio,
    cdp_history_step,
    cdp_insert_text,
    cdp_navigate,
    cdp_new_tab,
    cdp_reload,
)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

SW_RESTORE = 9
SW_MINIMIZE = 6
SWP_NOZORDER = 0x0004
SWP_SHOWWINDOW = 0x0040
SPI_GETWORKAREA = 0x0030

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104

ULONG_PTR = wintypes.WPARAM


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_longlong
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK


def get_work_area() -> Tuple[int, int, int, int]:
    """获取主显示器可用工作区 (left, top, right, bottom)"""
    rect = wintypes.RECT()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    return rect.left, rect.top, rect.right, rect.bottom


def _collect_descendant_pids(root_pid: int) -> set[int]:
    """通过 Windows Toolhelp32 快照查找主进程及其子进程 PID"""
    pids = {root_pid}
    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ULONG_PTR),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        return pids
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        edges: List[Tuple[int, int]] = []
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                edges.append((pe.th32ParentProcessID, pe.th32ProcessID))
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
        changed = True
        while changed:
            changed = False
            for parent, child in edges:
                if parent in pids and child not in pids:
                    pids.add(child)
                    changed = True
    finally:
        kernel32.CloseHandle(snap)
    return pids


def find_hwnd_for_pid(pid: int) -> Optional[int]:
    """查找指定浏览器进程对应的主顶层窗口 HWND"""
    target_pids = _collect_descendant_pids(pid)
    candidates: List[int] = []

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        win_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
        if win_pid.value not in target_pids:
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        title_len = user32.GetWindowTextLengthW(hwnd)
        if cls_buf.value.startswith("Chrome_WidgetWin") and title_len > 0:
            candidates.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    return candidates[0] if candidates else None


def find_render_viewport_rect(hwnd: int) -> Tuple[int, int, int, int]:
    """获取 Chromium 窗口内部网页渲染区 (Chrome_RenderWidgetHostHWND) 的屏幕矩形"""
    child = user32.FindWindowExW(hwnd, 0, "Chrome_RenderWidgetHostHWND", None)
    rect = wintypes.RECT()
    if child:
        user32.GetWindowRect(child, ctypes.byref(rect))
        if rect.right > rect.left and rect.bottom > rect.top:
            return rect.left, rect.top, rect.right, rect.bottom

    # 兜底：使用窗口矩形扣除顶部标签栏+地址栏约 88px
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left + 8, rect.top + 88, rect.right - 8, rect.bottom - 8


def tile_windows_grid(pids: List[int], cols: int = 0) -> int:
    """将运行中的浏览器窗口自动网格平铺到屏幕工作区"""
    hwnds = [h for pid in pids if (h := find_hwnd_for_pid(pid))]
    n = len(hwnds)
    if n == 0:
        return 0
    left, top, right, bottom = get_work_area()
    aw = right - left
    ah = bottom - top

    if cols <= 0:
        cols = math.ceil(math.sqrt(n))
    cols = max(1, min(cols, n))
    rows = math.ceil(n / cols)
    cell_w = aw // cols
    cell_h = ah // rows

    for idx, hwnd in enumerate(hwnds):
        r = idx // cols
        c = idx % cols
        x = left + c * cell_w
        y = top + r * cell_h
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.MoveWindow(hwnd, x, y, cell_w, cell_h, True)
    return n


def tile_windows_cascade(pids: List[int]) -> int:
    """将运行中的浏览器窗口层叠排列"""
    hwnds = [h for pid in pids if (h := find_hwnd_for_pid(pid))]
    if not hwnds:
        return 0
    left, top, right, bottom = get_work_area()
    w = min(1180, int((right - left) * 0.72))
    h = min(780, int((bottom - top) * 0.78))
    step = 36
    for idx, hwnd in enumerate(hwnds):
        x = left + 20 + (idx % 10) * step
        y = top + 20 + (idx % 10) * step
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.MoveWindow(hwnd, x, y, w, h, True)
        user32.SetForegroundWindow(hwnd)
    return len(hwnds)


def focus_window(pid: int) -> bool:
    hwnd = find_hwnd_for_pid(pid)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


def minimize_all_windows(pids: List[int]) -> int:
    cnt = 0
    for pid in pids:
        hwnd = find_hwnd_for_pid(pid)
        if hwnd:
            user32.ShowWindow(hwnd, SW_MINIMIZE)
            cnt += 1
    return cnt


def restore_all_windows(pids: List[int]) -> int:
    cnt = 0
    for pid in pids:
        hwnd = find_hwnd_for_pid(pid)
        if hwnd:
            user32.ShowWindow(hwnd, SW_RESTORE)
            cnt += 1
    return cnt


# 常用特殊按键映射
SPECIAL_VK_MAP: Dict[int, str] = {
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x1B: "Escape",
    0x20: " ",
    0x25: "ArrowLeft",
    0x26: "ArrowUp",
    0x27: "ArrowRight",
    0x28: "ArrowDown",
    0x2E: "Delete",
    0x24: "Home",
    0x23: "End",
    0x21: "PageUp",
    0x22: "PageDown",
}


class WindowSynchronizer:
    """
    轻量窗口同步器：
    1. 支持实时监听主控窗口（Master）内的鼠标点击、滚轮与键盘输入，通过 CDP 按视口比例实时同步到所有受控窗口（Slaves）
    2. 支持一键快捷动作广播（同步跳转网址、新建标签页、刷新、前进/后退、统一输入文本）
    """

    def __init__(self, on_status: Optional[Callable[[str], None]] = None) -> None:
        self.on_status = on_status
        self._active = False
        self._master_hwnd: int = 0
        self._slave_ports: List[int] = []
        self._hook_thread: Optional[threading.Thread] = None
        self._hook_thread_id: int = 0
        self._worker_thread: Optional[threading.Thread] = None
        self._queue: "queue.Queue[Tuple[str, tuple]]" = queue.Queue(maxsize=256)
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="LYSync")
        self._mouse_proc = None
        self._kbd_proc = None

    @property
    def active(self) -> bool:
        return self._active

    def start_realtime_sync(self, master_pid: int, slave_cdp_ports: List[int]) -> Tuple[bool, str]:
        self.stop_realtime_sync()
        hwnd = find_hwnd_for_pid(master_pid)
        if not hwnd:
            return False, "未找到主控浏览器窗口，请先确保主控环境已启动。"
        if not slave_cdp_ports:
            return False, "请至少勾选 1 个已启动的受控窗口。"

        self._master_hwnd = hwnd
        self._slave_ports = list(slave_cdp_ports)
        self._active = True

        # 置顶主控窗口方便操作
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)

        self._worker_thread = threading.Thread(target=self._dispatch_loop, name="LYSyncWorker", daemon=True)
        self._worker_thread.start()

        self._hook_thread = threading.Thread(target=self._hook_loop, name="LYSyncHook", daemon=True)
        self._hook_thread.start()
        return True, f"实时同步已开启：1 个主控窗口 -> {len(self._slave_ports)} 个受控窗口"

    def stop_realtime_sync(self) -> None:
        if not self._active:
            return
        self._active = False
        if self._hook_thread_id:
            # 向 Hook 消息循环投递 WM_QUIT (0x0012)
            user32.PostThreadMessageW(self._hook_thread_id, 0x0012, 0, 0)
            self._hook_thread_id = 0
        try:
            self._queue.put_nowait(("quit", ()))
        except queue.Full:
            pass

    def _enqueue(self, kind: str, payload: tuple) -> None:
        try:
            self._queue.put_nowait((kind, payload))
        except queue.Full:
            pass

    def _hook_loop(self) -> None:
        self._hook_thread_id = kernel32.GetCurrentThreadId()

        def mouse_cb(nCode: int, wParam: int, lParam: int) -> int:
            if nCode >= 0 and self._active and user32.GetForegroundWindow() == self._master_hwnd:
                if wParam in (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MOUSEWHEEL):
                    info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    left, top, right, bottom = find_render_viewport_rect(self._master_hwnd)
                    w = max(1, right - left)
                    h = max(1, bottom - top)
                    if left <= info.pt.x <= right and top <= info.pt.y <= bottom:
                        rx = (info.pt.x - left) / w
                        ry = (info.pt.y - top) / h
                        if wParam == WM_LBUTTONDOWN:
                            self._enqueue("mouse", ("mousePressed", rx, ry, "left", 1, 0.0))
                        elif wParam == WM_LBUTTONUP:
                            self._enqueue("mouse", ("mouseReleased", rx, ry, "left", 1, 0.0))
                        elif wParam == WM_RBUTTONDOWN:
                            self._enqueue("mouse", ("mousePressed", rx, ry, "right", 1, 0.0))
                        elif wParam == WM_RBUTTONUP:
                            self._enqueue("mouse", ("mouseReleased", rx, ry, "right", 1, 0.0))
                        elif wParam == WM_MOUSEWHEEL:
                            delta_raw = ctypes.c_short(info.mouseData >> 16).value
                            self._enqueue("mouse", ("mouseWheel", rx, ry, "none", 0, float(-delta_raw)))
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        def kbd_cb(nCode: int, wParam: int, lParam: int) -> int:
            if nCode >= 0 and self._active and user32.GetForegroundWindow() == self._master_hwnd:
                if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    vk = int(info.vkCode)
                    # 忽略纯修饰键本身
                    if vk not in (0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C):
                        if vk in SPECIAL_VK_MAP:
                            key_name = SPECIAL_VK_MAP[vk]
                            txt = "\r" if vk == 0x0D else (" " if vk == 0x20 else "")
                            self._enqueue("key", (vk, key_name, txt))
                        else:
                            # 转为可见字符
                            kbd_state = (ctypes.c_ubyte * 256)()
                            if user32.GetAsyncKeyState(0x10) & 0x8000:
                                kbd_state[0x10] = 0x80
                            if user32.GetKeyState(0x14) & 0x0001:
                                kbd_state[0x14] = 0x01
                            buf = ctypes.create_unicode_buffer(8)
                            rc = user32.ToUnicode(vk, info.scanCode, kbd_state, buf, 8, 0)
                            if rc > 0 and buf.value:
                                self._enqueue("text", (buf.value,))
                            else:
                                self._enqueue("key", (vk, "", ""))
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._mouse_proc = HOOKPROC(mouse_cb)
        self._kbd_proc = HOOKPROC(kbd_cb)
        h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, None, 0)
        h_kbd = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kbd_proc, None, 0)

        msg = wintypes.MSG()
        try:
            while self._active and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if h_mouse:
                user32.UnhookWindowsHookEx(h_mouse)
            if h_kbd:
                user32.UnhookWindowsHookEx(h_kbd)

    def _dispatch_loop(self) -> None:
        while self._active:
            try:
                kind, payload = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if kind == "quit":
                break
            ports = list(self._slave_ports)
            if kind == "mouse":
                ev_type, rx, ry, btn, clicks, dy = payload
                for p in ports:
                    self._pool.submit(self._safe_call, cdp_dispatch_mouse_ratio, p, ev_type, rx, ry, btn, clicks, dy)
            elif kind == "text":
                (txt,) = payload
                for p in ports:
                    self._pool.submit(self._safe_call, cdp_insert_text, p, txt)
            elif kind == "key":
                vk, key_name, txt = payload
                for p in ports:
                    self._pool.submit(self._safe_key_press, p, vk, key_name, txt)

    @staticmethod
    def _safe_call(fn, *args) -> None:
        try:
            fn(*args)
        except Exception:
            pass

    @staticmethod
    def _safe_key_press(port: int, vk: int, key_name: str, txt: str) -> None:
        try:
            cdp_dispatch_key(port, "rawKeyDown", vk, text=txt, key=key_name)
            if txt:
                cdp_dispatch_key(port, "char", vk, text=txt, key=key_name)
            cdp_dispatch_key(port, "keyUp", vk, key=key_name)
        except Exception:
            pass

    # ---------------- 一键快捷广播 ----------------
    def broadcast_action(self, cdp_ports: List[int], action: str, arg: str = "") -> int:
        futs = []
        for p in cdp_ports:
            if action == "navigate":
                futs.append(self._pool.submit(self._safe_call, cdp_navigate, p, arg))
            elif action == "new_tab":
                futs.append(self._pool.submit(self._safe_call, cdp_new_tab, p, arg or "about:blank"))
            elif action == "reload":
                futs.append(self._pool.submit(self._safe_call, cdp_reload, p))
            elif action == "back":
                futs.append(self._pool.submit(self._safe_call, cdp_history_step, p, -1))
            elif action == "forward":
                futs.append(self._pool.submit(self._safe_call, cdp_history_step, p, 1))
            elif action == "text":
                futs.append(self._pool.submit(self._safe_call, cdp_insert_text, p, arg))
        for f in futs:
            f.result(timeout=5)
        return len(cdp_ports)
