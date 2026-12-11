//! 应用路径管理与浏览器内核自动探测

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::{Path, PathBuf};

pub const APP_NAME_CN: &str = "乐游指纹浏览器";
pub const APP_NAME_EN: &str = "LYPOWER";
pub const APP_VERSION: &str = "2.0.0";
pub const DEFAULT_API_PORT: u16 = 50325;

#[allow(dead_code)]
#[derive(Clone, Debug)]
pub struct AppPaths {
    pub base_dir: PathBuf,
    pub data_dir: PathBuf,
    pub profiles_dir: PathBuf,
    pub extensions_dir: PathBuf,
    pub kernels_dir: PathBuf,
    pub backups_dir: PathBuf,
    pub db_path: PathBuf,
}

impl AppPaths {
    pub fn resolve() -> Self {
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.to_path_buf()))
            .unwrap_or_else(|| std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));

        // 开发模式 target/debug 或 target/release 时回退到项目根，发布版直接使用 EXE 同级目录（100% 绿色便携）
        let base_dir = if exe_dir
            .file_name()
            .map(|n| n == "debug" || n == "release")
            .unwrap_or(false)
            && exe_dir
                .parent()
                .and_then(|p| p.file_name())
                .map(|n| n == "target")
                .unwrap_or(false)
        {
            exe_dir
                .parent()
                .and_then(|p| p.parent())
                .map(|p| p.to_path_buf())
                .unwrap_or(exe_dir)
        } else {
            exe_dir
        };

        let data_dir = base_dir.join("data");
        let profiles_dir = data_dir.join("profiles");
        let extensions_dir = data_dir.join("extensions");
        let kernels_dir = data_dir.join("kernels");
        let backups_dir = data_dir.join("backups");
        let db_path = data_dir.join("lypower.db");

        let paths = Self {
            base_dir,
            data_dir,
            profiles_dir,
            extensions_dir,
            kernels_dir,
            backups_dir,
            db_path,
        };
        paths.ensure_dirs();
        paths
    }

    pub fn ensure_dirs(&self) {
        for d in [
            &self.data_dir,
            &self.profiles_dir,
            &self.extensions_dir,
            &self.kernels_dir,
            &self.backups_dir,
        ] {
            let _ = std::fs::create_dir_all(d);
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct KernelInfo {
    pub key: String,
    pub name: String,
    pub path: String,
    pub version: String,
    pub installed: bool,
    pub native_fp: bool,
}

fn quick_version_from_dir(exe: &Path) -> String {
    if let Some(parent) = exe.parent() {
        if let Ok(entries) = std::fs::read_dir(parent) {
            for e in entries.flatten() {
                if e.path().is_dir() {
                    let name = e.file_name().to_string_lossy().to_string();
                    let parts: Vec<&str> = name.split('.').collect();
                    if parts.len() == 4 && parts.iter().all(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_digit())) {
                        return name;
                    }
                }
            }
        }
    }
    String::new()
}

fn scan_kernels_dir(root: &Path, depth: usize, out: &mut Vec<PathBuf>) {
    if depth > 3 || !root.is_dir() {
        return;
    }
    if let Ok(entries) = std::fs::read_dir(root) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_file() {
                if let Some(fname) = p.file_name().and_then(|s| s.to_str()) {
                    let lower = fname.to_ascii_lowercase();
                    if lower == "chrome.exe" || lower == "chromium.exe" {
                        out.push(p);
                    }
                }
            } else if p.is_dir() {
                scan_kernels_dir(&p, depth + 1, out);
            }
        }
    }
}

