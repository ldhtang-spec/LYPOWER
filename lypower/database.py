"""SQLite 本地存储层：管理环境、分组、代理池、扩展列表与全局设置"""

from __future__ import annotations

from contextlib import contextmanager
import json
import shutil
import sqlite3
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import BACKUPS_DIR, DB_PATH, PROFILES_DIR, ensure_dirs
from .fingerprint import generate_fingerprint


class Database:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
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
                """
            )
            # 确保默认分组存在
            now = time.time()
            conn.execute(
                "INSERT OR IGNORE INTO groups (id, name, color, sort_order, created_at) VALUES (?, ?, ?, ?, ?)",
                ("default", "默认分组", "#3b82f6", 0, now),
            )
            defaults = {
                "api_enabled": "1",
                "api_port": "50325",
                "fp_chromium_path": "",
                "low_memory_mode": "1",
                "auto_match_ip_tz": "1",
                "default_startup_url": "https://browserleaks.com/javascript",
            }
            for k, v in defaults.items():
                conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    # ---------------- Settings ----------------
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    def get_all_settings(self) -> Dict[str, str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    # ---------------- Groups ----------------
    def list_groups(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM groups ORDER BY sort_order ASC, created_at ASC").fetchall()
            return [dict(r) for r in rows]

    def create_group(self, name: str, color: str = "#3b82f6") -> Dict[str, Any]:
        gid = uuid.uuid4().hex[:10]
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO groups (id, name, color, sort_order, created_at) VALUES (?, ?, ?, ?, ?)",
                (gid, name.strip(), color, 10, now),
            )
        return {"id": gid, "name": name.strip(), "color": color, "sort_order": 10, "created_at": now}

    def delete_group(self, group_id: str) -> None:
        if group_id == "default":
            return
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE profiles SET group_id='default' WHERE group_id=?", (group_id,))
            conn.execute("DELETE FROM groups WHERE id=?", (group_id,))

    # ---------------- Proxies ----------------
    def list_proxies(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM proxies ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def get_proxy(self, proxy_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM proxies WHERE id = ?", (proxy_id,)).fetchone()
            return dict(row) if row else None

    def upsert_proxy(self, data: Dict[str, Any]) -> str:
        pid = data.get("id") or uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock, self._connect() as conn:
            exists = conn.execute("SELECT 1 FROM proxies WHERE id = ?", (pid,)).fetchone()
            if exists:
                conn.execute(
                    """
                    UPDATE proxies SET name=?, protocol=?, host=?, port=?, username=?, password=?, notes=?
                    WHERE id=?
                    """,
                    (
                        data.get("name") or f"{data.get('host')}:{data.get('port')}",
                        data.get("protocol", "http").lower(),
                        data.get("host", "").strip(),
                        int(data.get("port") or 0),
                        data.get("username", ""),
                        data.get("password", ""),
                        data.get("notes", ""),
                        pid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO proxies (id, name, protocol, host, port, username, password, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        data.get("name") or f"{data.get('host')}:{data.get('port')}",
                        data.get("protocol", "http").lower(),
                        data.get("host", "").strip(),
                        int(data.get("port") or 0),
                        data.get("username", ""),
                        data.get("password", ""),
                        data.get("notes", ""),
                        now,
                    ),
                )
        return pid

    def update_proxy_check_result(self, proxy_id: str, info: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE proxies SET
                    last_ip=?, last_country=?, last_country_code=?, last_city=?,
                    last_timezone=?, last_lat=?, last_lon=?, last_latency_ms=?, last_checked_at=?
                WHERE id=?
                """,
                (
                    info.get("ip", ""),
                    info.get("country", ""),
                    info.get("country_code", ""),
                    info.get("city", ""),
                    info.get("timezone", ""),
                    info.get("lat"),
                    info.get("lon"),
                    int(info.get("latency_ms", -1)),
                    time.time(),
                    proxy_id,
                ),
            )

    def delete_proxy(self, proxy_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE profiles SET proxy_mode='direct', proxy_id='' WHERE proxy_id=?", (proxy_id,))
            conn.execute("DELETE FROM proxies WHERE id=?", (proxy_id,))

    # ---------------- Extensions ----------------
    def list_extensions(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM extensions ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def add_extension(self, name: str, path: str, enabled_by_default: bool = False, notes: str = "") -> str:
        eid = uuid.uuid4().hex[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO extensions (id, name, path, enabled_by_default, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (eid, name.strip(), str(path), 1 if enabled_by_default else 0, notes, time.time()),
            )
        return eid

    def toggle_extension_default(self, ext_id: str, enabled: bool) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE extensions SET enabled_by_default=? WHERE id=?", (1 if enabled else 0, ext_id))

    def delete_extension(self, ext_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM extensions WHERE id=?", (ext_id,))

    # ---------------- Profiles ----------------
    def _next_serial_no(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT MAX(serial_no) AS mx FROM profiles").fetchone()
        return (row["mx"] or 0) + 1

    def _hydrate_profile(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        try:
            d["fingerprint"] = json.loads(d.get("fingerprint_json") or "{}")
        except json.JSONDecodeError:
            d["fingerprint"] = generate_fingerprint()
        try:
            d["extensions"] = json.loads(d.get("extensions_json") or "[]")
        except json.JSONDecodeError:
            d["extensions"] = []
        return d

    def list_profiles(self, group_id: str = "", keyword: str = "") -> List[Dict[str, Any]]:
        sql = "SELECT * FROM profiles WHERE 1=1"
        params: List[Any] = []
        if group_id and group_id != "all":
            sql += " AND group_id = ?"
            params.append(group_id)
        if keyword.strip():
            kw = f"%{keyword.strip()}%"
            sql += " AND (name LIKE ? OR notes LIKE ? OR tags LIKE ? OR last_ip LIKE ?)"
            params.extend([kw, kw, kw, kw])
        sql += " ORDER BY serial_no ASC"
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._hydrate_profile(r) for r in rows]

    def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            return self._hydrate_profile(row) if row else None

    def create_profile(self, data: Dict[str, Any]) -> Dict[str, Any]:
        pid = data.get("id") or f"ly_{uuid.uuid4().hex[:10]}"
        now = time.time()
        fp = data.get("fingerprint") or generate_fingerprint()
        exts = data.get("extensions")
        if exts is None:
            # 默认勾选启用中的扩展
            exts = [e["id"] for e in self.list_extensions() if e.get("enabled_by_default")]

        with self._lock, self._connect() as conn:
            serial = self._next_serial_no(conn)
            name = (data.get("name") or "").strip() or f"乐游环境-{serial:03d}"
            conn.execute(
                """
                INSERT INTO profiles (
                    id, serial_no, name, group_id, notes, tags,
                    kernel_type, kernel_path,
                    proxy_mode, proxy_id, proxy_protocol, proxy_host, proxy_port, proxy_user, proxy_pass,
                    last_ip, last_country, fingerprint_json, startup_urls, extensions_json,
                    pending_cookies_json, window_width, window_height, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    serial,
                    name,
                    data.get("group_id") or "default",
                    data.get("notes", ""),
                    data.get("tags", ""),
                    data.get("kernel_type", "auto"),
                    data.get("kernel_path", ""),
                    data.get("proxy_mode", "direct"),
                    data.get("proxy_id", ""),
                    data.get("proxy_protocol", "http"),
                    data.get("proxy_host", ""),
                    int(data.get("proxy_port") or 0),
                    data.get("proxy_user", ""),
                    data.get("proxy_pass", ""),
                    data.get("last_ip", ""),
                    data.get("last_country", ""),
                    json.dumps(fp, ensure_ascii=False),
                    data.get("startup_urls", ""),
                    json.dumps(exts, ensure_ascii=False),
                    data.get("pending_cookies_json", ""),
                    int(data.get("window_width") or 1280),
                    int(data.get("window_height") or 860),
                    now,
                    now,
                ),
            )
        return self.get_profile(pid)  # type: ignore

    def update_profile(self, profile_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_profile(profile_id)
        if not existing:
            return None
        merged = dict(existing)
        merged.update(data)
        fp = merged.get("fingerprint") or existing["fingerprint"]
        exts = merged.get("extensions", existing.get("extensions", []))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE profiles SET
                    name=?, group_id=?, notes=?, tags=?,
                    kernel_type=?, kernel_path=?,
                    proxy_mode=?, proxy_id=?, proxy_protocol=?, proxy_host=?, proxy_port=?, proxy_user=?, proxy_pass=?,
                    last_ip=?, last_country=?, fingerprint_json=?, startup_urls=?, extensions_json=?,
                    pending_cookies_json=?, window_width=?, window_height=?, updated_at=?
                WHERE id=?
                """,
                (
                    merged["name"],
                    merged.get("group_id") or "default",
                    merged.get("notes", ""),
                    merged.get("tags", ""),
                    merged.get("kernel_type", "auto"),
                    merged.get("kernel_path", ""),
                    merged.get("proxy_mode", "direct"),
                    merged.get("proxy_id", ""),
                    merged.get("proxy_protocol", "http"),
                    merged.get("proxy_host", ""),
                    int(merged.get("proxy_port") or 0),
                    merged.get("proxy_user", ""),
                    merged.get("proxy_pass", ""),
                    merged.get("last_ip", ""),
                    merged.get("last_country", ""),
                    json.dumps(fp, ensure_ascii=False),
                    merged.get("startup_urls", ""),
                    json.dumps(exts, ensure_ascii=False),
                    merged.get("pending_cookies_json", ""),
                    int(merged.get("window_width") or 1280),
                    int(merged.get("window_height") or 860),
                    time.time(),
                    profile_id,
                ),
            )
        return self.get_profile(profile_id)

    def mark_profile_opened(self, profile_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET last_opened_at=?, open_count=open_count+1 WHERE id=?",
                (time.time(), profile_id),
            )

    def set_pending_cookies(self, profile_id: str, cookies_json: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET pending_cookies_json=?, updated_at=? WHERE id=?",
                (cookies_json, time.time(), profile_id),
            )

    def delete_profile(self, profile_id: str, remove_data_dir: bool = True) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
        if remove_data_dir:
            pdir = PROFILES_DIR / profile_id
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)

    def clone_profile(self, profile_id: str, copy_user_data: bool = False, new_fingerprint: bool = True) -> Optional[Dict[str, Any]]:
        src = self.get_profile(profile_id)
        if not src:
            return None
        new_data = dict(src)
        new_data.pop("id", None)
        new_data["name"] = f"{src['name']} - 副本"
        if new_fingerprint:
            old_fp = src["fingerprint"]
            new_data["fingerprint"] = generate_fingerprint(
                os_type=old_fp.get("os", "Windows"),
                timezone=old_fp.get("timezone", "America/New_York"),
                language=old_fp.get("language", "en-US"),
            )
        created = self.create_profile(new_data)
        if copy_user_data:
            src_dir = PROFILES_DIR / profile_id
            dst_dir = PROFILES_DIR / created["id"]
            if src_dir.exists():
                shutil.copytree(src_dir, dst_dir, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*Cache*", "*Lock*", "Singleton*"))
        return created

    def resolve_effective_proxy(self, profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """获取环境实际生效的代理配置（直连返回 None）"""
        mode = profile.get("proxy_mode", "direct")
        if mode == "direct":
            return None
        if mode == "pool" and profile.get("proxy_id"):
            p = self.get_proxy(profile["proxy_id"])
            if p and p.get("host") and p.get("port"):
                return {
                    "protocol": p["protocol"],
                    "host": p["host"],
                    "port": int(p["port"]),
                    "username": p.get("username", ""),
                    "password": p.get("password", ""),
                }
            return None
        if mode == "custom" and profile.get("proxy_host") and profile.get("proxy_port"):
            return {
                "protocol": profile.get("proxy_protocol", "http"),
                "host": profile["proxy_host"],
                "port": int(profile["proxy_port"]),
                "username": profile.get("proxy_user", ""),
                "password": profile.get("proxy_pass", ""),
            }
        return None

    # ---------------- Backup & Restore ----------------
    def export_profile_backup(self, profile_id: str, dest_zip: Optional[Path] = None, include_user_data: bool = True) -> Path:
        prof = self.get_profile(profile_id)
        if not prof:
            raise ValueError(f"Profile not found: {profile_id}")
        ensure_dirs()
        if dest_zip is None:
            ts = time.strftime("%Y%m%d_%H%M%S")
            safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in prof["name"])[:30]
            dest_zip = BACKUPS_DIR / f"lypower_{safe_name}_{ts}.zip"

        with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("profile.json", json.dumps(prof, ensure_ascii=False, indent=2))
            pdir = PROFILES_DIR / profile_id
            if include_user_data and pdir.exists():
                skip_dirs = {"Cache", "Code Cache", "GPUCache", "GrShaderCache", "ShaderCache", "DawnCache", "Crashpad"}
                for file_path in pdir.rglob("*"):
                    if not file_path.is_file():
                        continue
                    rel = file_path.relative_to(pdir)
                    if any(part in skip_dirs for part in rel.parts):
                        continue
                    if file_path.name.startswith("Singleton") or file_path.name == "LOCK":
                        continue
                    try:
                        zf.write(file_path, arcname=str(Path("user_data") / rel))
                    except OSError:
                        pass
        return dest_zip

    def import_profile_backup(self, zip_path: Path) -> Dict[str, Any]:
        with zipfile.ZipFile(zip_path, "r") as zf:
            meta = json.loads(zf.read("profile.json").decode("utf-8"))
            meta.pop("id", None)
            meta["name"] = f"{meta.get('name', '导入环境')} (恢复)"
            created = self.create_profile(meta)
            dst_dir = PROFILES_DIR / created["id"]
            dst_dir.mkdir(parents=True, exist_ok=True)
            for member in zf.namelist():
                if member.startswith("user_data/") and not member.endswith("/"):
                    rel = Path(member).relative_to("user_data")
                    target = dst_dir / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
            return created
