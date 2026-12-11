//! 真实一致的浏览器指纹生成器与 Fingerprint-Chromium 参数映射

use rand::rngs::StdRng;
use rand::{Rng, SeedableRng};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Fingerprint {
    pub seed: u32,
    pub os: String,
    pub chrome_major: String,
    pub chrome_full_version: String,
    pub user_agent: String,
    pub platform: String,
    pub platform_version: String,
    pub architecture: String,
    pub screen_width: u32,
    pub screen_height: u32,
    pub device_pixel_ratio: f64,
    pub color_depth: u32,
    pub hardware_concurrency: u32,
    pub device_memory: u32,
    pub max_touch_points: u32,
    pub webgl_vendor: String,
    pub webgl_renderer: String,
    pub canvas_mode: String,
    pub webgl_mode: String,
    pub audio_mode: String,
    pub client_rects_mode: String,
    pub fonts_mode: String,
    pub webrtc_mode: String,
    pub timezone_mode: String,
    pub timezone: String,
    pub language_mode: String,
    pub language: String,
    pub languages: Vec<String>,
    pub geolocation_mode: String,
    pub geo_latitude: f64,
    pub geo_longitude: f64,
    pub geo_accuracy: f64,
    pub do_not_track: String,
    pub media_devices_spoof: bool,
    pub battery_spoof: bool,
    pub prefer_native_kernel_fp: bool,
}

impl Default for Fingerprint {
    fn default() -> Self {
        generate_fingerprint("Windows", None, "America/New_York", "en-US")
    }
}

const WIN_GPUS: &[(&str, &str)] = &[
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 7600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
];

const MAC_GPUS: &[(&str, &str)] = &[
    ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)"),
    ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"),
    ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M3, Unspecified Version)"),
    ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2 Pro, Unspecified Version)"),
];

const LINUX_GPUS: &[(&str, &str)] = &[
    ("Google Inc. (Intel)", "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630 (CFL GT2), OpenGL 4.6)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6700 XT (radeonsi, navi22, LLVM 17.0.6), OpenGL 4.6)"),
    ("Google Inc. (NVIDIA Corporation)", "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 3060/PCIe/SSE2, OpenGL 4.6)"),
];

const CHROME_VERS: &[(&str, &str)] = &[
    ("152", "152.0.7810.94"),
    ("154", "154.0.7932.118"),
    ("156", "156.0.8015.62"),
    ("157", "157.0.8074.88"),
    ("158", "158.0.8127.108"),
];

pub fn country_to_lang(cc: &str) -> &'static str {
    match cc.to_ascii_uppercase().as_str() {
        "US" | "CA" => "en-US",
        "GB" | "UK" => "en-GB",
        "AU" => "en-AU",
        "SG" => "en-SG",
        "CN" => "zh-CN",
        "HK" => "zh-HK",
        "TW" => "zh-TW",
        "JP" => "ja-JP",
        "KR" => "ko-KR",
        "DE" => "de-DE",
        "FR" => "fr-FR",
        "ES" => "es-ES",
        "IT" => "it-IT",
        "NL" => "nl-NL",
        "BR" => "pt-BR",
        _ => "en-US",
    }
}

pub fn build_languages(lang: &str) -> Vec<String> {
    let primary = lang.split(',').next().unwrap_or("en-US").trim();
    let short = primary.split('-').next().unwrap_or("en");
    let mut langs = if primary == short {
        vec![primary.to_string()]
    } else {
        vec![primary.to_string(), short.to_string()]
    };
    if short != "en" {
        langs.push("en-US".into());
    }
    langs
}

