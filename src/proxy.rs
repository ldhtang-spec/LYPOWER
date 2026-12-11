//! 高性能纯 Tokio 本地异步代理中转（HTTP/HTTPS/SOCKS5 含账密免弹窗 + 防本地 DNS 泄漏）与代理检测

use crate::db::EffectiveProxy;
use base64::Engine;
use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::net::{IpAddr, TcpListener as StdTcpListener};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;
use url::Url;

pub fn find_free_port() -> u16 {
    StdTcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(0)
}

pub fn parse_proxy_line(raw: &str, default_proto: &str) -> Option<EffectiveProxy> {
    let line = raw.trim();
    if line.is_empty() || line.starts_with('#') {
        return None;
    }

    if line.contains("://") {
        let u = Url::parse(line).ok()?;
        let mut proto = u.scheme().to_ascii_lowercase();
        if proto == "socks5h" {
            proto = "socks5".into();
        }
        if !matches!(proto.as_str(), "http" | "https" | "socks5") {
            proto = default_proto.to_ascii_lowercase();
        }
        let host = u.host_str()?.to_string();
        let port = u.port()?;
        return Some(EffectiveProxy {
            protocol: proto,
            host,
            port,
            username: u.username().to_string(),
            password: u.password().unwrap_or("").to_string(),
        });
    }

    if let Some((creds, addr)) = line.rsplit_once('@') {
        let (host, port_s) = addr.rsplit_once(':')?;
        let port: u16 = port_s.trim().parse().ok()?;
        let (user, pass) = creds.split_once(':').unwrap_or((creds, ""));
        return Some(EffectiveProxy {
            protocol: default_proto.to_ascii_lowercase(),
            host: host.trim().into(),
            port,
            username: user.trim().into(),
            password: pass.trim().into(),
        });
    }

    let parts: Vec<&str> = line.split(':').collect();
    if parts.len() == 2 {
        let port: u16 = parts[1].trim().parse().ok()?;
        return Some(EffectiveProxy {
            protocol: default_proto.to_ascii_lowercase(),
            host: parts[0].trim().into(),
            port,
            username: String::new(),
            password: String::new(),
        });
    }
    if parts.len() >= 4 {
        let port: u16 = parts[1].trim().parse().ok()?;
        return Some(EffectiveProxy {
            protocol: default_proto.to_ascii_lowercase(),
            host: parts[0].trim().into(),
            port,
            username: parts[2].trim().into(),
            password: parts[3..].join(":").trim().into(),
        });
    }
    None
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ProxyCheckResult {
    pub ok: bool,
    pub ip: String,
    pub country: String,
    pub country_code: String,
    pub city: String,
    pub timezone: String,
    pub lat: Option<f64>,
    pub lon: Option<f64>,
    pub latency_ms: i64,
    pub error: String,
}

pub async fn check_proxy(proxy: Option<&EffectiveProxy>) -> ProxyCheckResult {
    let mut builder = reqwest::Client::builder().timeout(Duration::from_secs(10));
    if let Some(p) = proxy {
        if !p.host.is_empty() && p.port > 0 {
            let scheme = if p.protocol.eq_ignore_ascii_case("socks5") {
                "socks5h"
            } else {
                p.protocol.as_str()
            };
            let url = format!("{scheme}://{}:{}", p.host, p.port);
            match reqwest::Proxy::all(&url) {
                Ok(mut rp) => {
                    if !p.username.is_empty() || !p.password.is_empty() {
                        rp = rp.basic_auth(&p.username, &p.password);
                    }
                    builder = builder.proxy(rp);
                }
                Err(e) => {
                    return ProxyCheckResult {
                        ok: false,
                        ip: String::new(),
                        country: String::new(),
                        country_code: String::new(),
                        city: String::new(),
                        timezone: String::new(),
                        lat: None,
                        lon: None,
                        latency_ms: -1,
                        error: format!("代理配置无效: {e}"),
                    };
                }
            }
        }
    } else {
        builder = builder.no_proxy();
    }

    let client = match builder.build() {
        Ok(c) => c,
        Err(e) => {
            return ProxyCheckResult {
                ok: false,
                ip: String::new(),
                country: String::new(),
                country_code: String::new(),
                city: String::new(),
                timezone: String::new(),
                lat: None,
                lon: None,
                latency_ms: -1,
                error: e.to_string(),
            }
        }
    };

    let endpoints = [
        ("ipwho", "https://ipwho.is/"),
        ("ipapi", "http://ip-api.com/json/?fields=status,message,country,countryCode,city,lat,lon,timezone,query"),
    ];
    let mut last_err = String::new();
    for (kind, url) in endpoints {
        let t0 = Instant::now();
        match client.get(url).header("User-Agent", "Mozilla/5.0").send().await {
            Ok(resp) => {
                let lat_ms = t0.elapsed().as_millis() as i64;
                if let Ok(v) = resp.json::<serde_json::Value>().await {
                    if kind == "ipwho" && v.get("success").and_then(|x| x.as_bool()).unwrap_or(true) {
                        if let Some(ip) = v.get("ip").and_then(|x| x.as_str()) {
                            let tz = v
                                .get("timezone")
                                .and_then(|t| t.get("id").and_then(|x| x.as_str()).or_else(|| t.as_str()))
                                .unwrap_or("")
                                .to_string();
                            return ProxyCheckResult {
                                ok: true,
                                ip: ip.into(),
                                country: v.get("country").and_then(|x| x.as_str()).unwrap_or("").into(),
                                country_code: v.get("country_code").and_then(|x| x.as_str()).unwrap_or("").into(),
                                city: v.get("city").and_then(|x| x.as_str()).unwrap_or("").into(),
                                timezone: tz,
                                lat: v.get("latitude").and_then(|x| x.as_f64()),
                                lon: v.get("longitude").and_then(|x| x.as_f64()),
                                latency_ms: lat_ms,
                                error: String::new(),
                            };
                        }
                    }
                    if kind == "ipapi" && v.get("status").and_then(|x| x.as_str()) == Some("success") {
                        return ProxyCheckResult {
                            ok: true,
                            ip: v.get("query").and_then(|x| x.as_str()).unwrap_or("").into(),
                            country: v.get("country").and_then(|x| x.as_str()).unwrap_or("").into(),
                            country_code: v.get("countryCode").and_then(|x| x.as_str()).unwrap_or("").into(),
                            city: v.get("city").and_then(|x| x.as_str()).unwrap_or("").into(),
                            timezone: v.get("timezone").and_then(|x| x.as_str()).unwrap_or("").into(),
                            lat: v.get("lat").and_then(|x| x.as_f64()),
                            lon: v.get("lon").and_then(|x| x.as_f64()),
                            latency_ms: lat_ms,
                            error: String::new(),
                        };
                    }
                    last_err = v.get("message").and_then(|x| x.as_str()).unwrap_or("API 返回异常").into();
                }
            }
            Err(e) => last_err = e.to_string(),
        }
    }

    ProxyCheckResult {
        ok: false,
        ip: String::new(),
        country: String::new(),
        country_code: String::new(),
        city: String::new(),
        timezone: String::new(),
        lat: None,
        lon: None,
        latency_ms: -1,
        error: if last_err.is_empty() { "连接失败".into() } else { last_err },
    }
}

// ---------------- 本地异步代理中转 ----------------
pub struct ProxyRelayManager {
    shutdowns: Mutex<HashMap<String, oneshot::Sender<()>>>,
}

impl ProxyRelayManager {
    pub fn new() -> Self {
        Self {
            shutdowns: Mutex::new(HashMap::new()),
        }
    }

    pub async fn start_relay(&self, key: &str, upstream: EffectiveProxy) -> Result<u16, String> {
        self.stop_relay(key);
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .map_err(|e| format!("绑定本地代理中转端口失败: {e}"))?;
        let port = listener.local_addr().map_err(|e| e.to_string())?.port();
        let (tx, mut rx) = oneshot::channel::<()>();
        self.shutdowns.lock().insert(key.to_string(), tx);

        let up = Arc::new(upstream);
        tokio::spawn(async move {
            loop {
                tokio::select! {
                    _ = &mut rx => break,
                    acc = listener.accept() => {
                        match acc {
                            Ok((stream, _)) => {
                                let u = up.clone();
                                tokio::spawn(async move {
                                    let _ = handle_relay_client(stream, u).await;
                                });
                            }
                            Err(_) => break,
                        }
                    }
                }
            }
        });
        Ok(port)
    }

    pub fn stop_relay(&self, key: &str) {
        if let Some(tx) = self.shutdowns.lock().remove(key) {
            let _ = tx.send(());
        }
    }

    pub fn stop_all(&self) {
        let mut map = self.shutdowns.lock();
        for (_, tx) in map.drain() {
            let _ = tx.send(());
        }
    }
}

async fn read_http_head(stream: &mut TcpStream) -> std::io::Result<Vec<u8>> {
    let mut buf = Vec::with_capacity(2048);
    let mut tmp = [0u8; 1024];
    loop {
        let n = tokio::time::timeout(Duration::from_secs(15), stream.read(&mut tmp))
            .await
            .map_err(|_| std::io::Error::new(std::io::ErrorKind::TimedOut, "head timeout"))??;
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&tmp[..n]);
        if buf.windows(4).any(|w| w == b"\r\n\r\n") || buf.len() > 65536 {
            break;
        }
    }
    Ok(buf)
}

