//! 异步 CDP 客户端：持久 Browser 级覆写（零首屏/新标签页/WebWorker 竞态）、Cookie 读写、窗口动作广播

use crate::fingerprint::{build_cdp_ua_metadata, Fingerprint};
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio_tungstenite::tungstenite::Message;

fn local_client() -> reqwest::Client {
    reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(3))
        .build()
        .unwrap()
}

pub async fn wait_for_cdp_ready(cdp_port: u16, timeout_secs: u64) -> Option<Value> {
    let client = local_client();
    let url = format!("http://127.0.0.1:{cdp_port}/json/version");
    let deadline = Instant::now() + Duration::from_secs(timeout_secs);
    while Instant::now() < deadline {
        if let Ok(r) = client.get(&url).send().await {
            if r.status().is_success() {
                if let Ok(v) = r.json::<Value>().await {
                    return Some(v);
                }
            }
        }
        tokio::time::sleep(Duration::from_millis(220)).await;
    }
    None
}

pub async fn list_cdp_pages(cdp_port: u16) -> Vec<Value> {
    let client = local_client();
    let url = format!("http://127.0.0.1:{cdp_port}/json/list");
    if let Ok(r) = client.get(&url).send().await {
        if let Ok(Value::Array(arr)) = r.json::<Value>().await {
            return arr
                .into_iter()
                .filter(|v| {
                    v.get("type").and_then(|x| x.as_str()) == Some("page")
                        && v.get("webSocketDebuggerUrl").and_then(|x| x.as_str()).is_some()
                })
                .collect();
        }
    }
    Vec::new()
}

pub async fn cdp_call(ws_url: &str, method: &str, params: Value) -> Result<Value, String> {
    let (mut ws, _) = tokio::time::timeout(
        Duration::from_secs(5),
        tokio_tungstenite::connect_async(ws_url),
    )
    .await
    .map_err(|_| "CDP 连接超时".to_string())?
    .map_err(|e| format!("CDP 连接失败: {e}"))?;

    let req = json!({ "id": 1, "method": method, "params": params });
    ws.send(Message::Text(req.to_string()))
        .await
        .map_err(|e| e.to_string())?;

    let deadline = Instant::now() + Duration::from_secs(6);
    while Instant::now() < deadline {
        match tokio::time::timeout(Duration::from_secs(3), ws.next()).await {
            Ok(Some(Ok(Message::Text(txt)))) => {
                if let Ok(v) = serde_json::from_str::<Value>(&txt) {
                    if v.get("id").and_then(|x| x.as_i64()) == Some(1) {
                        let _ = ws.close(None).await;
                        return Ok(v.get("result").cloned().unwrap_or_else(|| json!({})));
                    }
                }
            }
            Ok(Some(Ok(_))) => continue,
            _ => break,
        }
    }
    Err("CDP 响应超时".into())
}

pub async fn get_active_page_ws(cdp_port: u16) -> Option<String> {
    list_cdp_pages(cdp_port)
        .await
        .first()
        .and_then(|p| p.get("webSocketDebuggerUrl"))
        .and_then(|u| u.as_str())
        .map(|s| s.to_string())
}

fn normalize_url(u: &str) -> String {
    let trimmed = u.trim();
    if trimmed.starts_with("http://")
        || trimmed.starts_with("https://")
        || trimmed.starts_with("about:")
        || trimmed.starts_with("chrome://")
        || trimmed.starts_with("data:")
    {
        trimmed.to_string()
    } else {
        format!("https://{trimmed}")
    }
}

