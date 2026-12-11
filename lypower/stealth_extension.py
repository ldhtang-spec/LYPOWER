"""生成每个环境专属的轻量 MV3 隐身指纹注入扩展（MAIN world document_start）"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


def build_stealth_js(fp: Dict[str, Any], is_native_fp: bool = False) -> str:
    """
    生成环境专属的隐身指纹 JS 代码（供 MV3 扩展与 CDP Page.addScriptToEvaluateOnNewDocument 双重使用）。
    当使用 Fingerprint-Chromium 且 prefer_native_kernel_fp=True 时，
    仅执行互补保护（webdriver/WebRTC/电池/地理位置），避免与 C++ 内核双重伪装冲突。
    """
    native_mode = bool(is_native_fp and fp.get("prefer_native_kernel_fp", True))
    cfg = {
        "seed": int(fp.get("seed", 12345678)),
        "native_mode": native_mode,
        "platform": fp.get("platform", "Win32"),
        "hardware_concurrency": int(fp.get("hardware_concurrency", 8)),
        "device_memory": int(fp.get("device_memory", 8)),
        "max_touch_points": int(fp.get("max_touch_points", 0)),
        "language": fp.get("language", "en-US"),
        "languages": fp.get("languages") or [fp.get("language", "en-US")],
        "do_not_track": fp.get("do_not_track", "unspecified"),
        "screen_width": int(fp.get("screen_width", 1920)),
        "screen_height": int(fp.get("screen_height", 1080)),
        "device_pixel_ratio": float(fp.get("device_pixel_ratio", 1.0)),
        "color_depth": int(fp.get("color_depth", 24)),
        "webgl_vendor": fp.get("webgl_vendor", "Google Inc. (NVIDIA)"),
        "webgl_renderer": fp.get("webgl_renderer", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        "canvas_mode": fp.get("canvas_mode", "noise"),
        "webgl_mode": fp.get("webgl_mode", "noise"),
        "audio_mode": fp.get("audio_mode", "noise"),
        "client_rects_mode": fp.get("client_rects_mode", "noise"),
        "webrtc_mode": fp.get("webrtc_mode", "disabled"),
        "geolocation_mode": fp.get("geolocation_mode", "prompt"),
        "geo_latitude": float(fp.get("geo_latitude", 40.7128)),
        "geo_longitude": float(fp.get("geo_longitude", -74.0060)),
        "geo_accuracy": float(fp.get("geo_accuracy", 50)),
        "media_devices_spoof": bool(fp.get("media_devices_spoof", True)),
        "battery_spoof": bool(fp.get("battery_spoof", True)),
    }

    return f"""(() => {{
  'use strict';
  const _guard = Symbol.for('__s_ctx_guard_v1');
  if (window[_guard]) return;
  Object.defineProperty(window, _guard, {{ value: true, enumerable: false, configurable: false }});

  const CFG = {json.dumps(cfg, ensure_ascii=False)};

  // 确定性伪随机数（同一环境种子每次刷新指纹完全一致，避免被风控识别为随机抖动）
  function mulberry32(a) {{
    return function() {{
      let t = a += 0x6D2B79F5;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    }};
  }}

  // 伪装 Function.prototype.toString，使劫持函数返回 [native code]
  const nativeToString = Function.prototype.toString;
  const maskedFns = new WeakMap();
  const safeToString = function toString() {{
    if (maskedFns.has(this)) return maskedFns.get(this);
    return nativeToString.call(this);
  }};
  maskedFns.set(safeToString, 'function toString() {{ [native code] }}');
  try {{
    Object.defineProperty(Function.prototype, 'toString', {{
      value: safeToString,
      writable: true,
      configurable: true,
    }});
  }} catch (_) {{}}

  function maskNative(fn, name) {{
    maskedFns.set(fn, `function ${{name || fn.name || ''}}() {{ [native code] }}`);
    return fn;
  }}

  function defineProp(obj, prop, getter) {{
    try {{
      Object.defineProperty(obj, prop, {{
        get: maskNative(getter, `get ${{prop}}`),
        enumerable: true,
        configurable: true,
      }});
    }} catch (_) {{}}
  }}

  // 1. 仅当检测到 webdriver=true 时才覆写为原生浏览器默认值 false，避免无谓痕迹
  try {{
    if (navigator.webdriver === true) {{
      defineProp(Navigator.prototype, 'webdriver', () => false);
    }}
  }} catch (_) {{}}

  // 2. WebRTC 防本地 IP 泄漏（配合 Chromium Preferences 双重保险）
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

  // 3. 电池 API 隐私保护
  if (CFG.battery_spoof && navigator.getBattery) {{
    try {{
      const fakeBattery = {{
        charging: true,
        chargingTime: 0,
        dischargingTime: Infinity,
        level: 1.0,
        addEventListener: () => {{}},
        removeEventListener: () => {{}},
      }};
      navigator.getBattery = maskNative(() => Promise.resolve(fakeBattery), 'getBattery');
    }} catch (_) {{}}
  }}

  // 4. 地理位置伪装（allow 模式）
  if (CFG.geolocation_mode === 'allow' && navigator.geolocation) {{
    try {{
      const makePos = () => ({{
        coords: {{
          latitude: CFG.geo_latitude,
          longitude: CFG.geo_longitude,
          accuracy: CFG.geo_accuracy,
          altitude: null,
          altitudeAccuracy: null,
          heading: null,
          speed: null,
        }},
        timestamp: Date.now(),
      }});
      navigator.geolocation.getCurrentPosition = maskNative((ok) => {{
        if (typeof ok === 'function') setTimeout(() => ok(makePos()), 15);
      }}, 'getCurrentPosition');
    }} catch (_) {{}}
  }} else if (CFG.geolocation_mode === 'block' && navigator.geolocation) {{
    try {{
      navigator.geolocation.getCurrentPosition = maskNative((ok, err) => {{
        if (typeof err === 'function') err({{ code: 1, message: 'User denied Geolocation' }});
      }}, 'getCurrentPosition');
    }} catch (_) {{}}
  }}

  // 如果是 Fingerprint-Chromium 内核级模式，底层 C++ 已完成以下指纹伪装，不再重复注入
  if (CFG.native_mode) return;

  // 5. Navigator 基础硬件与语言属性
  defineProp(Navigator.prototype, 'platform', () => CFG.platform);
  defineProp(Navigator.prototype, 'hardwareConcurrency', () => CFG.hardware_concurrency);
  defineProp(Navigator.prototype, 'deviceMemory', () => CFG.device_memory);
  defineProp(Navigator.prototype, 'maxTouchPoints', () => CFG.max_touch_points);
  defineProp(Navigator.prototype, 'language', () => CFG.language);
  defineProp(Navigator.prototype, 'languages', () => Object.freeze([...CFG.languages]));
  if (CFG.do_not_track !== 'unspecified') {{
    defineProp(Navigator.prototype, 'doNotTrack', () => CFG.do_not_track);
  }}

  // 6. Screen 尺寸与像素比
  const taskbarH = CFG.platform === 'MacIntel' ? 25 : 40;
  defineProp(Screen.prototype, 'width', () => CFG.screen_width);
  defineProp(Screen.prototype, 'height', () => CFG.screen_height);
  defineProp(Screen.prototype, 'availWidth', () => CFG.screen_width);
  defineProp(Screen.prototype, 'availHeight', () => Math.max(200, CFG.screen_height - taskbarH));
  defineProp(Screen.prototype, 'colorDepth', () => CFG.color_depth);
  defineProp(Screen.prototype, 'pixelDepth', () => CFG.color_depth);
  try {{
    defineProp(window, 'devicePixelRatio', () => CFG.device_pixel_ratio);
  }} catch (_) {{}}

  // 7. Canvas 确定性微噪点（同步覆盖 getImageData / toDataURL / toBlob）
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

      const clonePatchedCanvas = (srcCanvas) => {{
        const ctx = srcCanvas.getContext('2d');
        if (!ctx || srcCanvas.width <= 0 || srcCanvas.height <= 0 || srcCanvas.width * srcCanvas.height > 4000000) {{
          return null;
        }}
        const clone = document.createElement('canvas');
        clone.width = srcCanvas.width;
        clone.height = srcCanvas.height;
        const cctx = clone.getContext('2d');
        cctx.drawImage(srcCanvas, 0, 0);
        const img = origGetImageData.call(cctx, 0, 0, clone.width, clone.height);
        cctx.putImageData(patchImageData(img), 0, 0);
        return clone;
      }};

      const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
      CanvasRenderingContext2D.prototype.getImageData = maskNative(function getImageData() {{
        const data = origGetImageData.apply(this, arguments);
        return patchImageData(data);
      }}, 'getImageData');

      const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
      HTMLCanvasElement.prototype.toDataURL = maskNative(function toDataURL() {{
        try {{
          const clone = clonePatchedCanvas(this);
          if (clone) return origToDataURL.apply(clone, arguments);
        }} catch (_) {{}}
        return origToDataURL.apply(this, arguments);
      }}, 'toDataURL');

      const origToBlob = HTMLCanvasElement.prototype.toBlob;
      if (origToBlob) {{
        HTMLCanvasElement.prototype.toBlob = maskNative(function toBlob() {{
          try {{
            const clone = clonePatchedCanvas(this);
            if (clone) return origToBlob.apply(clone, arguments);
          }} catch (_) {{}}
          return origToBlob.apply(this, arguments);
        }}, 'toBlob');
      }}
    }} catch (_) {{}}
  }}

  // 8. WebGL Vendor / Renderer 伪装
  if (CFG.webgl_mode === 'noise') {{
    const patchWebGL = (proto) => {{
      if (!proto || !proto.getParameter) return;
      const origGetParam = proto.getParameter;
      proto.getParameter = maskNative(function getParameter(param) {{
        if (param === 37445) return CFG.webgl_vendor;
        if (param === 37446) return CFG.webgl_renderer;
        return origGetParam.apply(this, arguments);
      }}, 'getParameter');
    }};
    try {{ patchWebGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype); }} catch (_) {{}}
    try {{ patchWebGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype); }} catch (_) {{}}
  }}

  // 9. AudioContext 确定性微噪点（覆盖 getChannelData 与 copyFromChannel）
  if (CFG.audio_mode === 'noise') {{
    try {{
      const rng = mulberry32(CFG.seed ^ 0x2468ACE0);
      const delta = (rng() - 0.5) * 1e-6 || 3.7e-7;
      const origGetChannelData = AudioBuffer.prototype.getChannelData;
      AudioBuffer.prototype.getChannelData = maskNative(function getChannelData() {{
        const arr = origGetChannelData.apply(this, arguments);
        if (arr && arr.length > 0 && !arr.__ly_patched__) {{
          for (let i = 0; i < arr.length; i += 101) {{
            arr[i] = arr[i] + delta;
          }}
          try {{ Object.defineProperty(arr, '__ly_patched__', {{ value: true, enumerable: false }}); }} catch (_) {{}}
        }}
        return arr;
      }}, 'getChannelData');

      const origCopyFromChannel = AudioBuffer.prototype.copyFromChannel;
      if (origCopyFromChannel) {{
        AudioBuffer.prototype.copyFromChannel = maskNative(function copyFromChannel(dest) {{
          origCopyFromChannel.apply(this, arguments);
          if (dest && dest.length > 0) {{
            for (let i = 0; i < dest.length; i += 101) {{
              dest[i] = dest[i] + delta;
            }}
          }}
        }}, 'copyFromChannel');
      }}
    }} catch (_) {{}}
  }}

  // 10. ClientRects 确定性亚像素偏移（getBoundingClientRect 与 getClientRects 保持一致）
  if (CFG.client_rects_mode === 'noise') {{
    try {{
      const rng = mulberry32(CFG.seed ^ 0x55AA55AA);
      const dx = (rng() - 0.5) * 0.0002;
      const dy = (rng() - 0.5) * 0.0002;
      const shiftRect = (r) => new DOMRect(r.x + dx, r.y + dy, r.width, r.height);

      const origRect = Element.prototype.getBoundingClientRect;
      Element.prototype.getBoundingClientRect = maskNative(function getBoundingClientRect() {{
        return shiftRect(origRect.apply(this, arguments));
      }}, 'getBoundingClientRect');

      const origRects = Element.prototype.getClientRects;
      if (origRects) {{
        Element.prototype.getClientRects = maskNative(function getClientRects() {{
          const list = origRects.apply(this, arguments);
          const arr = [];
          for (let i = 0; i < list.length; i++) arr.push(shiftRect(list[i]));
          arr.item = (idx) => arr[idx] || null;
          return arr;
        }}, 'getClientRects');
      }}
    }} catch (_) {{}}
  }}

  // 11. MediaDevices 确定性虚拟设备 ID（补全 toJSON 与原生结构一致）
  if (CFG.media_devices_spoof && navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {{
    try {{
      const hex = (n) => ((CFG.seed * n) >>> 0).toString(16).padStart(8, '0').repeat(8).slice(0, 64);
      const makeDev = (deviceId, kind, groupId) => ({{
        deviceId,
        kind,
        label: '',
        groupId,
        toJSON() {{ return {{ deviceId, kind, label: '', groupId }}; }},
      }});
      const fakeList = [
        makeDev('default', 'audioinput', hex(3)),
        makeDev(hex(7), 'audiooutput', hex(3)),
        makeDev(hex(11), 'videoinput', hex(13)),
      ];
      navigator.mediaDevices.enumerateDevices = maskNative(() => Promise.resolve(fakeList), 'enumerateDevices');
    }} catch (_) {{}}
  }}
}})();
"""


def write_stealth_extension(profile_dir: Path, fp: Dict[str, Any], is_native_fp: bool = False) -> Path:
    """在 <profile_dir>/_lypower_ext/ 生成专属 MV3 隐身扩展（兼容 Chromium/Edge/Fingerprint-Chromium）"""
    ext_dir = profile_dir / "_lypower_ext"
    ext_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "manifest_version": 3,
        "name": "LYPOWER Shield",
        "version": "1.0.0",
        "description": "Local environment isolation helper",
        "content_scripts": [
            {
                "matches": ["<all_urls>"],
                "js": ["stealth.js"],
                "run_at": "document_start",
                "all_frames": True,
                "match_about_blank": True,
                "world": "MAIN",
            }
        ],
    }
    (ext_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (ext_dir / "stealth.js").write_text(build_stealth_js(fp, is_native_fp=is_native_fp), encoding="utf-8")
    return ext_dir