async fn open_socks5_tunnel(up: &EffectiveProxy, target_host: &str, target_port: u16) -> std::io::Result<TcpStream> {
    let mut s = tokio::time::timeout(
        Duration::from_secs(15),
        TcpStream::connect((up.host.as_str(), up.port)),
    )
    .await
    .map_err(|_| std::io::Error::new(std::io::ErrorKind::TimedOut, "socks5 connect timeout"))??;

    // 1. 认证协商
    let has_auth = !up.username.is_empty() || !up.password.is_empty();
    if has_auth {
        s.write_all(&[0x05, 0x02, 0x00, 0x02]).await?;
    } else {
        s.write_all(&[0x05, 0x01, 0x00]).await?;
    }
    let mut resp = [0u8; 2];
    s.read_exact(&mut resp).await?;
    if resp[0] != 5 || resp[1] == 0xFF {
        return Err(std::io::Error::new(std::io::ErrorKind::PermissionDenied, "SOCKS5 协商失败"));
    }

    // 2. RFC 1929 账密认证
    if resp[1] == 0x02 {
        let ub = up.username.as_bytes();
        let pb = up.password.as_bytes();
        let mut auth = Vec::with_capacity(3 + ub.len() + pb.len());
        auth.push(0x01);
        auth.push(ub.len() as u8);
        auth.extend_from_slice(ub);
        auth.push(pb.len() as u8);
        auth.extend_from_slice(pb);
        s.write_all(&auth).await?;
        let mut aresp = [0u8; 2];
        s.read_exact(&mut aresp).await?;
        if aresp[1] != 0 {
            return Err(std::io::Error::new(std::io::ErrorKind::PermissionDenied, "SOCKS5 账密错误"));
        }
    }

    // 3. CONNECT（严格 RFC1928：IP 字面量用 0x01/0x04，域名用 0x03 远程解析防 DNS 泄漏）
    let mut req = vec![0x05, 0x01, 0x00];
    match target_host.parse::<IpAddr>() {
        Ok(IpAddr::V4(v4)) => {
            req.push(0x01);
            req.extend_from_slice(&v4.octets());
        }
        Ok(IpAddr::V6(v6)) => {
            req.push(0x04);
            req.extend_from_slice(&v6.octets());
        }
        Err(_) => {
            let hb = target_host.as_bytes();
            req.push(0x03);
            req.push(hb.len() as u8);
            req.extend_from_slice(hb);
        }
    }
    req.extend_from_slice(&target_port.to_be_bytes());
    s.write_all(&req).await?;

    let mut head = [0u8; 4];
    s.read_exact(&mut head).await?;
    if head[1] != 0 {
        return Err(std::io::Error::new(std::io::ErrorKind::Other, format!("SOCKS5 CONNECT 错误: {}", head[1])));
    }
    match head[3] {
        1 => {
            let mut skip = [0u8; 6];
            s.read_exact(&mut skip).await?;
        }
        3 => {
            let mut l = [0u8; 1];
            s.read_exact(&mut l).await?;
            let mut skip = vec![0u8; l[0] as usize + 2];
            s.read_exact(&mut skip).await?;
        }
        4 => {
            let mut skip = [0u8; 18];
            s.read_exact(&mut skip).await?;
        }
        _ => {}
    }
    Ok(s)
}