/// 维持单个极轻量 Browser 级持久 CDP WebSocket，零首屏竞态 + 自动覆写新标签页/iframe/WebWorker
pub async fn run_persistent_cdp_keeper(
    cdp_port: u16,
    fp: Fingerprint,
    is_native_fp: bool,
    stealth_js: String,
    startup_urls: Vec<String>,
    pending_cookies: Option<Vec<Value>>,
    stop_flag: Arc<AtomicBool>,
    ws_out: Arc<parking_lot::Mutex<String>>,
    on_cookies_imported: impl FnOnce() + Send + 'static,
) {
    let Some(info) = wait_for_cdp_ready(cdp_port, 10).await else {
        return;
    };
    let Some(browser_ws) = info.get("webSocketDebuggerUrl").and_then(|v| v.as_str()).map(|s| s.to_string()) else {
        return;
    };
    *ws_out.lock() = browser_ws.clone();

    // 构造 Emulation 命令（对 page / iframe / worker 均生效）
    let mut emu_cmds: Vec<(&'static str, Value)> = Vec::new();
    if !fp.timezone.is_empty() {
        emu_cmds.push(("Emulation.setTimezoneOverride", json!({ "timezoneId": fp.timezone })));
    }
    if !fp.language.is_empty() {
        emu_cmds.push(("Emulation.setLocaleOverride", json!({ "locale": fp.language })));
    }
    if fp.geolocation_mode == "allow" {
        emu_cmds.push((
            "Emulation.setGeolocationOverride",
            json!({ "latitude": fp.geo_latitude, "longitude": fp.geo_longitude, "accuracy": fp.geo_accuracy }),
        ));
    }
    if !(is_native_fp && fp.prefer_native_kernel_fp) && !fp.user_agent.is_empty() {
        let accept_lang = if fp.languages.is_empty() {
            fp.language.clone()
        } else {
            fp.languages.join(",")
        };
        emu_cmds.push((
            "Emulation.setUserAgentOverride",
            json!({
                "userAgent": fp.user_agent,
                "acceptLanguage": accept_lang,
                "platform": fp.platform,
                "userAgentMetadata": build_cdp_ua_metadata(&fp),
            }),
        ));
    }

    let mut page_cmds: Vec<(&'static str, Value)> = Vec::new();
    if !stealth_js.is_empty() {
        page_cmds.push(("Page.enable", json!({})));
        page_cmds.push(("Page.addScriptToEvaluateOnNewDocument", json!({ "source": stealth_js })));
        page_cmds.push(("Runtime.evaluate", json!({ "expression": stealth_js, "silent": true })));
    }
    page_cmds.extend(emu_cmds.clone());

    let Ok((mut ws, _)) = tokio_tungstenite::connect_async(&browser_ws).await else {
        return;
    };

    let mut msg_id: i64 = 1;
    let send_cmd = |ws_tx: &mut Vec<String>, id_ref: &mut i64, method: &str, params: Value, sid: Option<&str>| -> i64 {
        let cid = *id_ref;
        *id_ref += 1;
        let mut obj = json!({ "id": cid, "method": method, "params": params });
        if let Some(s) = sid {
            obj.as_object_mut().unwrap().insert("sessionId".into(), Value::String(s.into()));
        }
        ws_tx.push(obj.to_string());
        cid
    };

    let mut init_batch = Vec::new();
    send_cmd(&mut init_batch, &mut msg_id, "Target.setDiscoverTargets", json!({ "discover": true }), None);
    send_cmd(
        &mut init_batch,
        &mut msg_id,
        "Target.setAutoAttach",
        json!({ "autoAttach": true, "waitForDebuggerOnStart": true, "flatten": true }),
        None,
    );
    for p in list_cdp_pages(cdp_port).await {
        if let Some(tid) = p.get("id").and_then(|v| v.as_str()) {
            send_cmd(&mut init_batch, &mut msg_id, "Target.attachToTarget", json!({ "targetId": tid, "flatten": true }), None);
        }
    }
    for s in init_batch {
        if ws.send(Message::Text(s)).await.is_err() {
            return;
        }
    }

    let mut attached_sessions: HashSet<String> = HashSet::new();
    let mut handled_targets: HashSet<String> = HashSet::new();
    let mut startup_done = false;
    let mut pending_startup: Option<(i64, String)> = None;
    let mut cookies_opt = pending_cookies;
    let mut on_ck = Some(on_cookies_imported);

    while !stop_flag.load(Ordering::Relaxed) {
        let next = tokio::time::timeout(Duration::from_secs(1), ws.next()).await;
        match next {
            Err(_) => {
                // 超时兜底：若初始 ACK 未到达也触发启动页导航
                if let Some((_, sid)) = pending_startup.take() {
                    if !startup_done {
                        startup_done = true;
                        if let Some(cks) = cookies_opt.take() {
                            if import_cookies_via_cdp(cdp_port, &cks).await.unwrap_or(0) > 0 {
                                if let Some(cb) = on_ck.take() {
                                    cb();
                                }
                            }
                        }
                        let mut nav_batch = Vec::new();
                        let urls: Vec<String> = startup_urls
                            .iter()
                            .map(|u| u.trim())
                            .filter(|u| !u.is_empty() && *u != "about:blank")
                            .map(normalize_url)
                            .collect();
                        if let Some(first) = urls.first() {
                            send_cmd(&mut nav_batch, &mut msg_id, "Page.navigate", json!({ "url": first }), Some(&sid));
                            for extra in &urls[1..] {
                                send_cmd(&mut nav_batch, &mut msg_id, "Target.createTarget", json!({ "url": extra }), None);
                            }
                        }
                        for s in nav_batch {
                            let _ = ws.send(Message::Text(s)).await;
                        }
                    }
                }
            }
            Ok(Some(Ok(Message::Text(txt)))) => {
                let Ok(msg) = serde_json::from_str::<Value>(&txt) else {
                    continue;
                };
                // 收到首屏指纹覆写 ACK -> 导入 Cookie 并跳转启动页（零竞态）
                if let Some((ack_id, sid)) = &pending_startup {
                    if msg.get("id").and_then(|v| v.as_i64()) == Some(*ack_id) {
                        let sid_owned = sid.clone();
                        pending_startup = None;
                        if !startup_done {
                            startup_done = true;
                            if let Some(cks) = cookies_opt.take() {
                                if import_cookies_via_cdp(cdp_port, &cks).await.unwrap_or(0) > 0 {
                                    if let Some(cb) = on_ck.take() {
                                        cb();
                                    }
                                }
                            }
                            let mut nav_batch = Vec::new();
                            let urls: Vec<String> = startup_urls
                                .iter()
                                .map(|u| u.trim())
                                .filter(|u| !u.is_empty() && *u != "about:blank")
                                .map(normalize_url)
                                .collect();
                            if let Some(first) = urls.first() {
                                send_cmd(&mut nav_batch, &mut msg_id, "Page.navigate", json!({ "url": first }), Some(&sid_owned));
                                for extra in &urls[1..] {
                                    send_cmd(&mut nav_batch, &mut msg_id, "Target.createTarget", json!({ "url": extra }), None);
                                }
                            }
                            for s in nav_batch {
                                let _ = ws.send(Message::Text(s)).await;
                            }
                        }
                        continue;
                    }
                }

                match msg.get("method").and_then(|v| v.as_str()) {
                    Some("Target.attachedToTarget") => {
                        let Some(params) = msg.get("params") else { continue };
                        let Some(sid) = params.get("sessionId").and_then(|v| v.as_str()) else { continue };
                        if attached_sessions.contains(sid) {
                            continue;
                        }
                        attached_sessions.insert(sid.to_string());
                        let tinfo = params.get("targetInfo");
                        let tid = tinfo
                            .and_then(|t| t.get("targetId"))
                            .and_then(|v| v.as_str())
                            .unwrap_or(sid);
                        let ttype = tinfo
                            .and_then(|t| t.get("type"))
                            .and_then(|v| v.as_str())
                            .unwrap_or("");
                        let waiting = params.get("waitingForDebugger").and_then(|v| v.as_bool()).unwrap_or(false);
                        let already = !handled_targets.insert(tid.to_string());

                        let mut batch = Vec::new();
                        let mut last_cid = 0;
                        if !already {
                            if ttype == "page" || ttype == "iframe" {
                                send_cmd(
                                    &mut batch,
                                    &mut msg_id,
                                    "Target.setAutoAttach",
                                    json!({ "autoAttach": true, "waitForDebuggerOnStart": true, "flatten": true }),
                                    Some(sid),
                                );
                                for (m, p) in &page_cmds {
                                    last_cid = send_cmd(&mut batch, &mut msg_id, m, p.clone(), Some(sid));
                                }
                            } else if matches!(ttype, "worker" | "service_worker" | "shared_worker") {
                                for (m, p) in &emu_cmds {
                                    last_cid = send_cmd(&mut batch, &mut msg_id, m, p.clone(), Some(sid));
                                }
                            }
                        }
                        if waiting {
                            last_cid = send_cmd(&mut batch, &mut msg_id, "Runtime.runIfWaitingForDebugger", json!({}), Some(sid));
                        }
                        for s in batch {
                            if ws.send(Message::Text(s)).await.is_err() {
                                return;
                            }
                        }
                        if !already && ttype == "page" && !startup_done && pending_startup.is_none() && last_cid > 0 {
                            pending_startup = Some((last_cid, sid.to_string()));
                        }
                    }
                    Some("Target.detachedFromTarget") => {
                        if let Some(sid) = msg.get("params").and_then(|p| p.get("sessionId")).and_then(|v| v.as_str()) {
                            attached_sessions.remove(sid);
                        }
                    }
                    _ => {}
                }
            }
            Ok(Some(Ok(_))) => {}
            _ => break,
        }
    }
}

// ---------------- Cookie 读写 ----------------
pub async fn export_cookies_via_cdp(cdp_port: u16) -> Result<Vec<Value>, String> {
    if let Some(ws) = get_active_page_ws(cdp_port).await {
        let res = cdp_call(&ws, "Network.getAllCookies", json!({})).await?;
        if let Some(arr) = res.get("cookies").and_then(|v| v.as_array()) {
            return Ok(arr.clone());
        }
    }
    if let Some(ver) = wait_for_cdp_ready(cdp_port, 2).await {
        if let Some(bws) = ver.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
            let res = cdp_call(bws, "Storage.getCookies", json!({})).await?;
            return Ok(res.get("cookies").and_then(|v| v.as_array()).cloned().unwrap_or_default());
        }
    }
    Ok(Vec::new())
}

fn normalize_cookie(c: &Value) -> Option<Value> {
    let name = c.get("name")?.as_str()?.trim();
    if name.is_empty() {
        return None;
    }
    let val = c.get("value").and_then(|v| v.as_str()).unwrap_or("");
    let domain = c.get("domain").and_then(|v| v.as_str()).unwrap_or("").trim();
    let url = c.get("url").and_then(|v| v.as_str()).unwrap_or("").trim();
    if domain.is_empty() && url.is_empty() {
        return None;
    }
    let mut obj = serde_json::Map::new();
    obj.insert("name".into(), json!(name));
    obj.insert("value".into(), json!(val));
    obj.insert("path".into(), json!(c.get("path").and_then(|v| v.as_str()).unwrap_or("/")));
    let mut secure = c.get("secure").and_then(|v| v.as_bool()).unwrap_or(false);
    obj.insert("httpOnly".into(), json!(c.get("httpOnly").and_then(|v| v.as_bool()).unwrap_or(false)));
    if !domain.is_empty() {
        obj.insert("domain".into(), json!(domain));
    }
    if !url.is_empty() {
        obj.insert("url".into(), json!(url));
    }
    if let Some(exp) = c.get("expires").or_else(|| c.get("expirationDate")).and_then(|v| v.as_f64()) {
        if exp > 0.0 {
            obj.insert("expires".into(), json!(exp));
        }
    }
    if let Some(ss) = c.get("sameSite").and_then(|v| v.as_str()) {
        match ss.to_ascii_lowercase().as_str() {
            "strict" => {
                obj.insert("sameSite".into(), json!("Strict"));
            }
            "lax" => {
                obj.insert("sameSite".into(), json!("Lax"));
            }
            "none" => {
                obj.insert("sameSite".into(), json!("None"));
                secure = true;
            }
            _ => {}
        }
    }
    obj.insert("secure".into(), json!(secure));
    Some(Value::Object(obj))
}

pub async fn import_cookies_via_cdp(cdp_port: u16, cookies: &[Value]) -> Result<usize, String> {
    let cleaned: Vec<Value> = cookies.iter().filter_map(normalize_cookie).collect();
    if cleaned.is_empty() {
        return Ok(0);
    }
    let count = cleaned.len();
    if let Some(ws) = get_active_page_ws(cdp_port).await {
        cdp_call(&ws, "Network.setCookies", json!({ "cookies": cleaned })).await?;
        return Ok(count);
    }
    if let Some(ver) = wait_for_cdp_ready(cdp_port, 2).await {
        if let Some(bws) = ver.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
            cdp_call(bws, "Storage.setCookies", json!({ "cookies": cleaned })).await?;
            return Ok(count);
        }
    }
    Err("无法连接 CDP 写入 Cookie".into())
}

