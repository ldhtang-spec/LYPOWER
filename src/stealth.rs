//! 生成每个环境专属的隐身注入脚本与 MV3 扩展（支持确定性指纹噪点 + 零全局特征泄露）

use crate::fingerprint::Fingerprint;
use serde_json::json;
use std::path::{Path, PathBuf};

pub fn build_stealth_js(fp: &Fingerprint, is_native_fp: bool) -> String {
    let native_mode = is_native_fp && fp.prefer_native_kernel_fp;
    let langs = if fp.languages.is_empty() {
        vec![fp.language.clone()]
    } else {
        fp.languages.clone()
    };
    let cfg = json!({
        "seed": fp.seed,
        "native_mode": native_mode,
        "platform": fp.platform,
        "hardware_concurrency": fp.hardware_concurrency,
        "device_memory": fp.device_memory,
        "max_touch_points": fp.max_touch_points,
        "language": fp.language,
        "languages": langs,
        "do_not_track": fp.do_not_track,
        "screen_width": fp.screen_width,
        "screen_height": fp.screen_height,
        "device_pixel_ratio": fp.device_pixel_ratio,
        "color_depth": fp.color_depth,
        "webgl_vendor": fp.webgl_vendor,
        "webgl_renderer": fp.webgl_renderer,
        "canvas_mode": fp.canvas_mode,
        "webgl_mode": fp.webgl_mode,
        "audio_mode": fp.audio_mode,
        "client_rects_mode": fp.client_rects_mode,
        "webrtc_mode": fp.webrtc_mode,
        "geolocation_mode": fp.geolocation_mode,
        "geo_latitude": fp.geo_latitude,
        "geo_longitude": fp.geo_longitude,
        "geo_accuracy": fp.geo_accuracy,
        "media_devices_spoof": fp.media_devices_spoof,
        "battery_spoof": fp.battery_spoof,
    });

    format!(
        r#"(() => {{
  'use strict';
  const _guard = Symbol.for('__s_ctx_guard_v1');
  if (window[_guard]) return;
  Object.defineProperty(window, _guard, {{ value: true, enumerable: false, configurable: false }});

  const CFG = {cfg};

  function mulberry32(a) {{
    return function() {{
      let t = a += 0x6D2B79F5;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    }};
  }}

  const nativeToString = Function.prototype.toString;
  const maskedFns = new WeakMap();
  const safeToString = function toString() {{
    if (maskedFns.has(this)) return maskedFns.get(this);
    return nativeToString.call(this);
  }};
  maskedFns.set(safeToString, 'function toString() {{ [native code] }}');
  try {{
    Object.defineProperty(Function.prototype, 'toString', {{ value: safeToString, writable: true, configurable: true }});
  }} catch (_) {{}}

  function maskNative(fn, name) {{
    maskedFns.set(fn, `function ${{name || fn.name || ''}}() {{ [native code] }}`);
    return fn;
  }}

  function defineProp(obj, prop, getter) {{
    try {{
      Object.defineProperty(obj, prop, {{ get: maskNative(getter, `get ${{prop}}`), enumerable: true, configurable: true }});
    }} catch (_) {{}}
  }}

  try {{
    if (navigator.webdriver === true) {{
      defineProp(Navigator.prototype, 'webdriver', () => false);
    }}
  }} catch (_) {{}}

  if (CFG.webrtc_mode === 'disabled') {{
    try {{
      const origRTC = window.RTCPeerConnection || window.webkitRTCPeerConnection;
      if (origRTC) {{
        const WrappedRTC = function RTCPeerConnection(config, constraints) {{
          const safeCfg = Object.assign({{}}, config || {{}}, {{ iceTransportPolicy: 'relay', iceServers: [] }});
          return new origRTC(safeCfg, constraints);
        }};
        WrappedRTC.prototype = origRTC.prototype;
        maskNative(WrappedRTC, 'RTCPeerConnection');
        window.RTCPeerConnection = WrappedRTC;
        if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = WrappedRTC;
      }}
    }} catch (_) {{}}
  }}

  if (CFG.battery_spoof && navigator.getBattery) {{
    try {{
      const fakeBattery = {{ charging: true, chargingTime: 0, dischargingTime: Infinity, level: 1.0, addEventListener: () => {{}}, removeEventListener: () => {{}} }};
      navigator.getBattery = maskNative(() => Promise.resolve(fakeBattery), 'getBattery');
    }} catch (_) {{}}
  }}

  if (CFG.geolocation_mode === 'allow' && navigator.geolocation) {{
    try {{
      const makePos = () => ({{ coords: {{ latitude: CFG.geo_latitude, longitude: CFG.geo_longitude, accuracy: CFG.geo_accuracy, altitude: null, altitudeAccuracy: null, heading: null, speed: null }}, timestamp: Date.now() }});
      navigator.geolocation.getCurrentPosition = maskNative((ok) => {{ if (typeof ok === 'function') setTimeout(() => ok(makePos()), 15); }}, 'getCurrentPosition');
    }} catch (_) {{}}
  }} else if (CFG.geolocation_mode === 'block' && navigator.geolocation) {{
    try {{
      navigator.geolocation.getCurrentPosition = maskNative((ok, err) => {{ if (typeof err === 'function') err({{ code: 1, message: 'User denied Geolocation' }}); }}, 'getCurrentPosition');
    }} catch (_) {{}}
  }}

  if (CFG.native_mode) return;

  defineProp(Navigator.prototype, 'platform', () => CFG.platform);
  defineProp(Navigator.prototype, 'hardwareConcurrency', () => CFG.hardware_concurrency);
  defineProp(Navigator.prototype, 'deviceMemory', () => CFG.device_memory);
  defineProp(Navigator.prototype, 'maxTouchPoints', () => CFG.max_touch_points);
  defineProp(Navigator.prototype, 'language', () => CFG.language);
  defineProp(Navigator.prototype, 'languages', () => Object.freeze([...CFG.languages]));
  if (CFG.do_not_track !== 'unspecified') defineProp(Navigator.prototype, 'doNotTrack', () => CFG.do_not_track);

  const taskbarH = CFG.platform === 'MacIntel' ? 25 : 40;
  defineProp(Screen.prototype, 'width', () => CFG.screen_width);
  defineProp(Screen.prototype, 'height', () => CFG.screen_height);
  defineProp(Screen.prototype, 'availWidth', () => CFG.screen_width);
  defineProp(Screen.prototype, 'availHeight', () => Math.max(200, CFG.screen_height - taskbarH));
  defineProp(Screen.prototype, 'colorDepth', () => CFG.color_depth);
  defineProp(Screen.prototype, 'pixelDepth', () => CFG.color_depth);
  try {{ defineProp(window, 'devicePixelRatio', () => CFG.device_pixel_ratio); }} catch (_) {{}}

  if (CFG.canvas_mode === 'noise') {{
    try {{
      const rng = mulberry32(CFG.seed ^ 0x13579BDF);
      let rOff = Math.floor(rng() * 3) - 1;
      const gOff = Math.floor(rng() * 3) - 1;
      const bOff = Math.floor(rng() * 3) - 1;
      if (rOff === 0 && gOff === 0 && bOff === 0) rOff = 1;
      const step = 17 + Math.floor(rng() * 23);

      const patchImageData = (imageData) => {{
        if (!imageData || !imageData.data) return imageData;
        const d = imageData.data;
        for (let i = 0; i < d.length; i += 4 * step) {{
          if (d[i + 3] > 0) {{
            d[i] = Math.min(255, Math.max(0, d[i] + rOff));
            d[i + 1] = Math.min(255, Math.max(0, d[i + 1] + gOff));
            d[i + 2] = Math.min(255, Math.max(0, d[i + 2] + bOff));
          }}
        }}
        return imageData;
      }};

      const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
      const clonePatched = (src) => {{
        const ctx = src.getContext('2d');
        if (!ctx || src.width <= 0 || src.height <= 0 || src.width * src.height > 4000000) return null;
        const c = document.createElement('canvas');
        c.width = src.width; c.height = src.height;
        const cctx = c.getContext('2d');
        cctx.drawImage(src, 0, 0);
        const img = origGetImageData.call(cctx, 0, 0, c.width, c.height);
        cctx.putImageData(patchImageData(img), 0, 0);
        return c;
      }};

      CanvasRenderingContext2D.prototype.getImageData = maskNative(function getImageData() {{
        return patchImageData(origGetImageData.apply(this, arguments));
      }}, 'getImageData');

      const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
      HTMLCanvasElement.prototype.toDataURL = maskNative(function toDataURL() {{
        try {{ const c = clonePatched(this); if (c) return origToDataURL.apply(c, arguments); }} catch (_) {{}}
        return origToDataURL.apply(this, arguments);
      }}, 'toDataURL');

      const origToBlob = HTMLCanvasElement.prototype.toBlob;
      if (origToBlob) {{
        HTMLCanvasElement.prototype.toBlob = maskNative(function toBlob() {{
          try {{ const c = clonePatched(this); if (c) return origToBlob.apply(c, arguments); }} catch (_) {{}}
          return origToBlob.apply(this, arguments);
        }}, 'toBlob');
      }}
    }} catch (_) {{}}
  }}

  if (CFG.webgl_mode === 'noise') {{
    const patchWebGL = (proto) => {{
      if (!proto || !proto.getParameter) return;
      const orig = proto.getParameter;
      proto.getParameter = maskNative(function getParameter(param) {{
        if (param === 37445) return CFG.webgl_vendor;
        if (param === 37446) return CFG.webgl_renderer;
        return orig.apply(this, arguments);
      }}, 'getParameter');
    }};
    try {{ patchWebGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype); }} catch (_) {{}}
    try {{ patchWebGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype); }} catch (_) {{}}
  }}

  if (CFG.audio_mode === 'noise') {{
    try {{
      const rng = mulberry32(CFG.seed ^ 0x2468ACE0);
      const delta = (rng() - 0.5) * 1e-6 || 3.7e-7;
      const origGet = AudioBuffer.prototype.getChannelData;
      AudioBuffer.prototype.getChannelData = maskNative(function getChannelData() {{
        const arr = origGet.apply(this, arguments);
        if (arr && arr.length > 0 && !arr.__p__) {{
          for (let i = 0; i < arr.length; i += 101) arr[i] = arr[i] + delta;
          try {{ Object.defineProperty(arr, '__p__', {{ value: true, enumerable: false }}); }} catch (_) {{}}
        }}
        return arr;
      }}, 'getChannelData');
      const origCopy = AudioBuffer.prototype.copyFromChannel;
      if (origCopy) {{
        AudioBuffer.prototype.copyFromChannel = maskNative(function copyFromChannel(dest) {{
          origCopy.apply(this, arguments);
          if (dest && dest.length > 0) for (let i = 0; i < dest.length; i += 101) dest[i] = dest[i] + delta;
        }}, 'copyFromChannel');
      }}
    }} catch (_) {{}}
  }}

  if (CFG.client_rects_mode === 'noise') {{
    try {{
      const rng = mulberry32(CFG.seed ^ 0x55AA55AA);
      const dx = (rng() - 0.5) * 0.0002;
      const dy = (rng() - 0.5) * 0.0002;
      const shift = (r) => new DOMRect(r.x + dx, r.y + dy, r.width, r.height);
      const origRect = Element.prototype.getBoundingClientRect;
      Element.prototype.getBoundingClientRect = maskNative(function getBoundingClientRect() {{ return shift(origRect.apply(this, arguments)); }}, 'getBoundingClientRect');
      const origRects = Element.prototype.getClientRects;
      if (origRects) {{
        Element.prototype.getClientRects = maskNative(function getClientRects() {{
          const list = origRects.apply(this, arguments);
          const arr = [];
          for (let i = 0; i < list.length; i++) arr.push(shift(list[i]));
          arr.item = (idx) => arr[idx] || null;
          return arr;
        }}, 'getClientRects');
      }}
    }} catch (_) {{}}
  }}

  if (CFG.media_devices_spoof && navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {{
    try {{
      const hex = (n) => ((CFG.seed * n) >>> 0).toString(16).padStart(8, '0').repeat(8).slice(0, 64);
      const mk = (deviceId, kind, groupId) => ({{ deviceId, kind, label: '', groupId, toJSON() {{ return {{ deviceId, kind, label: '', groupId }}; }} }});
      const fakeList = [mk('default', 'audioinput', hex(3)), mk(hex(7), 'audiooutput', hex(3)), mk(hex(11), 'videoinput', hex(13))];
      navigator.mediaDevices.enumerateDevices = maskNative(() => Promise.resolve(fakeList), 'enumerateDevices');
    }} catch (_) {{}}
  }}
}})();
"#
    )
}

pub fn write_stealth_extension(profile_dir: &Path, fp: &Fingerprint, is_native_fp: bool) -> std::io::Result<PathBuf> {
    let ext_dir = profile_dir.join("_lypower_ext");
    std::fs::create_dir_all(&ext_dir)?;
    let manifest = json!({
        "manifest_version": 3,
        "name": "LYPOWER Shield",
        "version": "1.0.0",
        "description": "Local environment isolation helper",
        "content_scripts": [{
            "matches": ["<all_urls>"],
            "js": ["stealth.js"],
            "run_at": "document_start",
            "all_frames": true,
            "match_about_blank": true,
            "world": "MAIN"
        }]
    });
    std::fs::write(ext_dir.join("manifest.json"), serde_json::to_string_pretty(&manifest).unwrap())?;
    std::fs::write(ext_dir.join("stealth.js"), build_stealth_js(fp, is_native_fp))?;
    Ok(ext_dir)
}
