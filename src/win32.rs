//! Windows 原生 API：Win11 DWM 毛玻璃特效、多窗口自动平铺排列、低开销 1 控 N 键鼠实时同步

use crate::cdp::{cdp_dispatch_key_press, cdp_dispatch_mouse_ratio, cdp_insert_text};
use parking_lot::Mutex;
use std::collections::HashSet;
use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU32, Ordering};
use std::sync::{Arc, OnceLock};
use tokio::sync::mpsc;
use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows_sys::Win32::Graphics::Dwm::{DwmExtendFrameIntoClientArea, DwmSetWindowAttribute};
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};
use windows_sys::Win32::System::Threading::GetCurrentThreadId;
use windows_sys::Win32::UI::Controls::MARGINS;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, GetKeyState, ToUnicode};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, DispatchMessageW, EnumWindows, FindWindowExW, GetClassNameW, GetForegroundWindow,
    GetMessageW, GetWindowRect, GetWindowTextLengthW, GetWindowThreadProcessId, IsWindowVisible,
    MoveWindow, PostThreadMessageW, SetForegroundWindow, SetLayeredWindowAttributes,
    SetWindowLongPtrW, GetWindowLongPtrW, SetWindowsHookExW, ShowWindow, SystemParametersInfoW,
    TranslateMessage, UnhookWindowsHookEx, GWL_EXSTYLE, KBDLLHOOKSTRUCT, LWA_ALPHA, MSG,
    MSLLHOOKSTRUCT, SPI_GETWORKAREA, SW_MINIMIZE, SW_RESTORE, WH_KEYBOARD_LL, WH_MOUSE_LL,
    WM_KEYDOWN, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEWHEEL, WM_QUIT, WM_RBUTTONDOWN, WM_RBUTTONUP,
    WM_SYSKEYDOWN, WS_EX_LAYERED,
};

fn hex_to_colorref(hex: &str) -> u32 {
    let h = hex.trim_start_matches('#');
    if h.len() != 6 {
        return 0x006E4A2D;
    }
    let r = u32::from_str_radix(&h[0..2], 16).unwrap_or(45);
    let g = u32::from_str_radix(&h[2..4], 16).unwrap_or(74);
    let b = u32::from_str_radix(&h[4..6], 16).unwrap_or(110);
    (b << 16) | (g << 8) | r
}

/// 为主窗口应用 Windows 11 原生 GPU DWM 毛玻璃特效（Acrylic / Mica / Mica Alt / None）
pub fn apply_win11_glass(hwnd: isize, backdrop: &str, is_dark: bool, border_hex: &str, window_opacity: u8) {
    unsafe {
        let h = hwnd as HWND;
        if h.is_null() {
            return;
        }
        let dark: i32 = if is_dark { 1 } else { 0 };
        let _ = DwmSetWindowAttribute(h, 20, &dark as *const _ as *const _, 4);

        let corner: i32 = 2; // DWMWCP_ROUND
        let _ = DwmSetWindowAttribute(h, 33, &corner as *const _ as *const _, 4);

        let border = hex_to_colorref(border_hex);
        let _ = DwmSetWindowAttribute(h, 34, &border as *const _ as *const _, 4);

        let (margins, sb_val): (MARGINS, i32) = if backdrop == "none" {
            (
                MARGINS { cxLeftWidth: 0, cxRightWidth: 0, cyTopHeight: 0, cyBottomHeight: 0 },
                1, // DWMSBT_NONE
            )
        } else {
            let v = match backdrop {
                "mica" => 2,
                "mica_alt" => 4,
                _ => 3, // acrylic
            };
            (
                MARGINS { cxLeftWidth: -1, cxRightWidth: -1, cyTopHeight: -1, cyBottomHeight: -1 },
                v,
            )
        };
        let _ = DwmExtendFrameIntoClientArea(h, &margins);
        let _ = DwmSetWindowAttribute(h, 38, &sb_val as *const _ as *const _, 4);

        // 整体窗口透明度（75~100%）
        let op = window_opacity.clamp(75, 100);
        let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
        if op < 100 {
            SetWindowLongPtrW(h, GWL_EXSTYLE, ex | (WS_EX_LAYERED as isize));
            let alpha = ((op as f32 / 100.0) * 255.0).round() as u8;
            SetLayeredWindowAttributes(h, 0, alpha, LWA_ALPHA);
        } else if (ex & (WS_EX_LAYERED as isize)) != 0 {
            SetLayeredWindowAttributes(h, 0, 255, LWA_ALPHA);
            SetWindowLongPtrW(h, GWL_EXSTYLE, ex & !(WS_EX_LAYERED as isize));
        }
    }
}