pub fn parse_cookies_text(text: &str) -> Result<Vec<Value>, String> {
    let raw = text.trim();
    if raw.is_empty() {
        return Ok(Vec::new());
    }
    if raw.starts_with('[') || raw.starts_with('{') {
        let v: Value = serde_json::from_str(raw).map_err(|e| format!("JSON 解析失败: {e}"))?;
        if let Some(arr) = v.as_array() {
            return Ok(arr.clone());
        }
        if let Some(arr) = v.get("cookies").and_then(|c| c.as_array()) {
            return Ok(arr.clone());
        }
        return Err("JSON 应为 Cookie 数组或含 cookies 字段的对象".into());
    }

    let mut out = Vec::new();
    for line in raw.lines() {
        let mut ln = line.trim();
        if ln.is_empty() || (ln.starts_with('#') && !ln.starts_with("#HttpOnly_")) {
            continue;
        }
        let mut http_only = false;
        if let Some(rest) = ln.strip_prefix("#HttpOnly_") {
            http_only = true;
            ln = rest;
        }
        let parts: Vec<&str> = ln.split('\t').collect();
        if parts.len() < 7 {
            continue;
        }
        let mut obj = json!({
            "domain": parts[0],
            "path": if parts[2].is_empty() { "/" } else { parts[2] },
            "secure": parts[3].eq_ignore_ascii_case("TRUE"),
            "httpOnly": http_only,
            "name": parts[5],
            "value": parts[6],
        });
        if let Ok(exp) = parts[4].parse::<f64>() {
            if exp > 0.0 {
                obj.as_object_mut().unwrap().insert("expires".into(), json!(exp));
            }
        }
        out.push(obj);
    }
    if out.is_empty() {
        return Err("未能识别有效的 JSON 或 Netscape Cookie 内容".into());
    }
    Ok(out)
}

