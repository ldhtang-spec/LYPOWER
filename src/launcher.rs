//! 浏览器环境启动、隔离、代理中转绑定与进程生命周期监控

use crate::cdp::{run_persistent_cdp_keeper, wait_for_cdp_ready};
use crate::config::{resolve_kernel, AppPaths};
use crate::db::{Database, ProfileRow};
use crate::fingerprint::{build_fingerprint_chromium_args, Fingerprint};
use crate::proxy::{find_free_port, ProxyRelayManager};
use crate::stealth::{build_stealth_js, write_stealth_extension};
use parking_lot::Mutex;
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[derive(Clone, Debug, Serialize)]
pub struct SessionInfo {
    pub profile_id: String,
    pub profile_name: String,
    pub pid: u32,
    pub cdp_port: u16,
    pub http_endpoint: String,
    pub ws_endpoint: String,
    pub proxy_relay_port: u16,
    pub kernel_key: String,
    pub is_native_fp: bool,
    pub started_at: f64,
    pub alive: bool,
}

struct RunningSession {
    profile_id: String,
    profile_name: String,
    pid: u32,
    cdp_port: u16,
    proxy_relay_port: u16,
    kernel_key: String,
    is_native_fp: bool,
    started_at: f64,
    ws_endpoint: Arc<Mutex<String>>,
    stop_cdp: Arc<AtomicBool>,
    child: Child,
}

impl RunningSession {
    fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    fn to_info(&mut self) -> SessionInfo {
        let alive = self.is_alive();
        SessionInfo {
            profile_id: self.profile_id.clone(),
            profile_name: self.profile_name.clone(),
            pid: self.pid,
            cdp_port: self.cdp_port,
            http_endpoint: format!("http://127.0.0.1:{}", self.cdp_port),
            ws_endpoint: self.ws_endpoint.lock().clone(),
            proxy_relay_port: self.proxy_relay_port,
            kernel_key: self.kernel_key.clone(),
            is_native_fp: self.is_native_fp,
            started_at: self.started_at,
            alive,
        }
    }
}

fn patch_chromium_preferences(user_data_dir: &Path, fp: &Fingerprint) {
    let default_dir = user_data_dir.join("Default");
    let _ = std::fs::create_dir_all(&default_dir);
    let pref_file = default_dir.join("Preferences");

    let mut prefs: Value = std::fs::read_to_string(&pref_file)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| json!({}));

    if !prefs.is_object() {
        prefs = json!({});
    }
    let obj = prefs.as_object_mut().unwrap();

    if fp.webrtc_mode == "disabled" {
        obj.insert(
            "webrtc".into(),
            json!({
                "ip_handling_policy": "disable_non_proxied_udp",
                "multiple_routes_enabled": false,
                "nonproxied_udp_enabled": false,
            }),
        );
    } else if fp.webrtc_mode == "public_only" {
        obj.insert(
            "webrtc".into(),
            json!({
                "ip_handling_policy": "default_public_interface_only",
                "multiple_routes_enabled": false,
                "nonproxied_udp_enabled": false,
            }),
        );
    }

    obj.entry("credentials_enable_service").or_insert(json!(false));
    let prof_obj = obj.entry("profile").or_insert_with(|| json!({}));
    if let Some(po) = prof_obj.as_object_mut() {
        po.insert("password_manager_enabled".into(), json!(false));
        po.insert("exit_type".into(), json!("Normal"));
        po.insert("exited_cleanly".into(), json!(true));
    }
    let trans_obj = obj.entry("translate").or_insert_with(|| json!({}));
    if let Some(to) = trans_obj.as_object_mut() {
        to.insert("enabled".into(), json!(false));
    }
    let langs = if fp.languages.is_empty() {
        fp.language.clone()
    } else {
        fp.languages.join(",")
    };
    let intl_obj = obj.entry("intl").or_insert_with(|| json!({}));
    if let Some(io) = intl_obj.as_object_mut() {
        io.insert("accept_languages".into(), json!(langs));
    }

    if let Ok(s) = serde_json::to_string(&prefs) {
        let _ = std::fs::write(&pref_file, s);
    }
}

pub struct BrowserLauncher {
    paths: AppPaths,
    db: Arc<Database>,
    relay: Arc<ProxyRelayManager>,
    sessions: Arc<Mutex<HashMap<String, RunningSession>>>,
}