pub fn open_folder_in_explorer(path: &str) {
    let _ = std::process::Command::new("explorer.exe").arg(path).spawn();
}

pub fn open_url_in_system(url: &str) {
    let _ = std::process::Command::new("cmd")
        .args(["/C", "start", "", url])
        .spawn();
}

// ---------------- 多窗口探测与自动平铺 ----------------
fn collect_descendant_pids(root_pid: u32) -> HashSet<u32> {
    let mut pids = HashSet::new();
    pids.insert(root_pid);
    unsafe {
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snap.is_null() || snap as isize == -1 {
            return pids;
        }
        let mut pe: PROCESSENTRY32W = std::mem::zeroed();
        pe.dwSize = std::mem::size_of::<PROCESSENTRY32W>() as u32;
        let mut edges = Vec::new();
        if Process32FirstW(snap, &mut pe) != 0 {
            loop {
                edges.push((pe.th32ParentProcessID, pe.th32ProcessID));
                if Process32NextW(snap, &mut pe) == 0 {
                    break;
                }
            }
        }
        windows_sys::Win32::Foundation::CloseHandle(snap);
        let mut changed = true;
        while changed {
            changed = false;
            for &(parent, child) in &edges {
                if pids.contains(&parent) && pids.insert(child) {
                    changed = true;
                }
            }
        }
    }
    pids
}

pub fn find_hwnd_for_pid(pid: u32) -> Option<isize> {
    struct SearchCtx {
        pids: HashSet<u32>,
        found: Option<isize>,
    }
    unsafe extern "system" fn enum_cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
        let ctx = &mut *(lparam as *mut SearchCtx);
        if IsWindowVisible(hwnd) == 0 {
            return 1;
        }
        let mut wpid: u32 = 0;
        GetWindowThreadProcessId(hwnd, &mut wpid);
        if !ctx.pids.contains(&wpid) {
            return 1;
        }
        let mut cls = [0u16; 128];
        let n = GetClassNameW(hwnd, cls.as_mut_ptr(), 128) as usize;
        let cls_name = String::from_utf16_lossy(&cls[..n]);
        if cls_name.starts_with("Chrome_WidgetWin") && GetWindowTextLengthW(hwnd) > 0 {
            ctx.found = Some(hwnd as isize);
            return 0;
        }
        1
    }

    let mut ctx = SearchCtx {
        pids: collect_descendant_pids(pid),
        found: None,
    };
    unsafe {
        EnumWindows(Some(enum_cb), &mut ctx as *mut _ as LPARAM);
    }
    ctx.found
}

fn get_work_area() -> (i32, i32, i32, i32) {
    unsafe {
        let mut r: RECT = std::mem::zeroed();
        SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut r as *mut _ as *mut _, 0);
        (r.left, r.top, r.right, r.bottom)
    }
}

pub fn tile_windows_grid(pids: &[u32], cols: usize) -> usize {
    let hwnds: Vec<isize> = pids.iter().filter_map(|&p| find_hwnd_for_pid(p)).collect();
    let n = hwnds.len();
    if n == 0 {
        return 0;
    }
    let (left, top, right, bottom) = get_work_area();
    let aw = right - left;
    let ah = bottom - top;
    let c = if cols == 0 { (n as f64).sqrt().ceil() as usize } else { cols }.clamp(1, n);
    let rows = (n + c - 1) / c;
    let cw = aw / c as i32;
    let ch = ah / rows as i32;

    unsafe {
        for (i, &h) in hwnds.iter().enumerate() {
            let r = (i / c) as i32;
            let col = (i % c) as i32;
            ShowWindow(h as HWND, SW_RESTORE);
            MoveWindow(h as HWND, left + col * cw, top + r * ch, cw, ch, 1);
        }
    }
    n
}