pub fn format_cookies_netscape(cookies: &[Value]) -> String {
    let mut lines = vec![
        "# Netscape HTTP Cookie File".to_string(),
        "# Exported by LYPOWER v2.0.0".to_string(),
        String::new(),
    ];
    for c in cookies {
        let domain = c.get("domain").and_then(|v| v.as_str()).unwrap_or("");
        if domain.is_empty() {
            continue;
        }
        let prefix = if c.get("httpOnly").and_then(|v| v.as_bool()).unwrap_or(false) {
            "#HttpOnly_"
        } else {
            ""
        };
        let flag = if domain.starts_with('.') { "TRUE" } else { "FALSE" };
        let path = c.get("path").and_then(|v| v.as_str()).unwrap_or("/");
        let secure = if c.get("secure").and_then(|v| v.as_bool()).unwrap_or(false) { "TRUE" } else { "FALSE" };
        let exp = c
            .get("expires")
            .or_else(|| c.get("expirationDate"))
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0) as i64;
        let name = c.get("name").and_then(|v| v.as_str()).unwrap_or("");
        let val = c.get("value").and_then(|v| v.as_str()).unwrap_or("");
        lines.push(format!("{prefix}{domain}\t{flag}\t{path}\t{secure}\t{exp}\t{name}\t{val}"));
    }
    lines.join("\n") + "\n"
}

