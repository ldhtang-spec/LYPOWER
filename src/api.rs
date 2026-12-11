//! Axum Local API 服务 + 内嵌磨砂玻璃 UI 托管（纯本地 127.0.0.1，零外部 Web 框架依赖）

use crate::cdp::{
    cdp_history_step, cdp_insert_text, cdp_navigate, cdp_new_tab, cdp_reload,
    export_cookies_via_cdp, format_cookies_netscape, import_cookies_via_cdp, parse_cookies_text,
};
use crate::config::{detect_kernels, AppPaths, APP_NAME_CN, APP_NAME_EN, APP_VERSION};
use crate::db::{Database, EffectiveProxy};
use crate::fingerprint::{build_languages, country_to_lang, generate_fingerprint};
use crate::launcher::BrowserLauncher;
use crate::proxy::{check_proxy, parse_proxy_line};
use crate::win32::{
    apply_win11_glass, focus_window, minimize_all, open_folder_in_explorer, open_url_in_system,
    restore_all, tile_windows_cascade, tile_windows_grid, WindowSynchronizer,
};
use axum::extract::{Path as AxPath, Query, State};
use axum::response::Html;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::Arc;

const INDEX_HTML: &str = include_str!("../ui/index.html");

pub struct AppState {
    pub paths: AppPaths,
    pub db: Arc<Database>,
    pub launcher: Arc<BrowserLauncher>,
    pub syncer: Arc<WindowSynchronizer>,
    pub main_hwnd: Arc<AtomicIsize>,
    pub api_port: u16,
}

pub fn build_router(state: Arc<AppState>) -> Router {
    Router::new()
        .route("/", get(serve_index))
        .route("/api/v1/health", get(health))
        // Groups
        .route("/api/v1/groups", get(list_groups).post(create_group))
        .route("/api/v1/groups/:id", delete(delete_group))
        // Profiles
        .route("/api/v1/profiles", get(list_profiles).post(create_profile))
        .route("/api/v1/profiles/restore", post(restore_profile_backup))
        .route("/api/v1/profiles/:id", get(get_profile).put(update_profile).delete(delete_profile))
        .route("/api/v1/profiles/:id/start", post(start_profile))
        .route("/api/v1/profiles/:id/stop", post(stop_profile))
        .route("/api/v1/profiles/:id/clone", post(clone_profile))
        .route("/api/v1/profiles/:id/focus", post(focus_profile))
        .route("/api/v1/profiles/:id/check-fp", post(open_fp_check))
        .route("/api/v1/profiles/:id/backup", post(backup_profile))
        .route("/api/v1/profiles/:id/cookies", get(get_cookies).post(set_cookies))
        .route("/api/v1/profiles/stop-all", post(stop_all_profiles))
        // Fingerprint helper
        .route("/api/v1/fingerprint/random", post(random_fingerprint))
        // Proxies
        .route("/api/v1/proxies", get(list_proxies).post(add_proxies_batch))
        .route("/api/v1/proxies/check", post(check_custom_proxy))
        .route("/api/v1/proxies/parse", post(parse_proxy_api))
        .route("/api/v1/proxies/:id", delete(delete_proxy))
        .route("/api/v1/proxies/:id/check", post(check_pool_proxy))
        // Extensions
        .route("/api/v1/extensions", get(list_extensions))
        .route("/api/v1/extensions/pick", post(pick_extension_folder))
        .route("/api/v1/extensions/:id", delete(delete_extension))
        .route("/api/v1/extensions/:id/toggle", post(toggle_extension))
        // Windows & Sync
        .route("/api/v1/windows/tile", post(tile_windows))
        .route("/api/v1/windows/cascade", post(cascade_windows))
        .route("/api/v1/windows/minimize", post(minimize_windows))
        .route("/api/v1/windows/restore", post(restore_windows))
        .route("/api/v1/windows/sync/status", get(sync_status))
        .route("/api/v1/windows/sync/start", post(sync_start))
        .route("/api/v1/windows/sync/stop", post(sync_stop))
        .route("/api/v1/windows/broadcast", post(broadcast_action))
        // Kernels, Settings, Theme, Shell helpers
        .route("/api/v1/kernels", get(get_kernels))
        .route("/api/v1/kernels/pick", post(pick_kernel_exe))
        .route("/api/v1/settings", get(get_settings).post(save_settings))
        .route("/api/v1/theme", get(get_theme).post(apply_theme))
        .route("/api/v1/open-folder", post(open_folder_api))
        .route("/api/v1/open-url", post(open_url_api))
        .with_state(state)
}