pub fn tile_windows_cascade(pids: &[u32]) -> usize {
    let hwnds: Vec<isize> = pids.iter().filter_map(|&p| find_hwnd_for_pid(p)).collect();
    if hwnds.is_empty() {
        return 0;
    }
    let (left, top, right, bottom) = get_work_area();
    let w = (((right - left) as f64) * 0.72).min(1180.0) as i32;
    let h = (((bottom - top) as f64) * 0.78).min(780.0) as i32;
    unsafe {
        for (i, &hwnd) in hwnds.iter().enumerate() {
            let off = ((i % 10) as i32) * 36;
            ShowWindow(hwnd as HWND, SW_RESTORE);
            MoveWindow(hwnd as HWND, left + 20 + off, top + 20 + off, w, h, 1);
            SetForegroundWindow(hwnd as HWND);
        }
    }
    hwnds.len()
}

pub fn focus_window(pid: u32) -> bool {
    if let Some(h) = find_hwnd_for_pid(pid) {
        unsafe {
            ShowWindow(h as HWND, SW_RESTORE);
            SetForegroundWindow(h as HWND);
        }
        return true;
    }
    false
}

pub fn minimize_all(pids: &[u32]) -> usize {
    let mut n = 0;
    for &p in pids {
        if let Some(h) = find_hwnd_for_pid(p) {
            unsafe { ShowWindow(h as HWND, SW_MINIMIZE); }
            n += 1;
        }
    }
    n
}

pub fn restore_all(pids: &[u32]) -> usize {
    let mut n = 0;
    for &p in pids {
        if let Some(h) = find_hwnd_for_pid(p) {
            unsafe { ShowWindow(h as HWND, SW_RESTORE); }
            n += 1;
        }
    }
    n
}

// ---------------- 实时键鼠同步器 (Win32 LL Hook -> Tokio CDP 派发) ----------------
#[derive(Clone, Debug)]
enum SyncEvent {
    Mouse { ev_type: &'static str, rx: f64, ry: f64, btn: &'static str, clicks: i32, dy: f64 },
    Text(String),
    Key { vk: u32, key_name: &'static str, txt: &'static str },
}

static SYNC_ACTIVE: AtomicBool = AtomicBool::new(false);
static MASTER_HWND: AtomicIsize = AtomicIsize::new(0);
static HOOK_TID: AtomicU32 = AtomicU32::new(0);
static SYNC_TX: OnceLock<Mutex<Option<mpsc::Sender<SyncEvent>>>> = OnceLock::new();

fn sync_tx_cell() -> &'static Mutex<Option<mpsc::Sender<SyncEvent>>> {
    SYNC_TX.get_or_init(|| Mutex::new(None))
}

fn find_render_viewport_rect(hwnd: HWND) -> (i32, i32, i32, i32) {
    unsafe {
        let cls: Vec<u16> = "Chrome_RenderWidgetHostHWND\0".encode_utf16().collect();
        let child = FindWindowExW(hwnd, std::ptr::null_mut(), cls.as_ptr(), std::ptr::null());
        let mut r: RECT = std::mem::zeroed();
        if !child.is_null() && GetWindowRect(child, &mut r) != 0 && r.right > r.left && r.bottom > r.top {
            return (r.left, r.top, r.right, r.bottom);
        }
        GetWindowRect(hwnd, &mut r);
        (r.left + 8, r.top + 88, r.right - 8, r.bottom - 8)
    }
}