// ---------------- 同步与广播动作 ----------------
pub async fn cdp_navigate(cdp_port: u16, url: &str) {
    if let Some(ws) = get_active_page_ws(cdp_port).await {
        let _ = cdp_call(&ws, "Page.navigate", json!({ "url": normalize_url(url) })).await;
    }
}

pub async fn cdp_new_tab(cdp_port: u16, url: &str) {
    let u = if url.trim().is_empty() { "about:blank".into() } else { normalize_url(url) };
    let client = local_client();
    let endpoint = format!("http://127.0.0.1:{cdp_port}/json/new?{u}");
    if client.put(&endpoint).send().await.is_err() {
        if let Some(ws) = get_active_page_ws(cdp_port).await {
            let _ = cdp_call(&ws, "Target.createTarget", json!({ "url": u })).await;
        }
    }
}

pub async fn cdp_reload(cdp_port: u16) {
    if let Some(ws) = get_active_page_ws(cdp_port).await {
        let _ = cdp_call(&ws, "Page.reload", json!({ "ignoreCache": false })).await;
    }
}

pub async fn cdp_history_step(cdp_port: u16, delta: i64) {
    if let Some(ws) = get_active_page_ws(cdp_port).await {
        if let Ok(hist) = cdp_call(&ws, "Page.getNavigationHistory", json!({})).await {
            let idx = hist.get("currentIndex").and_then(|v| v.as_i64()).unwrap_or(0);
            if let Some(entries) = hist.get("entries").and_then(|v| v.as_array()) {
                let target = idx + delta;
                if target >= 0 && (target as usize) < entries.len() {
                    if let Some(eid) = entries[target as usize].get("id") {
                        let _ = cdp_call(&ws, "Page.navigateToHistoryEntry", json!({ "entryId": eid })).await;
                    }
                }
            }
        }
    }
}