pub fn generate_fingerprint(os_type: &str, seed_opt: Option<u32>, timezone: &str, language: &str) -> Fingerprint {
    let os = match os_type {
        "macOS" => "macOS",
        "Linux" => "Linux",
        _ => "Windows",
    };
    let seed = seed_opt.unwrap_or_else(|| rand::thread_rng().gen_range(10_000_000..=2_147_483_647));
    let mut rng = StdRng::seed_from_u64(seed as u64);

    let (major, full_ver) = CHROME_VERS[rng.gen_range(0..CHROME_VERS.len())];
    let (ua, platform, plat_ver, arch, gpus, screens, cpus, mems) = match os {
        "macOS" => (
            format!("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"),
            "MacIntel",
            ["14.6.1", "15.1.0", "15.2.0"][rng.gen_range(0..3)],
            "arm",
            MAC_GPUS,
            &[(1440, 900, 2.0), (1512, 982, 2.0), (1728, 1117, 2.0), (1680, 1050, 2.0)][..],
            &[8u32, 10, 12][..],
            &[8u32, 16][..],
        ),
        "Linux" => (
            format!("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"),
            "Linux x86_64",
            "6.8.0",
            "x86",
            LINUX_GPUS,
            &[(1920, 1080, 1.0), (2560, 1440, 1.0), (1600, 900, 1.0)][..],
            &[4u32, 8, 12, 16][..],
            &[8u32, 16][..],
        ),
        _ => (
            format!("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"),
            "Win32",
            ["10.0.0", "15.0.0"][rng.gen_range(0..2)],
            "x86",
            WIN_GPUS,
            &[(1920, 1080, 1.0), (1920, 1080, 1.25), (2560, 1440, 1.0), (1536, 864, 1.25), (1440, 900, 1.0), (1680, 1050, 1.0)][..],
            &[4u32, 6, 8, 12, 16][..],
            &[4u32, 8, 16][..],
        ),
    };

    let (vendor, renderer) = gpus[rng.gen_range(0..gpus.len())];
    let (sw, sh, dpr) = screens[rng.gen_range(0..screens.len())];
    let cpu = cpus[rng.gen_range(0..cpus.len())];
    let mem = mems[rng.gen_range(0..mems.len())];
    let lang = if language.trim().is_empty() { "en-US" } else { language.trim() };

    Fingerprint {
        seed,
        os: os.into(),
        chrome_major: major.into(),
        chrome_full_version: full_ver.into(),
        user_agent: ua,
        platform: platform.into(),
        platform_version: plat_ver.into(),
        architecture: arch.into(),
        screen_width: sw,
        screen_height: sh,
        device_pixel_ratio: dpr,
        color_depth: 24,
        hardware_concurrency: cpu,
        device_memory: mem,
        max_touch_points: 0,
        webgl_vendor: vendor.into(),
        webgl_renderer: renderer.into(),
        canvas_mode: "noise".into(),
        webgl_mode: "noise".into(),
        audio_mode: "noise".into(),
        client_rects_mode: "noise".into(),
        fonts_mode: "noise".into(),
        webrtc_mode: "disabled".into(),
        timezone_mode: "auto".into(),
        timezone: if timezone.trim().is_empty() { "America/New_York".into() } else { timezone.trim().into() },
        language_mode: "auto".into(),
        language: lang.into(),
        languages: build_languages(lang),
        geolocation_mode: "prompt".into(),
        geo_latitude: 40.7128,
        geo_longitude: -74.0060,
        geo_accuracy: 50.0,
        do_not_track: "unspecified".into(),
        media_devices_spoof: true,
        battery_spoof: true,
        prefer_native_kernel_fp: true,
    }
}

pub fn build_fingerprint_chromium_args(fp: &Fingerprint) -> Vec<String> {
    let plat = match fp.os.as_str() {
        "macOS" => "macos",
        "Linux" => "linux",
        _ => "windows",
    };
    let mut args = vec![
        format!("--fingerprint={}", fp.seed),
        format!("--fingerprint-platform={plat}"),
        "--fingerprint-brand=Chrome".into(),
    ];
    if !fp.platform_version.is_empty() {
        args.push(format!("--fingerprint-platform-version={}", fp.platform_version));
    }
    if !fp.chrome_full_version.is_empty() {
        args.push(format!("--fingerprint-brand-version={}", fp.chrome_full_version));
    }
    if fp.hardware_concurrency > 0 {
        args.push(format!("--fingerprint-hardware-concurrency={}", fp.hardware_concurrency));
    }
    if !fp.timezone.is_empty() {
        args.push(format!("--timezone={}", fp.timezone));
    }
    if !fp.language.is_empty() {
        args.push(format!("--lang={}", fp.language));
    }
    let langs = if fp.languages.is_empty() {
        fp.language.clone()
    } else {
        fp.languages.join(",")
    };
    args.push(format!("--accept-lang={langs}"));
    args
}

pub fn build_cdp_ua_metadata(fp: &Fingerprint) -> Value {
    let major = if fp.chrome_major.is_empty() { "158" } else { &fp.chrome_major };
    let full = if fp.chrome_full_version.is_empty() {
        format!("{major}.0.0.0")
    } else {
        fp.chrome_full_version.clone()
    };
    json!({
        "brands": [
            {"brand": "Chromium", "version": major},
            {"brand": "Google Chrome", "version": major},
            {"brand": "Not:A-Brand", "version": "24"},
        ],
        "fullVersionList": [
            {"brand": "Chromium", "version": full},
            {"brand": "Google Chrome", "version": full},
            {"brand": "Not:A-Brand", "version": "24.0.0.0"},
        ],
        "fullVersion": full,
        "platform": fp.os,
        "platformVersion": fp.platform_version,
        "architecture": fp.architecture,
        "model": "",
        "mobile": false,
        "bitness": "64",
        "wow64": false,
    })
}