async fn serve_index() -> Html<&'static str> {
    Html(INDEX_HTML)
}

async fn health(State(st): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({
        "ok": true,
        "app": APP_NAME_EN,
        "name": APP_NAME_CN,
        "version": APP_VERSION,
        "engine": "rust-tokio-webview2",
        "api_port": st.api_port,
        "running_count": st.launcher.list_sessions().len(),
    }))
}

// ---------------- Groups ----------------
async fn list_groups(State(st): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({ "ok": true, "data": st.db.list_groups() }))
}

async fn create_group(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let name = body.get("name").and_then(|v| v.as_str()).unwrap_or("");
    let color = body.get("color").and_then(|v| v.as_str()).unwrap_or("#3b82f6");
    match st.db.create_group(name, color) {
        Ok(g) => Json(json!({ "ok": true, "data": g })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn delete_group(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    match st.db.delete_group(&id) {
        Ok(_) => Json(json!({ "ok": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

// ---------------- Profiles ----------------
async fn list_profiles(
    State(st): State<Arc<AppState>>,
    Query(q): Query<HashMap<String, String>>,
) -> Json<Value> {
    let gid = q.get("group_id").map(|s| s.as_str()).unwrap_or("all");
    let kw = q.get("keyword").map(|s| s.as_str()).unwrap_or("");
    let profiles = st.db.list_profiles(gid, kw);
    let mut items = Vec::with_capacity(profiles.len());
    for p in profiles {
        let sess = st.launcher.get_session(&p.id);
        let eff_px = st.db.resolve_effective_proxy(&p);
        let mut val = serde_json::to_value(&p).unwrap_or_else(|_| json!({}));
        if let Some(obj) = val.as_object_mut() {
            obj.insert("running".into(), json!(sess.is_some()));
            obj.insert("session".into(), serde_json::to_value(&sess).unwrap_or(Value::Null));
            obj.insert("effective_proxy".into(), serde_json::to_value(&eff_px).unwrap_or(Value::Null));
        }
        items.push(val);
    }
    Json(json!({ "ok": true, "data": items }))
}

async fn get_profile(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    match st.db.get_profile(&id) {
        Some(p) => {
            let sess = st.launcher.get_session(&id);
            Json(json!({ "ok": true, "data": p, "session": sess }))
        }
        None => Json(json!({ "ok": false, "error": "环境不存在" })),
    }
}

async fn create_profile(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    match st.db.create_profile(&body) {
        Ok(p) => Json(json!({ "ok": true, "data": p })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn update_profile(
    State(st): State<Arc<AppState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<Value> {
    match st.db.update_profile(&id, &body) {
        Ok(p) => Json(json!({ "ok": true, "data": p })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn delete_profile(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    st.launcher.stop_profile(&id);
    match st.db.delete_profile(&id, true) {
        Ok(_) => Json(json!({ "ok": true, "deleted": id })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn start_profile(
    State(st): State<Arc<AppState>>,
    AxPath(id): AxPath<String>,
    body: Option<Json<Value>>,
) -> Json<Value> {
    let extra: Vec<String> = body
        .and_then(|Json(v)| v.get("extra_args").and_then(|a| serde_json::from_value(a.clone()).ok()))
        .unwrap_or_default();
    match st.launcher.start_profile(&id, &extra).await {
        Ok(sess) => Json(json!({ "ok": true, "data": sess })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn stop_profile(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    let stopped = st.launcher.stop_profile(&id);
    Json(json!({ "ok": true, "stopped": stopped }))
}

async fn stop_all_profiles(State(st): State<Arc<AppState>>) -> Json<Value> {
    st.launcher.stop_all();
    Json(json!({ "ok": true }))
}

async fn clone_profile(
    State(st): State<Arc<AppState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<Value> {
    let copy_data = body.get("copy_data").and_then(|v| v.as_bool()).unwrap_or(false);
    match st.db.clone_profile(&id, copy_data) {
        Ok(p) => Json(json!({ "ok": true, "data": p })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn focus_profile(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    if let Some(sess) = st.launcher.get_session(&id) {
        return Json(json!({ "ok": focus_window(sess.pid) }));
    }
    Json(json!({ "ok": false, "error": "环境未运行" }))
}

async fn open_fp_check(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    if let Some(sess) = st.launcher.get_session(&id) {
        cdp_new_tab(sess.cdp_port, "https://browserleaks.com/javascript").await;
        focus_window(sess.pid);
        return Json(json!({ "ok": true }));
    }
    Json(json!({ "ok": false, "error": "环境未运行" }))
}

async fn backup_profile(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    if st.launcher.get_session(&id).is_some() {
        return Json(json!({ "ok": false, "error": "请先关闭运行中的环境再导出完整备份" }));
    }
    let Some(prof) = st.db.get_profile(&id) else {
        return Json(json!({ "ok": false, "error": "环境不存在" }));
    };
    let default_name = format!("lypower_{}.zip", prof.name.replace(['\\', '/', ':', '*', '?', '"', '<', '>', '|'], "_"));
    let db = st.db.clone();
    let res = tokio::task::spawn_blocking(move || {
        let Some(dest) = rfd::FileDialog::new()
            .set_file_name(&default_name)
            .add_filter("ZIP 备份文件", &["zip"])
            .save_file()
        else {
            return Err("cancelled".to_string());
        };
        db.export_backup_zip(&id, &dest)
            .map(|p| p.to_string_lossy().to_string())
    })
    .await
    .unwrap_or_else(|e| Err(e.to_string()));

    match res {
        Ok(path) => Json(json!({ "ok": true, "path": path })),
        Err(e) if e == "cancelled" => Json(json!({ "ok": false, "cancelled": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn restore_profile_backup(State(st): State<Arc<AppState>>) -> Json<Value> {
    let db = st.db.clone();
    let res = tokio::task::spawn_blocking(move || {
        let Some(src) = rfd::FileDialog::new()
            .add_filter("ZIP 备份文件", &["zip"])
            .pick_file()
        else {
            return Err("cancelled".to_string());
        };
        db.import_backup_zip(&src)
    })
    .await
    .unwrap_or_else(|e| Err(e.to_string()));

    match res {
        Ok(prof) => Json(json!({ "ok": true, "data": prof })),
        Err(e) if e == "cancelled" => Json(json!({ "ok": false, "cancelled": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn get_cookies(
    State(st): State<Arc<AppState>>,
    AxPath(id): AxPath<String>,
    Query(q): Query<HashMap<String, String>>,
) -> Json<Value> {
    let fmt = q.get("format").map(|s| s.as_str()).unwrap_or("json");
    let Some(sess) = st.launcher.get_session(&id) else {
        return Json(json!({ "ok": false, "error": "环境未启动，请先启动后再实时导出 Cookie" }));
    };
    match export_cookies_via_cdp(sess.cdp_port).await {
        Ok(cks) => {
            if fmt == "netscape" {
                Json(json!({ "ok": true, "count": cks.len(), "text": format_cookies_netscape(&cks) }))
            } else {
                Json(json!({ "ok": true, "count": cks.len(), "cookies": cks }))
            }
        }
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn set_cookies(
    State(st): State<Arc<AppState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<Value> {
    let cookies: Vec<Value> = if let Some(arr) = body.get("cookies").and_then(|v| v.as_array()) {
        arr.clone()
    } else if let Some(txt) = body.get("text").and_then(|v| v.as_str()) {
        match parse_cookies_text(txt) {
            Ok(v) => v,
            Err(e) => return Json(json!({ "ok": false, "error": e })),
        }
    } else {
        return Json(json!({ "ok": false, "error": "请提供 cookies 数组或 text 字符串" }));
    };

    if let Some(sess) = st.launcher.get_session(&id) {
        match import_cookies_via_cdp(sess.cdp_port, &cookies).await {
            Ok(n) => Json(json!({ "ok": true, "imported": n, "mode": "live_cdp" })),
            Err(e) => Json(json!({ "ok": false, "error": e })),
        }
    } else {
        let s = serde_json::to_string(&cookies).unwrap_or_else(|_| "[]".into());
        st.db.set_pending_cookies(&id, &s);
        Json(json!({ "ok": true, "imported": cookies.len(), "mode": "queued_for_next_launch" }))
    }
}

async fn random_fingerprint(Json(body): Json<Value>) -> Json<Value> {
    let os = body.get("os").and_then(|v| v.as_str()).unwrap_or("Windows");
    let tz = body.get("timezone").and_then(|v| v.as_str()).unwrap_or("America/New_York");
    let lang = body.get("language").and_then(|v| v.as_str()).unwrap_or("en-US");
    let fp = generate_fingerprint(os, None, tz, lang);
    Json(json!({ "ok": true, "data": fp }))
}

// ---------------- Proxies ----------------
async fn list_proxies(State(st): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({ "ok": true, "data": st.db.list_proxies() }))
}

async fn add_proxies_batch(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let default_proto = body.get("default_protocol").and_then(|v| v.as_str()).unwrap_or("socks5");
    let text = body.get("text").and_then(|v| v.as_str()).unwrap_or("");
    let mut added = 0;
    for line in text.lines() {
        if let Some(px) = parse_proxy_line(line, default_proto) {
            if st.db.upsert_proxy(&px, None, None).is_ok() {
                added += 1;
            }
        }
    }
    Json(json!({ "ok": added > 0, "added": added }))
}

async fn parse_proxy_api(Json(body): Json<Value>) -> Json<Value> {
    let raw = body.get("raw").and_then(|v| v.as_str()).unwrap_or("");
    let def = body.get("default_protocol").and_then(|v| v.as_str()).unwrap_or("http");
    match parse_proxy_line(raw, def) {
        Some(p) => Json(json!({ "ok": true, "data": p })),
        None => Json(json!({ "ok": false, "error": "无法解析代理格式" })),
    }
}

async fn check_custom_proxy(Json(body): Json<Value>) -> Json<Value> {
    let mode = body.get("mode").and_then(|v| v.as_str()).unwrap_or("custom");
    let res = if mode == "direct" {
        check_proxy(None).await
    } else {
        let px = EffectiveProxy {
            protocol: body.get("protocol").and_then(|v| v.as_str()).unwrap_or("http").into(),
            host: body.get("host").and_then(|v| v.as_str()).unwrap_or("").into(),
            port: body.get("port").and_then(|v| v.as_u64()).unwrap_or(0) as u16,
            username: body.get("username").and_then(|v| v.as_str()).unwrap_or("").into(),
            password: body.get("password").and_then(|v| v.as_str()).unwrap_or("").into(),
        };
        check_proxy(Some(&px)).await
    };
    let suggested_lang = if !res.country_code.is_empty() {
        country_to_lang(&res.country_code)
    } else {
        "en-US"
    };
    Json(json!({
        "ok": res.ok,
        "data": res,
        "suggested_lang": suggested_lang,
        "suggested_languages": build_languages(suggested_lang),
    }))
}

async fn check_pool_proxy(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    let Some(p) = st.db.get_proxy(&id) else {
        return Json(json!({ "ok": false, "error": "代理不存在" }));
    };
    let eff = EffectiveProxy {
        protocol: p.protocol,
        host: p.host,
        port: p.port,
        username: p.username,
        password: p.password,
    };
    let res = check_proxy(Some(&eff)).await;
    if res.ok {
        let _ = st.db.update_proxy_check(
            &id,
            &res.ip,
            &res.country,
            &res.country_code,
            &res.city,
            &res.timezone,
            res.lat,
            res.lon,
            res.latency_ms,
        );
    }
    Json(json!({ "ok": res.ok, "data": res }))
}

async fn delete_proxy(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    match st.db.delete_proxy(&id) {
        Ok(_) => Json(json!({ "ok": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

// ---------------- Extensions ----------------
async fn list_extensions(State(st): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({ "ok": true, "data": st.db.list_extensions() }))
}

async fn pick_extension_folder(State(st): State<Arc<AppState>>) -> Json<Value> {
    let db = st.db.clone();
    let res = tokio::task::spawn_blocking(move || {
        let Some(folder) = rfd::FileDialog::new()
            .set_title("选择包含 manifest.json 的扩展目录")
            .pick_folder()
        else {
            return Err("cancelled".to_string());
        };
        let manifest = folder.join("manifest.json");
        if !manifest.is_file() {
            return Err("所选目录中未找到 manifest.json，请先将 CRX/ZIP 解压。".into());
        }
        let mut name = folder
            .file_name()
            .map(|s| s.to_string_lossy().to_string())
            .unwrap_or_else(|| "Chrome Extension".into());
        if let Ok(txt) = std::fs::read_to_string(&manifest) {
            if let Ok(v) = serde_json::from_str::<Value>(&txt) {
                if let Some(rn) = v.get("name").and_then(|x| x.as_str()) {
                    if !rn.is_empty() && !rn.starts_with("__MSG_") {
                        name = rn.to_string();
                    }
                }
            }
        }
        db.add_extension(&name, &folder.to_string_lossy(), true)
    })
    .await
    .unwrap_or_else(|e| Err(e.to_string()));

    match res {
        Ok(id) => Json(json!({ "ok": true, "id": id })),
        Err(e) if e == "cancelled" => Json(json!({ "ok": false, "cancelled": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn toggle_extension(
    State(st): State<Arc<AppState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<Value> {
    let en = body.get("enabled").and_then(|v| v.as_bool()).unwrap_or(false);
    match st.db.toggle_extension(&id, en) {
        Ok(_) => Json(json!({ "ok": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn delete_extension(State(st): State<Arc<AppState>>, AxPath(id): AxPath<String>) -> Json<Value> {
    match st.db.delete_extension(&id) {
        Ok(_) => Json(json!({ "ok": true })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

// ---------------- Windows & Sync ----------------
async fn tile_windows(State(st): State<Arc<AppState>>, body: Option<Json<Value>>) -> Json<Value> {
    let cols = body
        .and_then(|Json(v)| v.get("cols").and_then(|c| c.as_u64()))
        .unwrap_or(0) as usize;
    let pids: Vec<u32> = st.launcher.list_sessions().into_iter().map(|s| s.pid).collect();
    let n = tile_windows_grid(&pids, cols);
    Json(json!({ "ok": true, "tiled": n }))
}

async fn cascade_windows(State(st): State<Arc<AppState>>) -> Json<Value> {
    let pids: Vec<u32> = st.launcher.list_sessions().into_iter().map(|s| s.pid).collect();
    Json(json!({ "ok": true, "count": tile_windows_cascade(&pids) }))
}

async fn minimize_windows(State(st): State<Arc<AppState>>) -> Json<Value> {
    let pids: Vec<u32> = st.launcher.list_sessions().into_iter().map(|s| s.pid).collect();
    Json(json!({ "ok": true, "count": minimize_all(&pids) }))
}

async fn restore_windows(State(st): State<Arc<AppState>>) -> Json<Value> {
    let pids: Vec<u32> = st.launcher.list_sessions().into_iter().map(|s| s.pid).collect();
    Json(json!({ "ok": true, "count": restore_all(&pids) }))
}

async fn sync_status(State(st): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({
        "ok": true,
        "active": st.syncer.is_active(),
        "sessions": st.launcher.list_sessions(),
    }))
}

async fn sync_start(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let master_id = body.get("master_id").and_then(|v| v.as_str()).unwrap_or("");
    let slave_ids: Vec<String> = body
        .get("slave_ids")
        .and_then(|v| serde_json::from_value(v.clone()).ok())
        .unwrap_or_default();
    let Some(ms) = st.launcher.get_session(master_id) else {
        return Json(json!({ "ok": false, "error": "主控环境未运行" }));
    };
    let mut ports = Vec::new();
    for sid in slave_ids {
        if sid != master_id {
            if let Some(ss) = st.launcher.get_session(&sid) {
                ports.push(ss.cdp_port);
            }
        }
    }
    match st.syncer.start(ms.pid, ports) {
        Ok(msg) => Json(json!({ "ok": true, "message": msg })),
        Err(e) => Json(json!({ "ok": false, "error": e })),
    }
}

async fn sync_stop(State(st): State<Arc<AppState>>) -> Json<Value> {
    st.syncer.stop();
    Json(json!({ "ok": true }))
}

async fn broadcast_action(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let ids: Vec<String> = body
        .get("profile_ids")
        .and_then(|v| serde_json::from_value(v.clone()).ok())
        .unwrap_or_default();
    let action = body.get("action").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let arg = body.get("arg").and_then(|v| v.as_str()).unwrap_or("").to_string();

    let mut ports = Vec::new();
    for id in ids {
        if let Some(s) = st.launcher.get_session(&id) {
            ports.push(s.cdp_port);
        }
    }
    let count = ports.len();
    for p in ports {
        let act = action.clone();
        let a = arg.clone();
        tokio::spawn(async move {
            match act.as_str() {
                "navigate" => cdp_navigate(p, &a).await,
                "new_tab" => cdp_new_tab(p, &a).await,
                "reload" => cdp_reload(p).await,
                "back" => cdp_history_step(p, -1).await,
                "forward" => cdp_history_step(p, 1).await,
                "text" => cdp_insert_text(p, &a).await,
                _ => {}
            }
        });
    }
    Json(json!({ "ok": true, "count": count }))
}

// ---------------- Kernels, Settings, Theme ----------------
async fn get_kernels(State(st): State<Arc<AppState>>) -> Json<Value> {
    let fp_path = st.db.get_setting("fp_chromium_path", "");
    let kernels = detect_kernels(&st.paths.kernels_dir, &fp_path);
    Json(json!({
        "ok": true,
        "data": kernels,
        "fp_chromium_path": fp_path,
        "kernels_dir": st.paths.kernels_dir.to_string_lossy(),
        "data_dir": st.paths.data_dir.to_string_lossy(),
    }))
}

async fn pick_kernel_exe() -> Json<Value> {
    let res = tokio::task::spawn_blocking(|| {
        rfd::FileDialog::new()
            .set_title("选择浏览器内核可执行文件 (chrome.exe)")
            .add_filter("Executable", &["exe"])
            .pick_file()
            .map(|p| p.to_string_lossy().to_string())
    })
    .await
    .ok()
    .flatten();
    match res {
        Some(p) => Json(json!({ "ok": true, "path": p })),
        None => Json(json!({ "ok": false, "cancelled": true })),
    }
}

async fn get_settings(State(st): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({ "ok": true, "data": st.db.get_all_settings() }))
}

async fn save_settings(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    if let Some(obj) = body.as_object() {
        for (k, v) in obj {
            let val = match v {
                Value::String(s) => s.clone(),
                Value::Bool(b) => if *b { "1".into() } else { "0".into() },
                other => other.to_string(),
            };
            let _ = st.db.set_setting(k, &val);
        }
    }
    Json(json!({ "ok": true }))
}

async fn get_theme(State(st): State<Arc<AppState>>) -> Json<Value> {
    let raw = st.db.get_setting("theme_config_json", "");
    let val: Value = serde_json::from_str(&raw).unwrap_or_else(|_| {
        json!({
            "preset": "aurora_blue",
            "custom_accent": "",
            "backdrop": "acrylic",
            "bg_opacity": 68,
            "card_opacity": 54,
            "window_opacity": 100,
            "aurora_glow": true,
            "compact_mode": false,
        })
    });
    Json(json!({ "ok": true, "data": val }))
}

async fn apply_theme(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let backdrop = body.get("backdrop").and_then(|v| v.as_str()).unwrap_or("acrylic");
    let is_dark = body.get("is_dark").and_then(|v| v.as_bool()).unwrap_or(true);
    let border_hex = body.get("border_hex").and_then(|v| v.as_str()).unwrap_or("#2d4a6e");
    let win_op = body.get("window_opacity").and_then(|v| v.as_u64()).unwrap_or(100) as u8;
    let save = body.get("save").and_then(|v| v.as_bool()).unwrap_or(true);

    let hwnd = st.main_hwnd.load(Ordering::Relaxed);
    if hwnd != 0 {
        apply_win11_glass(hwnd, backdrop, is_dark, border_hex, win_op);
    }
    if save {
        if let Some(cfg) = body.get("config") {
            let _ = st.db.set_setting("theme_config_json", &cfg.to_string());
        }
    }
    Json(json!({ "ok": true }))
}

async fn open_folder_api(State(st): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let target = body.get("target").and_then(|v| v.as_str()).unwrap_or("data");
    let path: PathBuf = match target {
        "kernels" => st.paths.kernels_dir.clone(),
        "profiles" => st.paths.profiles_dir.clone(),
        "backups" => st.paths.backups_dir.clone(),
        _ => st.paths.data_dir.clone(),
    };
    open_folder_in_explorer(&path.to_string_lossy());
    Json(json!({ "ok": true }))
}

async fn open_url_api(Json(body): Json<Value>) -> Json<Value> {
    if let Some(u) = body.get("url").and_then(|v| v.as_str()) {
        if u.starts_with("http://") || u.starts_with("https://") {
            open_url_in_system(u);
        }
    }
    Json(json!({ "ok": true }))
}
