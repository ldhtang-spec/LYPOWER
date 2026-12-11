//! SQLite 本地存储层（与 Python 版 lypower.db 完全兼容）

use crate::config::AppPaths;
use crate::fingerprint::{generate_fingerprint, Fingerprint};
use parking_lot::Mutex;
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use uuid::Uuid;
use zip::write::SimpleFileOptions;

fn now_ts() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct GroupRow {
    pub id: String,
    pub name: String,
    pub color: String,
    pub sort_order: i64,
    pub created_at: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ProxyRow {
    pub id: String,
    pub name: String,
    pub protocol: String,
    pub host: String,
    pub port: u16,
    pub username: String,
    pub password: String,
    pub last_ip: String,
    pub last_country: String,
    pub last_country_code: String,
    pub last_city: String,
    pub last_timezone: String,
    pub last_lat: Option<f64>,
    pub last_lon: Option<f64>,
    pub last_latency_ms: i64,
    pub last_checked_at: f64,
    pub notes: String,
    pub created_at: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct EffectiveProxy {
    pub protocol: String,
    pub host: String,
    pub port: u16,
    pub username: String,
    pub password: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ExtensionRow {
    pub id: String,
    pub name: String,
    pub path: String,
    pub enabled_by_default: bool,
    pub notes: String,
    pub created_at: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ProfileRow {
    pub id: String,
    pub serial_no: i64,
    pub name: String,
    pub group_id: String,
    pub notes: String,
    pub tags: String,
    pub kernel_type: String,
    pub kernel_path: String,
    pub proxy_mode: String,
    pub proxy_id: String,
    pub proxy_protocol: String,
    pub proxy_host: String,
    pub proxy_port: u16,
    pub proxy_user: String,
    pub proxy_pass: String,
    pub last_ip: String,
    pub last_country: String,
    pub fingerprint: Fingerprint,
    pub startup_urls: String,
    pub extensions: Vec<String>,
    pub pending_cookies_json: String,
    pub window_width: u32,
    pub window_height: u32,
    pub created_at: f64,
    pub updated_at: f64,
    pub last_opened_at: f64,
    pub open_count: i64,
}

pub struct Database {
    paths: AppPaths,
    conn: Mutex<Connection>,
}

impl Database {
    pub fn open(paths: AppPaths) -> Result<Self, String> {
        paths.ensure_dirs();
        let conn = Connection::open(&paths.db_path).map_err(|e| format!("打开数据库失败: {e}"))?;
        let _ = conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;");
        let db = Self {
            paths,
            conn: Mutex::new(conn),
        };
        db.init_schema()?;
        Ok(db)
    }

    fn init_schema(&self) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute_batch(
            r#"
            CREATE TABLE IF NOT EXISTS groups (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                color TEXT DEFAULT '#3b82f6',
                sort_order INTEGER DEFAULT 0,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS proxies (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                protocol TEXT NOT NULL DEFAULT 'http',
                host TEXT NOT NULL,
                port INTEGER NOT NULL,
                username TEXT DEFAULT '',
                password TEXT DEFAULT '',
                last_ip TEXT DEFAULT '',
                last_country TEXT DEFAULT '',
                last_country_code TEXT DEFAULT '',
                last_city TEXT DEFAULT '',
                last_timezone TEXT DEFAULT '',
                last_lat REAL,
                last_lon REAL,
                last_latency_ms INTEGER DEFAULT -1,
                last_checked_at REAL DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS extensions (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL,
                enabled_by_default INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS profiles (
                id TEXT PRIMARY KEY,
                serial_no INTEGER NOT NULL,
                name TEXT NOT NULL,
                group_id TEXT DEFAULT 'default',
                notes TEXT DEFAULT '',
                tags TEXT DEFAULT '',
                kernel_type TEXT DEFAULT 'auto',
                kernel_path TEXT DEFAULT '',
                proxy_mode TEXT DEFAULT 'direct',
                proxy_id TEXT DEFAULT '',
                proxy_protocol TEXT DEFAULT 'http',
                proxy_host TEXT DEFAULT '',
                proxy_port INTEGER DEFAULT 0,
                proxy_user TEXT DEFAULT '',
                proxy_pass TEXT DEFAULT '',
                last_ip TEXT DEFAULT '',
                last_country TEXT DEFAULT '',
                fingerprint_json TEXT NOT NULL,
                startup_urls TEXT DEFAULT '',
                extensions_json TEXT DEFAULT '[]',
                pending_cookies_json TEXT DEFAULT '',
                window_width INTEGER DEFAULT 1280,
                window_height INTEGER DEFAULT 860,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_opened_at REAL DEFAULT 0,
                open_count INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            "#,
        )
        .map_err(|e| format!("初始化表结构失败: {e}"))?;

        let now = now_ts();
        let _ = conn.execute(
            "INSERT OR IGNORE INTO groups (id, name, color, sort_order, created_at) VALUES (?1, ?2, ?3, ?4, ?5)",
            params!["default", "默认分组", "#3b82f6", 0, now],
        );

        let defaults = [
            ("api_enabled", "1"),
            ("api_port", "50325"),
            ("fp_chromium_path", ""),
            ("low_memory_mode", "1"),
            ("auto_match_ip_tz", "1"),
            ("default_startup_url", "https://browserleaks.com/javascript"),
        ];
        for (k, v) in defaults {
            let _ = conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?1, ?2)",
                params![k, v],
            );
        }
        Ok(())
    }

    // ---------------- Settings ----------------
    pub fn get_setting(&self, key: &str, default: &str) -> String {
        let conn = self.conn.lock();
        conn.query_row("SELECT value FROM settings WHERE key = ?1", params![key], |r| r.get::<_, String>(0))
            .unwrap_or_else(|_| default.to_string())
    }

    pub fn set_setting(&self, key: &str, value: &str) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?1, ?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            params![key, value],
        )
        .map_err(|e| e.to_string())?;
        Ok(())
    }

    pub fn get_all_settings(&self) -> HashMap<String, String> {
        let conn = self.conn.lock();
        let mut out = HashMap::new();
        if let Ok(mut stmt) = conn.prepare("SELECT key, value FROM settings") {
            if let Ok(rows) = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))) {
                for row in rows.flatten() {
                    out.insert(row.0, row.1);
                }
            }
        }
        out
    }

    // ---------------- Groups ----------------
    pub fn list_groups(&self) -> Vec<GroupRow> {
        let conn = self.conn.lock();
        let mut out = Vec::new();
        if let Ok(mut stmt) = conn.prepare("SELECT id, name, color, sort_order, created_at FROM groups ORDER BY sort_order ASC, created_at ASC") {
            if let Ok(rows) = stmt.query_map([], |r| {
                Ok(GroupRow {
                    id: r.get(0)?,
                    name: r.get(1)?,
                    color: r.get::<_, Option<String>>(2)?.unwrap_or_else(|| "#3b82f6".into()),
                    sort_order: r.get(3)?,
                    created_at: r.get(4)?,
                })
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }

    pub fn create_group(&self, name: &str, color: &str) -> Result<GroupRow, String> {
        let gid = Uuid::new_v4().simple().to_string()[..10].to_string();
        let now = now_ts();
        let trimmed = name.trim();
        if trimmed.is_empty() {
            return Err("分组名称不能为空".into());
        }
        let conn = self.conn.lock();
        conn.execute(
            "INSERT INTO groups (id, name, color, sort_order, created_at) VALUES (?1, ?2, ?3, 10, ?4)",
            params![gid, trimmed, color, now],
        )
        .map_err(|e| format!("创建分组失败: {e}"))?;
        Ok(GroupRow {
            id: gid,
            name: trimmed.into(),
            color: color.into(),
            sort_order: 10,
            created_at: now,
        })
    }

    pub fn delete_group(&self, group_id: &str) -> Result<(), String> {
        if group_id == "default" {
            return Ok(());
        }
        let conn = self.conn.lock();
        conn.execute("UPDATE profiles SET group_id='default' WHERE group_id=?1", params![group_id])
            .map_err(|e| e.to_string())?;
        conn.execute("DELETE FROM groups WHERE id=?1", params![group_id])
            .map_err(|e| e.to_string())?;
        Ok(())
    }

    // ---------------- Proxies ----------------
    pub fn list_proxies(&self) -> Vec<ProxyRow> {
        let conn = self.conn.lock();
        let mut out = Vec::new();
        let sql = "SELECT id, name, protocol, host, port, username, password, last_ip, last_country, last_country_code, last_city, last_timezone, last_lat, last_lon, last_latency_ms, last_checked_at, notes, created_at FROM proxies ORDER BY created_at DESC";
        if let Ok(mut stmt) = conn.prepare(sql) {
            if let Ok(rows) = stmt.query_map([], |r| {
                Ok(ProxyRow {
                    id: r.get(0)?,
                    name: r.get(1)?,
                    protocol: r.get(2)?,
                    host: r.get(3)?,
                    port: r.get::<_, i64>(4)? as u16,
                    username: r.get::<_, Option<String>>(5)?.unwrap_or_default(),
                    password: r.get::<_, Option<String>>(6)?.unwrap_or_default(),
                    last_ip: r.get::<_, Option<String>>(7)?.unwrap_or_default(),
                    last_country: r.get::<_, Option<String>>(8)?.unwrap_or_default(),
                    last_country_code: r.get::<_, Option<String>>(9)?.unwrap_or_default(),
                    last_city: r.get::<_, Option<String>>(10)?.unwrap_or_default(),
                    last_timezone: r.get::<_, Option<String>>(11)?.unwrap_or_default(),
                    last_lat: r.get(12)?,
                    last_lon: r.get(13)?,
                    last_latency_ms: r.get::<_, Option<i64>>(14)?.unwrap_or(-1),
                    last_checked_at: r.get::<_, Option<f64>>(15)?.unwrap_or(0.0),
                    notes: r.get::<_, Option<String>>(16)?.unwrap_or_default(),
                    created_at: r.get(17)?,
                })
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }

    pub fn get_proxy(&self, proxy_id: &str) -> Option<ProxyRow> {
        self.list_proxies().into_iter().find(|p| p.id == proxy_id)
    }

    pub fn upsert_proxy(&self, p: &EffectiveProxy, name: Option<&str>, notes: Option<&str>) -> Result<String, String> {
        let id = Uuid::new_v4().simple().to_string()[..12].to_string();
        let display = name
            .filter(|s| !s.trim().is_empty())
            .map(|s| s.trim().to_string())
            .unwrap_or_else(|| format!("{}:{}", p.host, p.port));
        let conn = self.conn.lock();
        conn.execute(
            "INSERT INTO proxies (id, name, protocol, host, port, username, password, notes, created_at) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9)",
            params![id, display, p.protocol.to_ascii_lowercase(), p.host.trim(), p.port as i64, p.username, p.password, notes.unwrap_or(""), now_ts()],
        )
        .map_err(|e| e.to_string())?;
        Ok(id)
    }

    pub fn update_proxy_check(
        &self,
        proxy_id: &str,
        ip: &str,
        country: &str,
        country_code: &str,
        city: &str,
        timezone: &str,
        lat: Option<f64>,
        lon: Option<f64>,
        latency_ms: i64,
    ) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute(
            "UPDATE proxies SET last_ip=?1, last_country=?2, last_country_code=?3, last_city=?4, last_timezone=?5, last_lat=?6, last_lon=?7, last_latency_ms=?8, last_checked_at=?9 WHERE id=?10",
            params![ip, country, country_code, city, timezone, lat, lon, latency_ms, now_ts(), proxy_id],
        )
        .map_err(|e| e.to_string())?;
        Ok(())
    }

    pub fn delete_proxy(&self, proxy_id: &str) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute("UPDATE profiles SET proxy_mode='direct', proxy_id='' WHERE proxy_id=?1", params![proxy_id])
            .map_err(|e| e.to_string())?;
        conn.execute("DELETE FROM proxies WHERE id=?1", params![proxy_id])
            .map_err(|e| e.to_string())?;
        Ok(())
    }

    // ---------------- Extensions ----------------
    pub fn list_extensions(&self) -> Vec<ExtensionRow> {
        let conn = self.conn.lock();
        let mut out = Vec::new();
        if let Ok(mut stmt) = conn.prepare("SELECT id, name, path, enabled_by_default, notes, created_at FROM extensions ORDER BY created_at DESC") {
            if let Ok(rows) = stmt.query_map([], |r| {
                Ok(ExtensionRow {
                    id: r.get(0)?,
                    name: r.get(1)?,
                    path: r.get(2)?,
                    enabled_by_default: r.get::<_, i64>(3)? != 0,
                    notes: r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                    created_at: r.get(5)?,
                })
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }

    pub fn add_extension(&self, name: &str, path: &str, enabled_by_default: bool) -> Result<String, String> {
        let id = Uuid::new_v4().simple().to_string()[..12].to_string();
        let conn = self.conn.lock();
        conn.execute(
            "INSERT INTO extensions (id, name, path, enabled_by_default, notes, created_at) VALUES (?1,?2,?3,?4,'',?5)",
            params![id, name.trim(), path, if enabled_by_default { 1 } else { 0 }, now_ts()],
        )
        .map_err(|e| e.to_string())?;
        Ok(id)
    }

    pub fn toggle_extension(&self, id: &str, enabled: bool) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute(
            "UPDATE extensions SET enabled_by_default=?1 WHERE id=?2",
            params![if enabled { 1 } else { 0 }, id],
        )
        .map_err(|e| e.to_string())?;
        Ok(())
    }

    pub fn delete_extension(&self, id: &str) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute("DELETE FROM extensions WHERE id=?1", params![id])
            .map_err(|e| e.to_string())?;
        Ok(())
    }

    // ---------------- Profiles ----------------
    fn hydrate_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<ProfileRow> {
        let fp_json: String = r.get(17)?;
        let fp: Fingerprint = serde_json::from_str(&fp_json).unwrap_or_default();
        let ext_json: String = r.get::<_, Option<String>>(19)?.unwrap_or_else(|| "[]".into());
        let exts: Vec<String> = serde_json::from_str(&ext_json).unwrap_or_default();

        Ok(ProfileRow {
            id: r.get(0)?,
            serial_no: r.get(1)?,
            name: r.get(2)?,
            group_id: r.get::<_, Option<String>>(3)?.unwrap_or_else(|| "default".into()),
            notes: r.get::<_, Option<String>>(4)?.unwrap_or_default(),
            tags: r.get::<_, Option<String>>(5)?.unwrap_or_default(),
            kernel_type: r.get::<_, Option<String>>(6)?.unwrap_or_else(|| "auto".into()),
            kernel_path: r.get::<_, Option<String>>(7)?.unwrap_or_default(),
            proxy_mode: r.get::<_, Option<String>>(8)?.unwrap_or_else(|| "direct".into()),
            proxy_id: r.get::<_, Option<String>>(9)?.unwrap_or_default(),
            proxy_protocol: r.get::<_, Option<String>>(10)?.unwrap_or_else(|| "http".into()),
            proxy_host: r.get::<_, Option<String>>(11)?.unwrap_or_default(),
            proxy_port: r.get::<_, Option<i64>>(12)?.unwrap_or(0) as u16,
            proxy_user: r.get::<_, Option<String>>(13)?.unwrap_or_default(),
            proxy_pass: r.get::<_, Option<String>>(14)?.unwrap_or_default(),
            last_ip: r.get::<_, Option<String>>(15)?.unwrap_or_default(),
            last_country: r.get::<_, Option<String>>(16)?.unwrap_or_default(),
            fingerprint: fp,
            startup_urls: r.get::<_, Option<String>>(18)?.unwrap_or_default(),
            extensions: exts,
            pending_cookies_json: r.get::<_, Option<String>>(20)?.unwrap_or_default(),
            window_width: r.get::<_, Option<i64>>(21)?.unwrap_or(1280) as u32,
            window_height: r.get::<_, Option<i64>>(22)?.unwrap_or(860) as u32,
            created_at: r.get(23)?,
            updated_at: r.get(24)?,
            last_opened_at: r.get::<_, Option<f64>>(25)?.unwrap_or(0.0),
            open_count: r.get::<_, Option<i64>>(26)?.unwrap_or(0),
        })
    }

    pub fn list_profiles(&self, group_id: &str, keyword: &str) -> Vec<ProfileRow> {
        let conn = self.conn.lock();
        let sql = "SELECT id, serial_no, name, group_id, notes, tags, kernel_type, kernel_path, proxy_mode, proxy_id, proxy_protocol, proxy_host, proxy_port, proxy_user, proxy_pass, last_ip, last_country, fingerprint_json, startup_urls, extensions_json, pending_cookies_json, window_width, window_height, created_at, updated_at, last_opened_at, open_count FROM profiles ORDER BY serial_no ASC";
        let mut all = Vec::new();
        if let Ok(mut stmt) = conn.prepare(sql) {
            if let Ok(rows) = stmt.query_map([], Self::hydrate_row) {
                all.extend(rows.flatten());
            }
        }
        let kw = keyword.trim().to_ascii_lowercase();
        all.into_iter()
            .filter(|p| {
                let grp_ok = group_id.is_empty() || group_id == "all" || p.group_id == group_id;
                let kw_ok = kw.is_empty()
                    || p.name.to_ascii_lowercase().contains(&kw)
                    || p.notes.to_ascii_lowercase().contains(&kw)
                    || p.tags.to_ascii_lowercase().contains(&kw)
                    || p.last_ip.to_ascii_lowercase().contains(&kw);
                grp_ok && kw_ok
            })
            .collect()
    }

    pub fn get_profile(&self, id: &str) -> Option<ProfileRow> {
        let conn = self.conn.lock();
        let sql = "SELECT id, serial_no, name, group_id, notes, tags, kernel_type, kernel_path, proxy_mode, proxy_id, proxy_protocol, proxy_host, proxy_port, proxy_user, proxy_pass, last_ip, last_country, fingerprint_json, startup_urls, extensions_json, pending_cookies_json, window_width, window_height, created_at, updated_at, last_opened_at, open_count FROM profiles WHERE id=?1";
        conn.query_row(sql, params![id], Self::hydrate_row).ok()
    }

    pub fn create_profile(&self, payload: &Value) -> Result<ProfileRow, String> {
        let pid = format!("ly_{}", &Uuid::new_v4().simple().to_string()[..10]);
        let now = now_ts();
        let fp: Fingerprint = payload
            .get("fingerprint")
            .and_then(|v| serde_json::from_value(v.clone()).ok())
            .unwrap_or_default();

        let exts: Vec<String> = payload
            .get("extensions")
            .and_then(|v| serde_json::from_value(v.clone()).ok())
            .unwrap_or_else(|| {
                self.list_extensions()
                    .into_iter()
                    .filter(|e| e.enabled_by_default)
                    .map(|e| e.id)
                    .collect()
            });

        let conn = self.conn.lock();
        let next_serial: i64 = conn
            .query_row("SELECT COALESCE(MAX(serial_no), 0) + 1 FROM profiles", [], |r| r.get(0))
            .unwrap_or(1);

        let name = payload
            .get("name")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| format!("乐游环境-{next_serial:03}"));

        let s = |k: &str, d: &str| payload.get(k).and_then(|v| v.as_str()).unwrap_or(d).to_string();
        let u = |k: &str, d: i64| payload.get(k).and_then(|v| v.as_i64()).unwrap_or(d);

        conn.execute(
            r#"INSERT INTO profiles (
                id, serial_no, name, group_id, notes, tags, kernel_type, kernel_path,
                proxy_mode, proxy_id, proxy_protocol, proxy_host, proxy_port, proxy_user, proxy_pass,
                last_ip, last_country, fingerprint_json, startup_urls, extensions_json,
                pending_cookies_json, window_width, window_height, created_at, updated_at
            ) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16,?17,?18,?19,?20,?21,?22,?23,?24,?25)"#,
            params![
                pid,
                next_serial,
                name,
                s("group_id", "default"),
                s("notes", ""),
                s("tags", ""),
                s("kernel_type", "auto"),
                s("kernel_path", ""),
                s("proxy_mode", "direct"),
                s("proxy_id", ""),
                s("proxy_protocol", "http"),
                s("proxy_host", ""),
                u("proxy_port", 0),
                s("proxy_user", ""),
                s("proxy_pass", ""),
                s("last_ip", ""),
                s("last_country", ""),
                serde_json::to_string(&fp).unwrap_or_else(|_| "{}".into()),
                s("startup_urls", ""),
                serde_json::to_string(&exts).unwrap_or_else(|_| "[]".into()),
                s("pending_cookies_json", ""),
                u("window_width", 1280),
                u("window_height", 860),
                now,
                now,
            ],
        )
        .map_err(|e| format!("创建环境失败: {e}"))?;
        drop(conn);
        self.get_profile(&pid).ok_or_else(|| "创建后读取失败".into())
    }

    pub fn update_profile(&self, id: &str, payload: &Value) -> Result<ProfileRow, String> {
        let existing = self.get_profile(id).ok_or_else(|| "环境不存在".to_string())?;
        let s = |k: &str, cur: &str| {
            payload
                .get(k)
                .and_then(|v| v.as_str())
                .map(|v| v.to_string())
                .unwrap_or_else(|| cur.to_string())
        };
        let u = |k: &str, cur: i64| payload.get(k).and_then(|v| v.as_i64()).unwrap_or(cur);

        let name_val = s("name", &existing.name);
        let name = if name_val.trim().is_empty() { existing.name.clone() } else { name_val };
        let fp: Fingerprint = payload
            .get("fingerprint")
            .and_then(|v| serde_json::from_value(v.clone()).ok())
            .unwrap_or(existing.fingerprint);
        let exts: Vec<String> = payload
            .get("extensions")
            .and_then(|v| serde_json::from_value(v.clone()).ok())
            .unwrap_or(existing.extensions);

        let conn = self.conn.lock();
        conn.execute(
            r#"UPDATE profiles SET
                name=?1, group_id=?2, notes=?3, tags=?4, kernel_type=?5, kernel_path=?6,
                proxy_mode=?7, proxy_id=?8, proxy_protocol=?9, proxy_host=?10, proxy_port=?11, proxy_user=?12, proxy_pass=?13,
                last_ip=?14, last_country=?15, fingerprint_json=?16, startup_urls=?17, extensions_json=?18,
                pending_cookies_json=?19, window_width=?20, window_height=?21, updated_at=?22
            WHERE id=?23"#,
            params![
                name,
                s("group_id", &existing.group_id),
                s("notes", &existing.notes),
                s("tags", &existing.tags),
                s("kernel_type", &existing.kernel_type),
                s("kernel_path", &existing.kernel_path),
                s("proxy_mode", &existing.proxy_mode),
                s("proxy_id", &existing.proxy_id),
                s("proxy_protocol", &existing.proxy_protocol),
                s("proxy_host", &existing.proxy_host),
                u("proxy_port", existing.proxy_port as i64),
                s("proxy_user", &existing.proxy_user),
                s("proxy_pass", &existing.proxy_pass),
                s("last_ip", &existing.last_ip),
                s("last_country", &existing.last_country),
                serde_json::to_string(&fp).unwrap_or_else(|_| "{}".into()),
                s("startup_urls", &existing.startup_urls),
                serde_json::to_string(&exts).unwrap_or_else(|_| "[]".into()),
                s("pending_cookies_json", &existing.pending_cookies_json),
                u("window_width", existing.window_width as i64),
                u("window_height", existing.window_height as i64),
                now_ts(),
                id,
            ],
        )
        .map_err(|e| format!("更新环境失败: {e}"))?;
        drop(conn);
        self.get_profile(id).ok_or_else(|| "读取更新后环境失败".into())
    }

    pub fn mark_profile_opened(&self, id: &str) {
        let conn = self.conn.lock();
        let _ = conn.execute(
            "UPDATE profiles SET last_opened_at=?1, open_count=open_count+1 WHERE id=?2",
            params![now_ts(), id],
        );
    }

    pub fn set_pending_cookies(&self, id: &str, json_str: &str) {
        let conn = self.conn.lock();
        let _ = conn.execute(
            "UPDATE profiles SET pending_cookies_json=?1, updated_at=?2 WHERE id=?3",
            params![json_str, now_ts(), id],
        );
    }

    pub fn delete_profile(&self, id: &str, remove_data: bool) -> Result<(), String> {
        let conn = self.conn.lock();
        conn.execute("DELETE FROM profiles WHERE id=?1", params![id])
            .map_err(|e| e.to_string())?;
        drop(conn);
        if remove_data {
            let pdir = self.paths.profiles_dir.join(id);
            if pdir.exists() {
                let _ = std::fs::remove_dir_all(pdir);
            }
        }
        Ok(())
    }

    pub fn clone_profile(&self, id: &str, copy_data: bool) -> Result<ProfileRow, String> {
        let src = self.get_profile(id).ok_or_else(|| "源环境不存在".to_string())?;
        let new_fp = generate_fingerprint(&src.fingerprint.os, None, &src.fingerprint.timezone, &src.fingerprint.language);
        let mut val = serde_json::to_value(&src).map_err(|e| e.to_string())?;
        if let Some(obj) = val.as_object_mut() {
            obj.insert("name".into(), Value::String(format!("{} - 副本", src.name)));
            obj.insert("fingerprint".into(), serde_json::to_value(&new_fp).unwrap());
        }
        let created = self.create_profile(&val)?;
        if copy_data {
            let src_dir = self.paths.profiles_dir.join(id);
            let dst_dir = self.paths.profiles_dir.join(&created.id);
            if src_dir.exists() {
                copy_dir_skip_cache(&src_dir, &dst_dir);
            }
        }
        Ok(created)
    }

    pub fn resolve_effective_proxy(&self, prof: &ProfileRow) -> Option<EffectiveProxy> {
        match prof.proxy_mode.as_str() {
            "pool" if !prof.proxy_id.is_empty() => {
                let p = self.get_proxy(&prof.proxy_id)?;
                if p.host.is_empty() || p.port == 0 {
                    return None;
                }
                Some(EffectiveProxy {
                    protocol: p.protocol,
                    host: p.host,
                    port: p.port,
                    username: p.username,
                    password: p.password,
                })
            }
            "custom" if !prof.proxy_host.is_empty() && prof.proxy_port > 0 => Some(EffectiveProxy {
                protocol: prof.proxy_protocol.clone(),
                host: prof.proxy_host.clone(),
                port: prof.proxy_port,
                username: prof.proxy_user.clone(),
                password: prof.proxy_pass.clone(),
            }),
            _ => None,
        }
    }

    pub fn export_backup_zip(&self, id: &str, dest: &Path) -> Result<PathBuf, String> {
        let prof = self.get_profile(id).ok_or_else(|| "环境不存在".to_string())?;
        let file = std::fs::File::create(dest).map_err(|e| format!("创建备份文件失败: {e}"))?;
        let mut zf = zip::ZipWriter::new(file);
        let opts = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);

        let meta_json = serde_json::to_string_pretty(&prof).map_err(|e| e.to_string())?;
        zf.start_file("profile.json", opts).map_err(|e| e.to_string())?;
        zf.write_all(meta_json.as_bytes()).map_err(|e| e.to_string())?;

        let pdir = self.paths.profiles_dir.join(id);
        if pdir.is_dir() {
            add_dir_to_zip(&pdir, &pdir, &mut zf, opts);
        }
        zf.finish().map_err(|e| e.to_string())?;
        Ok(dest.to_path_buf())
    }

    pub fn import_backup_zip(&self, src: &Path) -> Result<ProfileRow, String> {
        let file = std::fs::File::open(src).map_err(|e| format!("打开备份失败: {e}"))?;
        let mut arch = zip::ZipArchive::new(file).map_err(|e| format!("ZIP 格式无效: {e}"))?;
        let mut meta_str = String::new();
        {
            let mut pf = arch.by_name("profile.json").map_err(|_| "ZIP 中缺少 profile.json".to_string())?;
            pf.read_to_string(&mut meta_str).map_err(|e| e.to_string())?;
        }
        let mut meta: Value = serde_json::from_str(&meta_str).map_err(|e| e.to_string())?;
        if let Some(obj) = meta.as_object_mut() {
            let old_name = obj.get("name").and_then(|v| v.as_str()).unwrap_or("导入环境");
            obj.insert("name".into(), Value::String(format!("{old_name} (恢复)")));
        }
        let created = self.create_profile(&meta)?;
        let dst_dir = self.paths.profiles_dir.join(&created.id);
        let _ = std::fs::create_dir_all(&dst_dir);

        for i in 0..arch.len() {
            if let Ok(mut entry) = arch.by_index(i) {
                let name = entry.name().to_string();
                if let Some(rel) = name.strip_prefix("user_data/") {
                    if !rel.is_empty() && !rel.ends_with('/') {
                        let out = dst_dir.join(rel);
                        if let Some(p) = out.parent() {
                            let _ = std::fs::create_dir_all(p);
                        }
                        if let Ok(mut f) = std::fs::File::create(&out) {
                            let _ = std::io::copy(&mut entry, &mut f);
                        }
                    }
                }
            }
        }
        Ok(created)
    }
}

fn should_skip_name(name: &str) -> bool {
    matches!(
        name,
        "Cache" | "Code Cache" | "GPUCache" | "GrShaderCache" | "ShaderCache" | "DawnCache" | "Crashpad" | "LOCK"
    ) || name.starts_with("Singleton")
}

fn copy_dir_skip_cache(src: &Path, dst: &Path) {
    let _ = std::fs::create_dir_all(dst);
    if let Ok(entries) = std::fs::read_dir(src) {
        for e in entries.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            if should_skip_name(&name) {
                continue;
            }
            let p = e.path();
            let t = dst.join(&name);
            if p.is_dir() {
                copy_dir_skip_cache(&p, &t);
            } else {
                let _ = std::fs::copy(&p, &t);
            }
        }
    }
}

fn add_dir_to_zip(root: &Path, cur: &Path, zf: &mut zip::ZipWriter<std::fs::File>, opts: SimpleFileOptions) {
    if let Ok(entries) = std::fs::read_dir(cur) {
        for e in entries.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            if should_skip_name(&name) {
                continue;
            }
            let p = e.path();
            if p.is_dir() {
                add_dir_to_zip(root, &p, zf, opts);
            } else if let Ok(rel) = p.strip_prefix(root) {
                let zip_name = format!("user_data/{}", rel.to_string_lossy().replace('\\', "/"));
                if zf.start_file(zip_name, opts).is_ok() {
                    if let Ok(mut f) = std::fs::File::open(&p) {
                        let _ = std::io::copy(&mut f, zf);
                    }
                }
            }
        }
    }
}