impl BrowserLauncher {
    pub fn new(paths: AppPaths, db: Arc<Database>) -> Arc<Self> {
        let launcher = Arc::new(Self {
            paths,
            db,
            relay: Arc::new(ProxyRelayManager::new()),
            sessions: Arc::new(Mutex::new(HashMap::new())),
        });

        // 后台进程监控：用户手动关闭浏览器窗口后自动释放中转端口与 CDP 连接
        let weak = Arc::downgrade(&launcher);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_millis(1500)).await;
                let Some(l) = weak.upgrade() else { break };
                let mut dead = Vec::new();
                {
                    let mut map = l.sessions.lock();
                    for (id, sess) in map.iter_mut() {
                        if !sess.is_alive() {
                            sess.stop_cdp.store(true, Ordering::Relaxed);
                            dead.push(id.clone());
                        }
                    }
                    for id in &dead {
                        map.remove(id);
                    }
                }
                for id in dead {
                    l.relay.stop_relay(&id);
                }
            }
        });

        launcher
    }

    pub fn get_session(&self, id: &str) -> Option<SessionInfo> {
        let mut map = self.sessions.lock();
        let sess = map.get_mut(id)?;
        if sess.is_alive() {
            Some(sess.to_info())
        } else {
            None
        }
    }

    pub fn list_sessions(&self) -> Vec<SessionInfo> {
        let mut map = self.sessions.lock();
        map.values_mut()
            .filter_map(|s| if s.is_alive() { Some(s.to_info()) } else { None })
            .collect()
    }

    pub async fn start_profile(&self, id: &str, extra_args: &[String]) -> Result<SessionInfo, String> {
        if let Some(existing) = self.get_session(id) {
            return Ok(existing);
        }

        let prof: ProfileRow = self.db.get_profile(id).ok_or_else(|| format!("找不到环境: {id}"))?;
        let fp = prof.fingerprint.clone();
        let cfg_fp_path = self.db.get_setting("fp_chromium_path", "");
        let (kernel_key, exe_path, is_native_fp) = resolve_kernel(
            &self.paths.kernels_dir,
            &prof.kernel_type,
            &prof.kernel_path,
            &cfg_fp_path,
        )?;

        let user_data_dir = self.paths.profiles_dir.join(id);
        let _ = std::fs::create_dir_all(&user_data_dir);
        patch_chromium_preferences(&user_data_dir, &fp);

        let stealth_ext = write_stealth_extension(&user_data_dir, &fp, is_native_fp)
            .map_err(|e| format!("写入隐身扩展失败: {e}"))?;

        let mut ext_paths: Vec<String> = Vec::new();
        if is_native_fp || kernel_key != "chrome" {
            ext_paths.push(stealth_ext.to_string_lossy().to_string());
        }
        if !prof.extensions.is_empty() {
            let enabled_set: std::collections::HashSet<&str> =
                prof.extensions.iter().map(|s| s.as_str()).collect();
            for ext in self.db.list_extensions() {
                if enabled_set.contains(ext.id.as_str()) {
                    let ep = PathBuf::from(&ext.path);
                    if ep.join("manifest.json").is_file() {
                        ext_paths.push(ext.path);
                    }
                }
            }
        }

        // 代理通道：SOCKS5 或含账密一律通过纯 Tokio 本地异步中转
        let mut relay_port: u16 = 0;
        let mut proxy_arg = String::new();
        if let Some(px) = self.db.resolve_effective_proxy(&prof) {
            let has_auth = !px.username.is_empty() || !px.password.is_empty();
            if px.protocol.eq_ignore_ascii_case("socks5") || has_auth {
                relay_port = self.relay.start_relay(id, px).await?;
                proxy_arg = format!("http://127.0.0.1:{relay_port}");
            } else {
                proxy_arg = format!("{}://{}:{}", px.protocol, px.host, px.port);
            }
        }

        let cdp_port = find_free_port();
        let low_mem = self.db.get_setting("low_memory_mode", "1") == "1";

        let mut args: Vec<String> = vec![
            format!("--user-data-dir={}", user_data_dir.to_string_lossy()),
            format!("--remote-debugging-port={cdp_port}"),
            "--remote-allow-origins=*".into(),
            format!("--window-size={},{}", prof.window_width.max(600), prof.window_height.max(480)),
            "--no-first-run".into(),
            "--no-default-browser-check".into(),
            "--disable-sync".into(),
            "--disable-background-networking".into(),
            "--disable-component-update".into(),
            "--disable-default-apps".into(),
            "--disable-domain-reliability".into(),
            "--metrics-recording-only".into(),
            "--password-store=basic".into(),
            format!("--lang={}", fp.language),
        ];

        if !ext_paths.is_empty() {
            args.push(format!("--load-extension={}", ext_paths.join(",")));
        }
        if low_mem {
            args.push("--enable-features=HighEfficiencyModeAvailable".into());
            args.push("--renderer-process-limit=4".into());
        }
        if !fp.user_agent.is_empty() && !(is_native_fp && fp.prefer_native_kernel_fp) {
            args.push(format!("--user-agent={}", fp.user_agent));
        }
        if !proxy_arg.is_empty() {
            args.push(format!("--proxy-server={proxy_arg}"));
            args.push("--proxy-bypass-list=<-loopback>".into());
        }
        match fp.webrtc_mode.as_str() {
            "disabled" => {
                args.push("--force-webrtc-ip-handling-policy=disable_non_proxied_udp".into());
                args.push("--enforce-webrtc-ip-permission-check".into());
            }
            "public_only" => {
                args.push("--force-webrtc-ip-handling-policy=default_public_interface_only".into());
            }
            _ => {}
        }
        if is_native_fp {
            args.extend(build_fingerprint_chromium_args(&fp));
        }
        args.extend(extra_args.iter().cloned());
        // 先打开 about:blank，等持久 CDP 挂接并确认指纹覆写后再跳转启动页（零首屏竞态）
        args.push("about:blank".into());

        let mut raw_urls = prof.startup_urls.trim().to_string();
        if raw_urls.is_empty() {
            raw_urls = self.db.get_setting("default_startup_url", "");
        }
        let startup_urls: Vec<String> = raw_urls
            .lines()
            .map(|l| l.trim().to_string())
            .filter(|l| !l.is_empty())
            .collect();

        let mut cmd = Command::new(&exe_path);
        cmd.args(&args).stdout(Stdio::null()).stderr(Stdio::null());
        if !fp.timezone.is_empty() {
            cmd.env("TZ", &fp.timezone);
        }
        let child = cmd.spawn().map_err(|e| format!("启动浏览器内核失败: {e}"))?;
        let pid = child.id();
        let started_at = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        let ws_endpoint = Arc::new(Mutex::new(String::new()));
        let stop_cdp = Arc::new(AtomicBool::new(false));

        let info = SessionInfo {
            profile_id: id.to_string(),
            profile_name: prof.name.clone(),
            pid,
            cdp_port,
            http_endpoint: format!("http://127.0.0.1:{cdp_port}"),
            ws_endpoint: String::new(),
            proxy_relay_port: relay_port,
            kernel_key: kernel_key.clone(),
            is_native_fp,
            started_at,
            alive: true,
        };

        self.sessions.lock().insert(
            id.to_string(),
            RunningSession {
                profile_id: id.to_string(),
                profile_name: prof.name.clone(),
                pid,
                cdp_port,
                proxy_relay_port: relay_port,
                kernel_key,
                is_native_fp,
                started_at,
                ws_endpoint: ws_endpoint.clone(),
                stop_cdp: stop_cdp.clone(),
                child,
            },
        );
        self.db.mark_profile_opened(id);

        // 启动持久 CDP 守护任务
        let stealth_js = build_stealth_js(&fp, is_native_fp);
        let pending_cookies: Option<Vec<Value>> = if !prof.pending_cookies_json.trim().is_empty() {
            serde_json::from_str(&prof.pending_cookies_json).ok()
        } else {
            None
        };
        let db_clone = self.db.clone();
        let pid_str = id.to_string();
        tokio::spawn(async move {
            run_persistent_cdp_keeper(
                cdp_port,
                fp,
                is_native_fp,
                stealth_js,
                startup_urls,
                pending_cookies,
                stop_cdp,
                ws_endpoint,
                move || {
                    db_clone.set_pending_cookies(&pid_str, "");
                },
            )
            .await;
        });

        // 短暂等待 CDP 就绪以便 Local API 直接拿到 ws_endpoint
        if let Some(ver) = wait_for_cdp_ready(cdp_port, 3).await {
            if let Some(ws) = ver.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
                let mut out = info;
                out.ws_endpoint = ws.to_string();
                return Ok(out);
            }
        }
        Ok(info)
    }

    pub fn stop_profile(&self, id: &str) -> bool {
        let sess_opt = self.sessions.lock().remove(id);
        self.relay.stop_relay(id);
        if let Some(mut sess) = sess_opt {
            sess.stop_cdp.store(true, Ordering::Relaxed);
            let _ = sess.child.kill();
            let _ = sess.child.wait();
            return true;
        }
        false
    }

    pub fn stop_all(&self) {
        let ids: Vec<String> = self.sessions.lock().keys().cloned().collect();
        for id in ids {
            self.stop_profile(&id);
        }
        self.relay.stop_all();
    }
}