pub fn detect_kernels(kernels_dir: &Path, custom_fp_path: &str) -> HashMap<String, KernelInfo> {
    let local_app = std::env::var("LOCALAPPDATA").unwrap_or_default();
    let prog_files = std::env::var("ProgramFiles").unwrap_or_else(|_| r"C:\Program Files".into());
    let prog_x86 =
        std::env::var("ProgramFiles(x86)").unwrap_or_else(|_| r"C:\Program Files (x86)".into());

    let mut map = HashMap::new();

    // 1. Fingerprint-Chromium
    let mut fp_candidates = Vec::new();
    if !custom_fp_path.trim().is_empty() {
        fp_candidates.push(PathBuf::from(custom_fp_path.trim()));
    }
    fp_candidates.push(kernels_dir.join("fingerprint-chromium").join("chrome.exe"));
    fp_candidates.push(
        kernels_dir
            .join("fingerprint-chromium")
            .join("Application")
            .join("chrome.exe"),
    );
    fp_candidates.push(kernels_dir.join("chrome.exe"));
    scan_kernels_dir(kernels_dir, 0, &mut fp_candidates);

    let fp_found = fp_candidates.into_iter().find(|p| p.is_file());
    map.insert(
        "fingerprint_chromium".into(),
        KernelInfo {
            key: "fingerprint_chromium".into(),
            name: "Fingerprint-Chromium（C++ 内核级防检测）".into(),
            version: fp_found.as_deref().map(quick_version_from_dir).unwrap_or_default(),
            path: fp_found
                .as_ref()
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default(),
            installed: fp_found.is_some(),
            native_fp: true,
        },
    );

    // 2. Google Chrome
    let chrome_candidates = [
        PathBuf::from(&prog_files).join(r"Google\Chrome\Application\chrome.exe"),
        PathBuf::from(&prog_x86).join(r"Google\Chrome\Application\chrome.exe"),
        PathBuf::from(&local_app).join(r"Google\Chrome\Application\chrome.exe"),
    ];
    let chrome_found = chrome_candidates.into_iter().find(|p| p.is_file());
    map.insert(
        "chrome".into(),
        KernelInfo {
            key: "chrome".into(),
            name: "Google Chrome（本机内核 + 持久 CDP 隐身注入）".into(),
            version: chrome_found.as_deref().map(quick_version_from_dir).unwrap_or_default(),
            path: chrome_found
                .as_ref()
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default(),
            installed: chrome_found.is_some(),
            native_fp: false,
        },
    );

    // 3. Microsoft Edge
    let edge_candidates = [
        PathBuf::from(&prog_x86).join(r"Microsoft\Edge\Application\msedge.exe"),
        PathBuf::from(&prog_files).join(r"Microsoft\Edge\Application\msedge.exe"),
        PathBuf::from(&local_app).join(r"Microsoft\Edge\Application\msedge.exe"),
    ];
    let edge_found = edge_candidates.into_iter().find(|p| p.is_file());
    map.insert(
        "edge".into(),
        KernelInfo {
            key: "edge".into(),
            name: "Microsoft Edge（本机内核 + 持久 CDP 隐身注入）".into(),
            version: edge_found.as_deref().map(quick_version_from_dir).unwrap_or_default(),
            path: edge_found
                .as_ref()
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default(),
            installed: edge_found.is_some(),
            native_fp: false,
        },
    );

    map
}

pub fn resolve_kernel(
    kernels_dir: &Path,
    kernel_type: &str,
    custom_path: &str,
    configured_fp_path: &str,
) -> Result<(String, String, bool), String> {
    if kernel_type == "custom" && !custom_path.trim().is_empty() && Path::new(custom_path.trim()).is_file() {
        let is_fp = custom_path.to_ascii_lowercase().contains("fingerprint");
        return Ok(("custom".into(), custom_path.trim().into(), is_fp));
    }

    let kernels = detect_kernels(kernels_dir, configured_fp_path);
    if matches!(kernel_type, "fingerprint_chromium" | "chrome" | "edge") {
        if let Some(k) = kernels.get(kernel_type) {
            if k.installed {
                return Ok((k.key.clone(), k.path.clone(), k.native_fp));
            }
        }
    }

    for key in ["fingerprint_chromium", "chrome", "edge"] {
        if let Some(k) = kernels.get(key) {
            if k.installed {
                return Ok((k.key.clone(), k.path.clone(), k.native_fp));
            }
        }
    }

    Err("未找到可用的浏览器内核，请安装 Chrome/Edge 或在设置中指定 Fingerprint-Chromium 路径。".into())
}