unsafe extern "system" fn mouse_hook_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 && SYNC_ACTIVE.load(Ordering::Relaxed) {
        let mh = MASTER_HWND.load(Ordering::Relaxed) as HWND;
        if GetForegroundWindow() == mh {
            let wp = wparam as u32;
            if matches!(wp, WM_LBUTTONDOWN | WM_LBUTTONUP | WM_RBUTTONDOWN | WM_RBUTTONUP | WM_MOUSEWHEEL) {
                let info = &*(lparam as *const MSLLHOOKSTRUCT);
                let (l, t, r, b) = find_render_viewport_rect(mh);
                if info.pt.x >= l && info.pt.x <= r && info.pt.y >= t && info.pt.y <= b {
                    let rx = (info.pt.x - l) as f64 / (r - l).max(1) as f64;
                    let ry = (info.pt.y - t) as f64 / (b - t).max(1) as f64;
                    let ev = match wp {
                        WM_LBUTTONDOWN => Some(SyncEvent::Mouse { ev_type: "mousePressed", rx, ry, btn: "left", clicks: 1, dy: 0.0 }),
                        WM_LBUTTONUP => Some(SyncEvent::Mouse { ev_type: "mouseReleased", rx, ry, btn: "left", clicks: 1, dy: 0.0 }),
                        WM_RBUTTONDOWN => Some(SyncEvent::Mouse { ev_type: "mousePressed", rx, ry, btn: "right", clicks: 1, dy: 0.0 }),
                        WM_RBUTTONUP => Some(SyncEvent::Mouse { ev_type: "mouseReleased", rx, ry, btn: "right", clicks: 1, dy: 0.0 }),
                        WM_MOUSEWHEEL => {
                            let delta = ((info.mouseData >> 16) as u16) as i16;
                            Some(SyncEvent::Mouse { ev_type: "mouseWheel", rx, ry, btn: "none", clicks: 0, dy: -(delta as f64) })
                        }
                        _ => None,
                    };
                    if let Some(e) = ev {
                        if let Some(tx) = sync_tx_cell().lock().as_ref() {
                            let _ = tx.try_send(e);
                        }
                    }
                }
            }
        }
    }
    CallNextHookEx(std::ptr::null_mut(), code, wparam, lparam)
}

fn special_vk_name(vk: u32) -> Option<(&'static str, &'static str)> {
    match vk {
        0x08 => Some(("Backspace", "")),
        0x09 => Some(("Tab", "")),
        0x0D => Some(("Enter", "\r")),
        0x1B => Some(("Escape", "")),
        0x20 => Some((" ", " ")),
        0x25 => Some(("ArrowLeft", "")),
        0x26 => Some(("ArrowUp", "")),
        0x27 => Some(("ArrowRight", "")),
        0x28 => Some(("ArrowDown", "")),
        0x2E => Some(("Delete", "")),
        _ => None,
    }
}

unsafe extern "system" fn kbd_hook_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 && SYNC_ACTIVE.load(Ordering::Relaxed) {
        let mh = MASTER_HWND.load(Ordering::Relaxed) as HWND;
        if GetForegroundWindow() == mh {
            let wp = wparam as u32;
            if wp == WM_KEYDOWN || wp == WM_SYSKEYDOWN {
                let info = &*(lparam as *const KBDLLHOOKSTRUCT);
                let vk = info.vkCode;
                if !matches!(vk, 0x10..=0x12 | 0xA0..=0xA5 | 0x5B | 0x5C) {
                    let ev = if let Some((kname, txt)) = special_vk_name(vk) {
                        Some(SyncEvent::Key { vk, key_name: kname, txt })
                    } else {
                        let mut kbd = [0u8; 256];
                        if (GetAsyncKeyState(0x10) as u16) & 0x8000 != 0 {
                            kbd[0x10] = 0x80;
                        }
                        if (GetKeyState(0x14) as u16) & 0x0001 != 0 {
                            kbd[0x14] = 0x01;
                        }
                        let mut buf = [0u16; 8];
                        let rc = ToUnicode(vk, info.scanCode, kbd.as_ptr(), buf.as_mut_ptr(), 8, 0);
                        if rc > 0 {
                            Some(SyncEvent::Text(String::from_utf16_lossy(&buf[..rc as usize])))
                        } else {
                            Some(SyncEvent::Key { vk, key_name: "", txt: "" })
                        }
                    };
                    if let Some(e) = ev {
                        if let Some(tx) = sync_tx_cell().lock().as_ref() {
                            let _ = tx.try_send(e);
                        }
                    }
                }
            }
        }
    }
    CallNextHookEx(std::ptr::null_mut(), code, wparam, lparam)
}

