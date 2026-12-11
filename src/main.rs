//! 乐游指纹浏览器 (LYPOWER) Rust 极速轻量版入口
//! - 纯 Rust Tokio 异步引擎 + Windows 原生 WebView2 + Win11 原生 DWM 亚克力/云母毛玻璃
//! - 无命令行黑框、绿色便携、极低内存与磁盘占用

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod api;
mod cdp;
mod config;
mod db;
mod fingerprint;
mod launcher;
mod proxy;
mod stealth;
mod win32;

use crate::api::{build_router, AppState};
use crate::config::{AppPaths, APP_NAME_CN, APP_NAME_EN, APP_VERSION, DEFAULT_API_PORT};
use crate::db::Database;
use crate::launcher::BrowserLauncher;
use crate::win32::{apply_win11_glass, WindowSynchronizer};
use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::Arc;
use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoop};
use tao::platform::windows::WindowExtWindows;
use tao::window::{Icon, WindowBuilder};
use wry::{WebContext, WebViewBuilder};

const WINDOW_ICON_RGBA: &[u8] = include_bytes!("../assets/lypower_64.rgba");

fn main() {
    let paths = AppPaths::resolve();
    let db = Arc::new(Database::open(paths.clone()).expect("初始化本地 SQLite 数据库失败"));

    let desired_port: u16 = db
        .get_setting("api_port", &DEFAULT_API_PORT.to_string())
        .parse()
        .unwrap_or(DEFAULT_API_PORT);

    // 启动多线程 Tokio 运行时（代理中转、CDP 守护、Local API 全部运行于此）
    let rt = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .thread_name("lypower-rt")
        .build()
        .expect("启动 Tokio 异步引擎失败");

    let launcher = {
        let _guard = rt.enter();
        BrowserLauncher::new(paths.clone(), db.clone())
    };
    let syncer = Arc::new(WindowSynchronizer::new());
    let main_hwnd = Arc::new(AtomicIsize::new(0));

    // 绑定本地 HTTP 服务（首选配置的 50325，若被占用则自动回退随机空闲端口）
    let (listener, actual_port) = rt.block_on(async {
        match tokio::net::TcpListener::bind(("127.0.0.1", desired_port)).await {
            Ok(l) => (l, desired_port),
            Err(_) => {
                let l = tokio::net::TcpListener::bind(("127.0.0.1", 0))
                    .await
                    .expect("无法绑定本地服务端口");
                let p = l.local_addr().unwrap().port();
                (l, p)
            }
        }
    });

    let state = Arc::new(AppState {
        paths: paths.clone(),
        db: db.clone(),
        launcher: launcher.clone(),
        syncer: syncer.clone(),
        main_hwnd: main_hwnd.clone(),
        api_port: actual_port,
    });

    let router = build_router(state.clone());
    rt.spawn(async move {
        let _ = axum::serve(listener, router).await;
    });

    // 构建原生桌面窗口 + 透明 WebView2（透出 Win11 原生 DWM Acrylic/Mica 毛玻璃）
    let event_loop = EventLoop::new();
    let win_icon = Icon::from_rgba(WINDOW_ICON_RGBA.to_vec(), 64, 64).ok();
    let window = WindowBuilder::new()
        .with_title(format!("{APP_NAME_CN} · {APP_NAME_EN} v{APP_VERSION}"))
        .with_window_icon(win_icon)
        .with_inner_size(LogicalSize::new(1260.0, 790.0))
        .with_min_inner_size(LogicalSize::new(980.0, 640.0))
        .with_transparent(false)
        .build(&event_loop)
        .expect("创建桌面窗口失败");

    let hwnd = window.hwnd();
    main_hwnd.store(hwnd, Ordering::Relaxed);

    // 按保存的主题配置应用 Win11 原生毛玻璃效果
    let raw_theme = db.get_setting("theme_config_json", "");
    let tval: serde_json::Value = serde_json::from_str(&raw_theme).unwrap_or_default();
    let backdrop = tval.get("backdrop").and_then(|v| v.as_str()).unwrap_or("acrylic");
    let preset = tval.get("preset").and_then(|v| v.as_str()).unwrap_or("aurora_blue");
    let is_dark = preset != "frosted_light";
    let win_op = tval.get("window_opacity").and_then(|v| v.as_u64()).unwrap_or(100) as u8;
    apply_win11_glass(hwnd, backdrop, is_dark, "#2d4a6e", win_op);

    // 独立 WebView2 数据目录放在 data/_webview2 下（绿色便携，不污染系统 AppData）
    let wv_dir = paths.data_dir.join("_webview2");
    let _ = std::fs::create_dir_all(&wv_dir);
    let mut web_ctx = WebContext::new(Some(wv_dir));

    let ui_url = format!("http://127.0.0.1:{actual_port}/");
    let _webview = WebViewBuilder::with_web_context(&mut web_ctx)
        .with_transparent(true)
        .with_url(&ui_url)
        .with_devtools(cfg!(debug_assertions))
        .build(&window)
        .expect("初始化 Windows WebView2 失败，请确保系统已安装 Edge WebView2 Runtime");

    let launcher_exit = launcher.clone();
    let syncer_exit = syncer.clone();
    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        if let Event::WindowEvent { event: WindowEvent::CloseRequested, .. } = event {
            syncer_exit.stop();
            launcher_exit.stop_all();
            *control_flow = ControlFlow::Exit;
        }
    });
}