pub async fn cdp_insert_text(cdp_port: u16, text: &str) {
    if text.is_empty() {
        return;
    }
    if let Some(ws) = get_active_page_ws(cdp_port).await {
        let _ = cdp_call(&ws, "Input.insertText", json!({ "text": text })).await;
    }
}

pub async fn cdp_dispatch_mouse_ratio(
    cdp_port: u16,
    event_type: &str,
    rx: f64,
    ry: f64,
    button: &str,
    click_count: i32,
    delta_y: f64,
) {
    let Some(ws) = get_active_page_ws(cdp_port).await else { return };
    let metrics = cdp_call(&ws, "Page.getLayoutMetrics", json!({})).await.unwrap_or_default();
    let vp = metrics.get("cssVisualViewport").or_else(|| metrics.get("visualViewport"));
    let vw = vp.and_then(|v| v.get("clientWidth")).and_then(|x| x.as_f64()).unwrap_or(1200.0);
    let vh = vp.and_then(|v| v.get("clientHeight")).and_then(|x| x.as_f64()).unwrap_or(800.0);
    let x = (rx * vw).clamp(1.0, (vw - 1.0).max(1.0));
    let y = (ry * vh).clamp(1.0, (vh - 1.0).max(1.0));

    let params = if event_type == "mouseWheel" {
        json!({ "type": event_type, "x": x, "y": y, "deltaX": 0.0, "deltaY": delta_y })
    } else {
        json!({ "type": event_type, "x": x, "y": y, "button": button, "clickCount": click_count })
    };
    let _ = cdp_call(&ws, "Input.dispatchMouseEvent", params).await;
}

pub async fn cdp_dispatch_key_press(cdp_port: u16, vk: u32, key_name: &str, txt: &str) {
    let Some(ws) = get_active_page_ws(cdp_port).await else { return };
    let mut down = json!({
        "type": "rawKeyDown",
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
    });
    if !key_name.is_empty() {
        down["key"] = json!(key_name);
    }
    if !txt.is_empty() {
        down["text"] = json!(txt);
        down["unmodifiedText"] = json!(txt);
    }
    let _ = cdp_call(&ws, "Input.dispatchKeyEvent", down).await;
    if !txt.is_empty() {
        let _ = cdp_call(
            &ws,
            "Input.dispatchKeyEvent",
            json!({ "type": "char", "windowsVirtualKeyCode": vk, "text": txt, "unmodifiedText": txt }),
        )
        .await;
    }
    let _ = cdp_call(
        &ws,
        "Input.dispatchKeyEvent",
        json!({ "type": "keyUp", "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "key": key_name }),
    )
    .await;
}