pub struct WindowSynchronizer {
    slaves: Arc<Mutex<Vec<u16>>>,
}

impl WindowSynchronizer {
    pub fn new() -> Self {
        Self {
            slaves: Arc::new(Mutex::new(Vec::new())),
        }
    }

    pub fn is_active(&self) -> bool {
        SYNC_ACTIVE.load(Ordering::Relaxed)
    }

    pub fn start(&self, master_pid: u32, slave_ports: Vec<u16>) -> Result<String, String> {
        self.stop();
        let Some(hwnd) = find_hwnd_for_pid(master_pid) else {
            return Err("未找到主控浏览器窗口，请先确保主控环境已启动。".into());
        };
        if slave_ports.is_empty() {
            return Err("请至少勾选 1 个已启动的受控窗口。".into());
        }
        let count = slave_ports.len();
        *self.slaves.lock() = slave_ports;
        MASTER_HWND.store(hwnd, Ordering::Relaxed);
        SYNC_ACTIVE.store(true, Ordering::Relaxed);
        focus_window(master_pid);

        let (tx, mut rx) = mpsc::channel::<SyncEvent>(256);
        *sync_tx_cell().lock() = Some(tx);

        // Tokio 异步派发器
        let slaves_arc = self.slaves.clone();
        tokio::spawn(async move {
            while let Some(ev) = rx.recv().await {
                if !SYNC_ACTIVE.load(Ordering::Relaxed) {
                    break;
                }
                let ports = slaves_arc.lock().clone();
                for p in ports {
                    let e = ev.clone();
                    tokio::spawn(async move {
                        match e {
                            SyncEvent::Mouse { ev_type, rx, ry, btn, clicks, dy } => {
                                cdp_dispatch_mouse_ratio(p, ev_type, rx, ry, btn, clicks, dy).await;
                            }
                            SyncEvent::Text(t) => cdp_insert_text(p, &t).await,
                            SyncEvent::Key { vk, key_name, txt } => {
                                cdp_dispatch_key_press(p, vk, key_name, txt).await;
                            }
                        }
                    });
                }
            }
        });

        // Win32 低开销 Hook 线程
        std::thread::Builder::new()
            .name("LYSyncHook".into())
            .spawn(|| unsafe {
                HOOK_TID.store(GetCurrentThreadId(), Ordering::Relaxed);
                let hm = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_hook_proc), std::ptr::null_mut(), 0);
                let hk = SetWindowsHookExW(WH_KEYBOARD_LL, Some(kbd_hook_proc), std::ptr::null_mut(), 0);
                let mut msg: MSG = std::mem::zeroed();
                while SYNC_ACTIVE.load(Ordering::Relaxed) && GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                if !hm.is_null() {
                    UnhookWindowsHookEx(hm);
                }
                if !hk.is_null() {
                    UnhookWindowsHookEx(hk);
                }
                HOOK_TID.store(0, Ordering::Relaxed);
            })
            .map_err(|e| format!("启动同步钩子失败: {e}"))?;

        Ok(format!("实时同步已开启：1 主控 -> {count} 受控窗口"))
    }

    pub fn stop(&self) {
        if !SYNC_ACTIVE.swap(false, Ordering::Relaxed) {
            return;
        }
        *sync_tx_cell().lock() = None;
        let tid = HOOK_TID.load(Ordering::Relaxed);
        if tid != 0 {
            unsafe {
                PostThreadMessageW(tid, WM_QUIT, 0, 0);
            }
        }
    }
}