fn basic_auth_header(up: &EffectiveProxy) -> String {
    if up.username.is_empty() && up.password.is_empty() {
        return String::new();
    }
    let token = base64::engine::general_purpose::STANDARD.encode(format!("{}:{}", up.username, up.password));
    format!("Proxy-Authorization: Basic {token}\r\n")
}

async fn handle_relay_client(mut client: TcpStream, up: Arc<EffectiveProxy>) -> std::io::Result<()> {
    let raw = read_http_head(&mut client).await?;
    if raw.is_empty() {
        return Ok(());
    }
    let head_end = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .map(|i| i + 4)
        .unwrap_or(raw.len());
    let head_str = String::from_utf8_lossy(&raw[..head_end]);
    let leftover = &raw[head_end..];
    let lines: Vec<&str> = head_str.split("\r\n").collect();
    let req_parts: Vec<&str> = lines[0].splitn(3, ' ').collect();
    if req_parts.len() < 3 {
        return Ok(());
    }
    let (method, target, http_ver) = (req_parts[0], req_parts[1], req_parts[2]);
    let is_socks5 = up.protocol.eq_ignore_ascii_case("socks5");

    if method.eq_ignore_ascii_case("CONNECT") {
        let (t_host, t_port) = match target.rsplit_once(':') {
            Some((h, p)) => (h, p.parse::<u16>().unwrap_or(443)),
            None => (target, 443),
        };
        let mut upstream = if is_socks5 {
            open_socks5_tunnel(&up, t_host, t_port).await?
        } else {
            let mut s = TcpStream::connect((up.host.as_str(), up.port)).await?;
            let auth = basic_auth_header(&up);
            let fwd = format!("CONNECT {t_host}:{t_port} HTTP/1.1\r\nHost: {t_host}:{t_port}\r\n{auth}\r\n");
            s.write_all(fwd.as_bytes()).await?;
            let rhead = read_http_head(&mut s).await?;
            let first_line = String::from_utf8_lossy(&rhead);
            if !first_line.lines().next().unwrap_or("").contains(" 200 ") {
                client.write_all(&rhead).await?;
                return Ok(());
            }
            s
        };
        client.write_all(b"HTTP/1.1 200 Connection Established\r\n\r\n").await?;
        if !leftover.is_empty() {
            upstream.write_all(leftover).await?;
        }
        let _ = tokio::io::copy_bidirectional(&mut client, &mut upstream).await;
    } else {
        let parsed = Url::parse(target).ok();
        let mut t_host = parsed.as_ref().and_then(|u| u.host_str()).unwrap_or("").to_string();
        let mut t_port = parsed.as_ref().and_then(|u| u.port_or_known_default()).unwrap_or(80);
        if t_host.is_empty() {
            for ln in &lines[1..] {
                if let Some(rest) = ln.strip_prefix("Host:").or_else(|| ln.strip_prefix("host:")) {
                    let h = rest.trim();
                    if let Some((hh, pp)) = h.rsplit_once(':') {
                        t_host = hh.into();
                        t_port = pp.parse().unwrap_or(80);
                    } else {
                        t_host = h.into();
                    }
                    break;
                }
            }
        }
        let mut upstream = if is_socks5 {
            let mut s = open_socks5_tunnel(&up, &t_host, t_port).await?;
            let path = parsed
                .as_ref()
                .map(|u| match u.query() {
                    Some(q) => format!("{}?{}", u.path(), q),
                    None => u.path().to_string(),
                })
                .unwrap_or_else(|| "/".into());
            let clean: Vec<&str> = lines[1..]
                .iter()
                .copied()
                .filter(|l| {
                    let lo = l.to_ascii_lowercase();
                    !l.is_empty() && !lo.starts_with("proxy-connection:") && !lo.starts_with("proxy-authorization:")
                })
                .collect();
            let out = format!("{method} {path} {http_ver}\r\n{}\r\n\r\n", clean.join("\r\n"));
            s.write_all(out.as_bytes()).await?;
            s
        } else {
            let mut s = TcpStream::connect((up.host.as_str(), up.port)).await?;
            let mut clean: Vec<String> = lines[1..]
                .iter()
                .filter(|l| !l.is_empty() && !l.to_ascii_lowercase().starts_with("proxy-authorization:"))
                .map(|l| l.to_string())
                .collect();
            let auth = basic_auth_header(&up);
            if !auth.is_empty() {
                clean.push(auth.trim().to_string());
            }
            let out = format!("{}\r\n{}\r\n\r\n", lines[0], clean.join("\r\n"));
            s.write_all(out.as_bytes()).await?;
            s
        };
        if !leftover.is_empty() {
            upstream.write_all(leftover).await?;
        }
        let _ = tokio::io::copy_bidirectional(&mut client, &mut upstream).await;
    }
    Ok(())
}
