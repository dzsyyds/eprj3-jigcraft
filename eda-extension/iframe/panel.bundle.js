"use strict";
(() => {
  var __defProp = Object.defineProperty;
  var __defNormalProp = (obj, key, value) => key in obj ? __defProp(obj, key, { enumerable: true, configurable: true, writable: true, value }) : obj[key] = value;
  var __publicField = (obj, key, value) => __defNormalProp(obj, typeof key !== "symbol" ? key + "" : key, value);

  // extension.json
  var extension_default = {
    name: "eprj3-jigcraft-companion",
    uuid: "7398e28f8ef946bdb5849025b93ad03a",
    displayName: "JigCraft \u667A\u6CBB \xB7 \u673A\u7535\u534F\u540C\u4E0E\u81EA\u7531\u5B9A\u5236",
    description: "\u5609\u7ACB\u521BEDA\u4E13\u4E1A\u7248\u534F\u540C\u5DE5\u4F5C\u53F0\uFF1A\u673A\u68B0\u5BA1\u8BA1\u5B9A\u4F4D\u3001\u591A\u677F\u53E0\u5C42\u88C5\u914D\u4E0E\u9632\u649E\u68C0\u6D4B\u3001\u5355\u677F/\u62FC\u677F DFT \u9488\u5E8A\u3001\u79BB\u7EBF Three.js 3D \u89C6\u53E3\u30010-DRC \u6D4B\u8BD5\u5E95\u677F\u3001DXF \u540C\u6B65\u3001build123d \u53D7\u9650\u6C99\u7BB1\u4E0E\u4E24\u7247\u5F0F\u7FFB\u6A21\uFF08#\u5609\u7ACB\u521BEDA AI\u751F\u6001\u70ED\u8EAB\u8D5B\uFF09",
    version: "0.9.5",
    publisher: "dzsyyds",
    engines: {
      eda: "^3.2.0"
    },
    license: "Apache-2.0",
    repository: {
      type: "git",
      url: "https://github.com/dzsyyds/eprj3-jigcraft"
    },
    categories: [
      "PCB",
      "Project"
    ],
    keywords: [
      "DFT",
      "Jig",
      "3D Shell",
      "AI",
      "MCP",
      "PCB",
      "CAD",
      "\u5916\u58F3",
      "\u6CBB\u5177",
      "\u673A\u7535\u534F\u540C"
    ],
    images: {
      logo: "./images/logo.png"
    },
    homepage: "https://github.com/dzsyyds/eprj3-jigcraft",
    bugs: "https://github.com/dzsyyds/eprj3-jigcraft/issues",
    activationEvents: {},
    entry: "./dist/index",
    dependentExtensions: {},
    headerMenus: {
      home: [
        {
          id: "jigcraftHomeMenu",
          title: "JigCraft \u667A\u6CBB",
          menuItems: [
            {
              id: "showCliCommandsHome",
              title: "\u67E5\u770B CLI / \u539F\u751F\u5916\u58F3\u547D\u4EE4",
              registerFn: "showCliCommands"
            },
            {
              id: "aboutHome",
              title: "\u5173\u4E8E JigCraft \u667A\u6CBB...",
              registerFn: "about"
            }
          ]
        }
      ],
      pcb: [
        {
          id: "jigcraftPcbMenu",
          title: "JigCraft \u667A\u6CBB",
          menuItems: [
            {
              id: "openWorkbench",
              title: "\u6253\u5F00\u667A\u6CBB\u534F\u540C\u9762\u677F (\u9884\u89C8\u4E0E\u5B9A\u4F4D)",
              registerFn: "openWorkbench"
            },
            {
              id: "exportPcbSnapshot",
              title: "\u5BFC\u51FA PCB \u6CBB\u5177\u5FEB\u7167 (JSON)",
              registerFn: "exportPcbSnapshot"
            },
            {
              id: "export3DObj",
              title: "\u5BFC\u51FA 3D \u5668\u4EF6\u9AD8\u5EA6\u6A21\u578B (OBJ)",
              registerFn: "export3DObj"
            },
            {
              id: "runLocalAudit",
              title: "\u4E00\u952E\u673A\u68B0\u5BA1\u8BA1 (\u672C\u5730\u6865\u63A5)",
              registerFn: "runLocalAudit"
            },
            {
              id: "runLocalFormShell",
              title: "\u4E00\u952E\u751F\u6210\u5F02\u5F62\u5916\u58F3 (\u672C\u5730\u6865\u63A5)",
              registerFn: "runLocalFormShell"
            },
            {
              id: "showCliCommandsPcb",
              title: "\u67E5\u770B CLI / \u539F\u751F\u5916\u58F3\u547D\u4EE4",
              registerFn: "showCliCommands"
            },
            {
              id: "aboutPcb",
              title: "\u5173\u4E8E JigCraft \u667A\u6CBB...",
              registerFn: "about"
            }
          ]
        }
      ]
    }
  };

  // src/panel/config.ts
  var EXT_VERSION = String(extension_default.version || "0.9.5");
  var DEFAULT_BRIDGE_BASE = "http://127.0.0.1:18765";
  var BRIDGE_STORAGE_KEY = "jigcraft_bridge_base_v1";
  var PREFS_KEY = "jigcraft_prefs_v1";
  var VIEWER_CACHE_LIMIT = 24;
  function normalizeBridgeBase(raw) {
    const cleaned = String(raw || "").trim().replace(/\/+$/, "");
    if (!cleaned)
      return null;
    const m = /^http:\/\/(127\.0\.0\.1|localhost):(\d{2,5})$/i.exec(cleaned);
    if (!m)
      return null;
    const host = m[1].toLowerCase();
    const port = Number(m[2]);
    if (!Number.isInteger(port) || port < 1024 || port > 65535)
      return null;
    return `http://${host}:${port}`;
  }
  function getBridgeBase() {
    try {
      const saved = localStorage.getItem(BRIDGE_STORAGE_KEY);
      const valid = saved ? normalizeBridgeBase(saved) : null;
      if (valid)
        return valid;
    } catch {
    }
    return DEFAULT_BRIDGE_BASE;
  }
  function setBridgeBase(raw) {
    const valid = normalizeBridgeBase(raw);
    if (!valid) {
      return {
        ok: false,
        value: getBridgeBase(),
        error: "\u4EC5\u652F\u6301 http://127.0.0.1:<\u7AEF\u53E3> \u6216 http://localhost:<\u7AEF\u53E3>\uFF08\u7AEF\u53E3 1024\u201365535\uFF09"
      };
    }
    try {
      localStorage.setItem(BRIDGE_STORAGE_KEY, valid);
    } catch {
    }
    return { ok: true, value: valid };
  }
  function resetBridgeBase() {
    try {
      localStorage.removeItem(BRIDGE_STORAGE_KEY);
    } catch {
    }
    return DEFAULT_BRIDGE_BASE;
  }
  function parseSemver(v) {
    const m = String(v || "").match(/(\d+)\.(\d+)\.(\d+)/);
    return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
  }
  function isVersionOlder(cur, minVer) {
    const a = parseSemver(cur);
    const b = parseSemver(minVer);
    if (!a || !b)
      return false;
    for (let i = 0; i < 3; i++) {
      if (a[i] !== b[i])
        return a[i] < b[i];
    }
    return false;
  }

  // src/panel/obj3d_cache.ts
  var Obj3DLruCache = class {
    constructor(maxEntries = 8) {
      __publicField(this, "maxEntries");
      __publicField(this, "map", /* @__PURE__ */ new Map());
      this.maxEntries = Math.max(1, maxEntries);
    }
    get size() {
      return this.map.size;
    }
    get(key) {
      if (!key)
        return null;
      const hit = this.map.get(key);
      if (!hit)
        return null;
      this.map.delete(key);
      this.map.set(key, hit);
      return hit;
    }
    set(key, entry) {
      if (!key || !entry.obj3DText && !entry.obj3DZipBase64)
        return;
      if (this.map.has(key))
        this.map.delete(key);
      const computedBytes = entry.bytes ?? entry.obj3DText.length + entry.obj3DZipBase64.length;
      this.map.set(key, {
        obj3DText: entry.obj3DText,
        obj3DZipBase64: entry.obj3DZipBase64,
        bytes: computedBytes,
        updatedAt: Date.now()
      });
      while (this.map.size > this.maxEntries) {
        const oldestKey = this.map.keys().next().value;
        if (oldestKey === void 0)
          break;
        this.map.delete(oldestKey);
      }
    }
    clear() {
      this.map.clear();
    }
  };
  function formatBytesCompact(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0)
      return "0 KB";
    if (bytes >= 1024 * 1024)
      return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }

  // src/panel/nav.ts
  var TAB_GROUP_MAP2 = {
    shell: "enclosure",
    multiboard: "enclosure",
    audit: "inspect",
    "ai-mesh": "tools",
    "ai-codegen": "tools",
    ai: "tools",
    dxf: "tools",
    jig: "tools",
    panel: "tools"
  };
  var GROUP_DEFAULT_TAB = {
    enclosure: "shell",
    inspect: "audit",
    tools: "ai-mesh"
  };
  function resolveTabTarget(rawTab, groupLastTab, aiMode) {
    let target = String(rawTab || "shell");
    if (target === "testing")
      target = groupLastTab && groupLastTab.tools && (groupLastTab.tools === "jig" || groupLastTab.tools === "panel") ? groupLastTab.tools : "jig";
    if (target === "enclosure" || target === "inspect" || target === "tools")
      target = groupLastTab && groupLastTab[target] || GROUP_DEFAULT_TAB[target];
    if (!TAB_GROUP_MAP2[target])
      target = "shell";
    const group = TAB_GROUP_MAP2[target];
    let paneName = target;
    let subKey = target;
    let nextAiMode;
    if (target === "ai-mesh") {
      paneName = "ai";
      subKey = "ai-mesh";
      nextAiMode = "mesh";
    } else if (target === "ai-codegen") {
      paneName = "ai";
      subKey = "ai-codegen";
      nextAiMode = "codegen";
    } else if (target === "ai") {
      paneName = "ai";
      const isCg = aiMode === "codegen";
      subKey = isCg ? "ai-codegen" : "ai-mesh";
      nextAiMode = isCg ? "codegen" : "mesh";
    }
    return { group, paneName, subKey, nextAiMode };
  }

  // src/panel/multiboard_canvas.ts
  var LAYER_COLORS = ["#10b981", "#3b82f6", "#f59e0b", "#8b5cf6", "#ec4899"];
  function getBoardGeom(b) {
    const src = b.dut_ir || b.snapshot;
    const out = src && src.outline;
    let bx0 = 0;
    let by0 = 0;
    let bx1 = 60;
    let by1 = 40;
    if (out && Array.isArray(out.bbox_mm) && out.bbox_mm.length >= 4) {
      [bx0, by0, bx1, by1] = out.bbox_mm.map(Number);
    } else if (out && out.width_mm && out.height_mm) {
      bx1 = Number(out.width_mm);
      by1 = Number(out.height_mm);
    }
    const cx = 0.5 * (bx0 + bx1);
    const cy = 0.5 * (by0 + by1);
    const w = Math.max(8, bx1 - bx0);
    const h = Math.max(8, by1 - by0);
    const holes = Array.isArray(src && src.mounting_holes) ? src.mounting_holes : [];
    return { bx0, by0, bx1, by1, cx, cy, w, h, holes };
  }
  function snapValue(val, step) {
    return Math.round(val / step) * step;
  }
  function holeWorldXY(h, geom, dx, dy, rotDeg) {
    const lx = Number(h.x_mm) - geom.cx;
    const ly = Number(h.y_mm) - geom.cy;
    const rad = rotDeg * Math.PI / 180;
    const ca = Math.cos(rad);
    const sa = Math.sin(rad);
    return [geom.cx + dx + lx * ca - ly * sa, geom.cy + dy + lx * sa + ly * ca];
  }
  function mountMultiBoardAlignCanvas(container, options) {
    const boards = options.boards || [];
    const isDark = options.theme === "dark";
    const wrap = document.createElement("div");
    wrap.className = "mb-align2d-wrap";
    const toolbar = document.createElement("div");
    toolbar.className = "mb-align2d-toolbar";
    const hud = document.createElement("span");
    hud.className = "mb-align2d-hud mono";
    hud.textContent = boards.length > 1 ? "\u62D6\u52A8\u4E0A\u5C42\u677F\u8C03\u6574\u504F\u79FB (0.5mm \u5438\u9644\uFF0C\u6309\u4F4F Shift 0.1mm)" : "\u8BF7\u81F3\u5C11\u6DFB\u52A0 2 \u5757 PCB";
    const btnGroup = document.createElement("div");
    btnGroup.style.display = "inline-flex";
    btnGroup.style.gap = "6px";
    const btnReset = document.createElement("button");
    btnReset.type = "button";
    btnReset.className = "btn sm";
    btnReset.textContent = "\u5C45\u4E2D\u590D\u4F4D (0,0)";
    const btnFit = document.createElement("button");
    btnFit.type = "button";
    btnFit.className = "btn sm";
    btnFit.textContent = "\u9002\u5E94\u753B\u5E03";
    btnGroup.appendChild(btnReset);
    btnGroup.appendChild(btnFit);
    toolbar.appendChild(hud);
    toolbar.appendChild(btnGroup);
    const canvas = document.createElement("canvas");
    canvas.className = "mb-align2d-canvas";
    wrap.appendChild(toolbar);
    wrap.appendChild(canvas);
    container.innerHTML = "";
    container.appendChild(wrap);
    const ctx = canvas.getContext("2d");
    let selectedIdx = boards.length > 1 ? 1 : -1;
    let draggingIdx = -1;
    let dragStartWorldX = 0;
    let dragStartWorldY = 0;
    let dragBaseDx = 0;
    let dragBaseDy = 0;
    let viewScale = 4;
    let originX = 0;
    let originY = 0;
    let cssW = 480;
    let cssH = 260;
    function fitView() {
      cssW = Math.max(220, canvas.clientWidth || container.clientWidth || 480);
      cssH = Math.max(160, canvas.clientHeight || container.clientHeight - 38 || 260);
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      boards.forEach((b, idx) => {
        const g = getBoardGeom(b);
        const dx = idx === 0 ? 0 : Number(b.mate && b.mate.dx_mm || 0);
        const dy = idx === 0 ? 0 : Number(b.mate && b.mate.dy_mm || 0);
        minX = Math.min(minX, g.bx0 + dx);
        minY = Math.min(minY, g.by0 + dy);
        maxX = Math.max(maxX, g.bx1 + dx);
        maxY = Math.max(maxY, g.by1 + dy);
      });
      if (!Number.isFinite(minX)) {
        minX = 0;
        minY = 0;
        maxX = 60;
        maxY = 40;
      }
      const spanX = Math.max(20, maxX - minX + 20);
      const spanY = Math.max(20, maxY - minY + 20);
      viewScale = Math.min(cssW / spanX, cssH / spanY) * 0.88;
      const midX = 0.5 * (minX + maxX);
      const midY = 0.5 * (minY + maxY);
      originX = cssW * 0.5 - midX * viewScale;
      originY = cssH * 0.5 + midY * viewScale;
    }
    function worldToScreen(wx, wy) {
      return [originX + wx * viewScale, originY - wy * viewScale];
    }
    function screenToWorld(sx, sy) {
      return [(sx - originX) / viewScale, (originY - sy) / viewScale];
    }
    function countAlignedHoles(targetIdx) {
      if (boards.length < 2 || targetIdx <= 0) return { aligned: 0, coords: [] };
      const anchor = boards[0];
      const target = boards[targetIdx];
      const g0 = getBoardGeom(anchor);
      const g1 = getBoardGeom(target);
      const dx = Number(target.mate && target.mate.dx_mm || 0);
      const dy = Number(target.mate && target.mate.dy_mm || 0);
      const rot = Number(target.mate && target.mate.rot_z_deg || 0);
      const coords = [];
      for (const h1 of g1.holes) {
        const [wx1, wy1] = holeWorldXY(h1, g1, dx, dy, rot);
        const hit = g0.holes.some((h0) => Math.hypot(wx1 - h0.x_mm, wy1 - h0.y_mm) <= 0.35);
        if (hit) coords.push([wx1, wy1]);
      }
      return { aligned: coords.length, coords };
    }
    function redraw() {
      if (!ctx) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      cssW = Math.max(220, canvas.clientWidth || container.clientWidth || 480);
      cssH = Math.max(160, canvas.clientHeight || container.clientHeight - 38 || 260);
      canvas.width = Math.round(cssW * dpr);
      canvas.height = Math.round(cssH * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = isDark ? "#0f172a" : "#f8fafc";
      ctx.fillRect(0, 0, cssW, cssH);
      const [wxMin, wyMax] = screenToWorld(0, 0);
      const [wxMax, wyMin] = screenToWorld(cssW, cssH);
      const step = 5;
      ctx.lineWidth = 1;
      ctx.strokeStyle = isDark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";
      ctx.beginPath();
      for (let x = Math.floor(wxMin / step) * step; x <= wxMax; x += step) {
        const [sx] = worldToScreen(x, 0);
        ctx.moveTo(sx, 0);
        ctx.lineTo(sx, cssH);
      }
      for (let y = Math.floor(wyMin / step) * step; y <= wyMax; y += step) {
        const [, sy] = worldToScreen(0, y);
        ctx.moveTo(0, sy);
        ctx.lineTo(cssW, sy);
      }
      ctx.stroke();
      let totalAligned = 0;
      const alignedRings = [];
      boards.forEach((b, idx) => {
        const g = getBoardGeom(b);
        const dx = idx === 0 ? 0 : Number(b.mate && b.mate.dx_mm || 0);
        const dy = idx === 0 ? 0 : Number(b.mate && b.mate.dy_mm || 0);
        const rotDeg = idx === 0 ? 0 : Number(b.mate && b.mate.rot_z_deg || 0);
        const color = LAYER_COLORS[idx % LAYER_COLORS.length];
        const [scx, scy] = worldToScreen(g.cx + dx, g.cy + dy);
        ctx.save();
        ctx.translate(scx, scy);
        ctx.rotate(-rotDeg * Math.PI / 180);
        const rw = g.w * viewScale;
        const rh = g.h * viewScale;
        ctx.fillStyle = idx === 0 ? isDark ? "rgba(16,185,129,0.12)" : "rgba(16,185,129,0.10)" : `${color}22`;
        ctx.strokeStyle = color;
        ctx.lineWidth = idx === selectedIdx ? 2.4 : 1.6;
        if (idx === 0) ctx.setLineDash([6, 4]);
        ctx.fillRect(-rw * 0.5, -rh * 0.5, rw, rh);
        ctx.strokeRect(-rw * 0.5, -rh * 0.5, rw, rh);
        ctx.setLineDash([]);
        ctx.strokeStyle = `${color}88`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(-6, 0);
        ctx.lineTo(6, 0);
        ctx.moveTo(0, -6);
        ctx.lineTo(0, 6);
        ctx.stroke();
        ctx.fillStyle = isDark ? "#e2e8f0" : "#0f172a";
        ctx.font = "600 11px system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(
          `${idx === 0 ? "\u57FA\u51C6" : "L" + (idx + 1)}: ${b.label || b.board_id}`,
          0,
          idx === 0 ? -rh * 0.5 + 14 : rh * 0.5 - 8
        );
        ctx.restore();
        for (const h of g.holes) {
          const [hx, hy] = holeWorldXY(h, g, dx, dy, rotDeg);
          const [sx, sy] = worldToScreen(hx, hy);
          const radPx = Math.max(3, Number(h.diameter_mm || 3) * 0.5 * viewScale);
          ctx.beginPath();
          ctx.arc(sx, sy, radPx, 0, Math.PI * 2);
          ctx.fillStyle = isDark ? "#0f172a" : "#ffffff";
          ctx.fill();
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
        if (idx > 0) {
          const res = countAlignedHoles(idx);
          totalAligned += res.aligned;
          alignedRings.push(...res.coords);
        }
      });
      for (const [hx, hy] of alignedRings) {
        const [sx, sy] = worldToScreen(hx, hy);
        ctx.beginPath();
        ctx.arc(sx, sy, 9, 0, Math.PI * 2);
        ctx.strokeStyle = "#10b981";
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      if (selectedIdx > 0 && boards[selectedIdx]) {
        const b = boards[selectedIdx];
        const dx = Number(b.mate && b.mate.dx_mm || 0).toFixed(1);
        const dy = Number(b.mate && b.mate.dy_mm || 0).toFixed(1);
        hud.textContent = `L${selectedIdx + 1} \u504F\u79FB \u0394X=${dx}mm, \u0394Y=${dy}mm \xB7 \u5DF2\u5BF9\u9F50 ${totalAligned} \u7EC4\u5B89\u88C5\u5B54`;
      } else if (boards.length > 1) {
        hud.textContent = `\u5DF2\u5BF9\u9F50 ${totalAligned} \u7EC4\u5B89\u88C5\u5B54 \xB7 \u62D6\u52A8\u4EFB\u610F\u4E0A\u5C42\u677F\u8C03\u6574\u4F4D\u7F6E`;
      }
    }
    function hitTestBoard(sx, sy) {
      const [wx, wy] = screenToWorld(sx, sy);
      for (let idx = boards.length - 1; idx >= 1; idx -= 1) {
        const b = boards[idx];
        const g = getBoardGeom(b);
        const dx = Number(b.mate && b.mate.dx_mm || 0);
        const dy = Number(b.mate && b.mate.dy_mm || 0);
        if (wx >= g.bx0 + dx && wx <= g.bx1 + dx && wy >= g.by0 + dy && wy <= g.by1 + dy) {
          return idx;
        }
      }
      return -1;
    }
    function onPointerDown(ev) {
      const rect = canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left;
      const sy = ev.clientY - rect.top;
      const hit = hitTestBoard(sx, sy);
      if (hit >= 1) {
        selectedIdx = hit;
        draggingIdx = hit;
        const [wx, wy] = screenToWorld(sx, sy);
        dragStartWorldX = wx;
        dragStartWorldY = wy;
        const m = boards[hit].mate || {};
        dragBaseDx = Number(m.dx_mm || 0);
        dragBaseDy = Number(m.dy_mm || 0);
        canvas.setPointerCapture(ev.pointerId);
        canvas.style.cursor = "grabbing";
        redraw();
      }
    }
    function onPointerMove(ev) {
      const rect = canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left;
      const sy = ev.clientY - rect.top;
      if (draggingIdx < 1) {
        canvas.style.cursor = hitTestBoard(sx, sy) >= 1 ? "grab" : "default";
        return;
      }
      const [wx, wy] = screenToWorld(sx, sy);
      const snap = ev.shiftKey ? 0.1 : 0.5;
      const nextDx = Number(snapValue(dragBaseDx + (wx - dragStartWorldX), snap).toFixed(2));
      const nextDy = Number(snapValue(dragBaseDy + (wy - dragStartWorldY), snap).toFixed(2));
      const b = boards[draggingIdx];
      if (!b.mate) b.mate = {};
      b.mate.dx_mm = nextDx;
      b.mate.dy_mm = nextDy;
      b.mate.kind = "offset_from_anchor";
      options.onPoseChange(draggingIdx, nextDx, nextDy);
      redraw();
    }
    function onPointerUp(ev) {
      if (draggingIdx >= 1) {
        try {
          canvas.releasePointerCapture(ev.pointerId);
        } catch {
        }
        draggingIdx = -1;
        canvas.style.cursor = "grab";
        redraw();
      }
    }
    btnReset.addEventListener("click", () => {
      const idx = selectedIdx >= 1 ? selectedIdx : boards.length > 1 ? 1 : -1;
      if (idx < 1) return;
      if (!boards[idx].mate) boards[idx].mate = {};
      boards[idx].mate.dx_mm = 0;
      boards[idx].mate.dy_mm = 0;
      options.onPoseChange(idx, 0, 0);
      fitView();
      redraw();
    });
    btnFit.addEventListener("click", () => {
      fitView();
      redraw();
    });
    canvas.addEventListener("pointerdown", onPointerDown);
    canvas.addEventListener("pointermove", onPointerMove);
    canvas.addEventListener("pointerup", onPointerUp);
    canvas.addEventListener("pointercancel", onPointerUp);
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
      fitView();
      redraw();
    }) : null;
    if (ro) ro.observe(wrap);
    fitView();
    redraw();
    return {
      redraw,
      dispose: () => {
        if (ro) ro.disconnect();
        canvas.removeEventListener("pointerdown", onPointerDown);
        canvas.removeEventListener("pointermove", onPointerMove);
        canvas.removeEventListener("pointerup", onPointerUp);
        canvas.removeEventListener("pointercancel", onPointerUp);
      }
    };
  }

  // src/panel/app_runtime.js
  function bootJigCraftPanel() {
    let activeJobId = null;
    let activeJobEs = null;
    let activeJobPoll = null;
    let activeJobTimer = null;
    let activeJobStartMs = 0;
    function showUpgradeBanner(msg) {
      const ban = $("versionUpgradeBanner");
      const txt = $("versionUpgradeText");
      if (txt) txt.textContent = msg;
      if (ban) ban.hidden = false;
    }
    window.state = {
      activeTab: "shell",
      groupLastTab: { enclosure: "shell", inspect: "audit", tools: "ai-mesh" },
      auditFilter: "all",
      auditIssues: [],
      jigView: "svg",
      jigAssets: { svg: "", cad: "" },
      jigViewerBundle: null,
      panelAssets: { svg: "" },
      shellView: "3d",
      shellAssets: { preview: "", draft: "" },
      shellViewerBundle: null,
      aiView: "3d",
      aiAssets: { preview: "", draft: "" },
      aiViewerBundle: null,
      aiUploadMeshB64: "",
      aiUploadMeshName: "",
      aiUploadImgB64: "",
      aiUploadImgName: "",
      dxfView: "cad",
      dxfAssets: { cad: "" },
      dxfViewerBundle: null,
      dxfUploadB64: "",
      dxfUploadName: "",
      dxfApplyArgs: null,
      aiMode: "mesh",
      cgAttempts: [],
      cgSelectedIdx: -1,
      cgCodeView: "diff",
      lastOutputDir: "",
      lastCarrierPcbUuid: "",
      lastCarrierStem: "",
      standaloneSnapshot: null,
      lightboxZoomActual: false,
      obj3DCache: new Obj3DLruCache(8),
      last3DModelStatus: null
    };
    const state = window.state;
    const activeViewers = /* @__PURE__ */ new Map();
    const viewerMeshCache = /* @__PURE__ */ new Map();
    let lightboxViewerHandle = null;
    let viewer3dLoadingPromise = null;
    const $ = (id) => document.getElementById(id);
    function setStatus(msg, tone = "") {
      const el = $("statusMsg");
      el.textContent = msg;
      el.className = "status-msg" + (tone ? " " + tone : "");
    }
    function getEda() {
      return window.eda || window.parent && window.parent.eda || null;
    }
    function applyTheme(theme) {
      document.documentElement.setAttribute("data-theme", theme);
      const icon = $("themeIcon");
      if (theme === "dark") {
        icon.innerHTML = '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>';
      } else {
        icon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
      }
      try {
        localStorage.setItem("jigcraft_theme", theme);
      } catch {
      }
      activeViewers.forEach((entry) => {
        if (entry && entry.ctrl && typeof entry.ctrl.setTheme === "function") {
          entry.ctrl.setTheme(theme === "dark" ? "dark" : "light");
        }
      });
      if (lightboxViewerHandle && typeof lightboxViewerHandle.setTheme === "function") {
        lightboxViewerHandle.setTheme(theme === "dark" ? "dark" : "light");
      }
    }
    function initTheme() {
      let saved = "light";
      try {
        saved = localStorage.getItem("jigcraft_theme") || "light";
      } catch {
      }
      applyTheme(saved === "dark" ? "dark" : "light");
    }
    function updateTelemetry(board) {
      if (!board) return;
      $("telProject").innerHTML = `<strong>${escapeHtml(board.project_name || "dut_pcb")}</strong>`;
      $("telSize").textContent = `${Number(board.width_mm || 0).toFixed(1)} \xD7 ${Number(board.height_mm || 0).toFixed(1)} mm`;
      $("telCounts").textContent = `${board.component_count || 0} \u5668\u4EF6 \xB7 ${board.pad_count || 0} \u710A\u76D8 \xB7 ${board.net_count || 0} \u7F51\u7EDC`;
      $("kpiAuditHoles").textContent = String(board.mounting_hole_count ?? "--");
    }
    function escapeHtml(str) {
      return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }
    function setDeliverables(outputDir, files) {
      state.lastOutputDir = outputDir || "";
      const bar = $("deliverablesBar");
      const wrap = $("filePills");
      wrap.innerHTML = "";
      if (!outputDir && (!files || files.length === 0)) {
        bar.hidden = true;
        return;
      }
      bar.hidden = false;
      for (const f of (files || []).slice(0, 14)) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "file-pill mono";
        btn.title = f.path;
        btn.innerHTML = `<span>${escapeHtml(f.name)}</span><span class="size">${Number(f.size_kb || 0).toFixed(1)}KB</span>`;
        btn.addEventListener("click", () => copyText(f.path, `\u5DF2\u590D\u5236\u6587\u4EF6\u8DEF\u5F84: ${f.name}`));
        wrap.appendChild(btn);
      }
    }
    async function copyText(text, okMsg) {
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        setStatus(okMsg, "ok");
      } catch {
        const ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
        setStatus(okMsg, "ok");
      }
    }
    async function requestBridge(path, method = "GET", bodyObj = null) {
      const api = getEda();
      const url = `${getBridgeBase()}${path}`;
      const baseHeaders = { "X-JigCraft-Ext-Version": EXT_VERSION };
      let resp;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === "function") {
        if (method === "GET") {
          resp = await api.sys_ClientUrl.request(url, "GET", void 0, { headers: baseHeaders });
        } else {
          resp = await api.sys_ClientUrl.request(url, "POST", JSON.stringify(bodyObj || {}), {
            headers: { ...baseHeaders, "Content-Type": "application/json" }
          });
        }
      } else {
        const opts = { method, headers: { ...baseHeaders } };
        if (bodyObj !== null) {
          opts.headers["Content-Type"] = "application/json";
          opts.body = JSON.stringify(bodyObj);
        }
        resp = await fetch(url, opts);
      }
      const data = JSON.parse(await resp.text());
      if (resp.status === 426 || data.code === "UPGRADE_REQUIRED") {
        const msg = data.message || `\u6269\u5C55\u7248\u672C (v${EXT_VERSION}) \u8FC7\u65E7\uFF0C\u8BF7\u66F4\u65B0\u6216\u91CD\u65B0\u5BFC\u5165\u6700\u65B0 .eext \u6269\u5C55\u5305\u3002`;
        showUpgradeBanner(msg);
        throw new Error(msg);
      }
      if (!resp.ok || data.error) {
        throw new Error(data.error || `HTTP ${resp.status}`);
      }
      return data;
    }
    let bridgeReconnectTimer = null;
    let bridgePollInFlight = false;
    let bridgeSeenOffline = false;
    const BRIDGE_RECONNECT_INTERVAL_MS = 4e3;
    function stopOfflineHandshakePoll() {
      if (bridgeReconnectTimer) {
        clearInterval(bridgeReconnectTimer);
        bridgeReconnectTimer = null;
      }
    }
    function scheduleOfflineHandshakePoll() {
      if (bridgeReconnectTimer) return;
      bridgeReconnectTimer = setInterval(async () => {
        if (document.hidden || bridgePollInFlight) return;
        bridgePollInFlight = true;
        try {
          const online = await checkBridge();
          if (online && bridgeSeenOffline) {
            bridgeSeenOffline = false;
            try {
              await refreshTelemetry();
            } catch {
            }
          }
        } finally {
          bridgePollInFlight = false;
        }
      }, BRIDGE_RECONNECT_INTERVAL_MS);
    }
    async function checkBridge() {
      const dot = $("bridgeDot");
      const label = $("bridgeLabel");
      const offlineBanner = $("bridgeOfflineBanner");
      try {
        const h = await requestBridge("/health", "GET");
        dot.className = "dot online";
        label.textContent = `\u6865\u63A5\u5728\u7EBF v${h.version || "?"}`;
        if (offlineBanner) offlineBanner.hidden = true;
        stopOfflineHandshakePoll();
        try {
          const meta = await requestBridge("/ui/meta", "GET");
          if (meta && meta.min_extension_version && isVersionOlder(EXT_VERSION, meta.min_extension_version)) {
            showUpgradeBanner(`\u5F53\u524D\u9762\u677F\u7248\u672C v${EXT_VERSION} \u4F4E\u4E8E\u6865\u63A5\u6700\u4F4E\u8981\u6C42 v${meta.min_extension_version}\uFF08\u6865\u63A5 v${meta.bridge_version || h.version}\uFF09\uFF0C\u8BF7\u91CD\u65B0\u5BFC\u5165\u6700\u65B0 .eext\u3002`);
          }
        } catch {
        }
        return true;
      } catch {
        dot.className = "dot offline";
        label.textContent = "\u6865\u63A5\u672A\u8FDE\u63A5";
        if (offlineBanner) offlineBanner.hidden = false;
        bridgeSeenOffline = true;
        scheduleOfflineHandshakePoll();
        return false;
      }
    }
    function stopActiveJobWatch() {
      if (activeJobEs) {
        try {
          activeJobEs.close();
        } catch {
        }
        activeJobEs = null;
      }
      if (activeJobPoll) {
        clearInterval(activeJobPoll);
        activeJobPoll = null;
      }
      if (activeJobTimer) {
        clearInterval(activeJobTimer);
        activeJobTimer = null;
      }
    }
    function updateJobBar(pct, stageText) {
      const wrap = $("jobProgressBarWrap");
      const bar = $("jobProgressBar");
      const st = $("jobStageText");
      if (wrap) wrap.hidden = false;
      if (bar) {
        if (pct == null || pct <= 0) {
          bar.removeAttribute("value");
        } else {
          bar.value = Math.min(100, Math.max(0, Number(pct)));
        }
      }
      if (st) st.textContent = stageText || "\u6267\u884C\u4E2D\u2026";
    }
    async function runAsyncJob(kind, payload, onComplete) {
      stopActiveJobWatch();
      const submitted = await requestBridge("/api/jobs", "POST", { kind, ...payload });
      activeJobId = submitted && submitted.job && submitted.job.job_id || submitted && submitted.job_id || null;
      if (!activeJobId) {
        updateJobBar(100, "\u63D0\u4EA4\u5931\u8D25");
        setStatus("\u4EFB\u52A1\u63D0\u4EA4\u5931\u8D25\uFF1A\u672A\u8FD4\u56DE\u6709\u6548\u7684 job_id", "err");
        throw new Error("\u4EFB\u52A1\u63D0\u4EA4\u5931\u8D25\uFF1A\u672A\u8FD4\u56DE\u6709\u6548\u7684 job_id");
      }
      activeJobStartMs = Date.now();
      updateJobBar(5, "\u4EFB\u52A1\u5DF2\u63D0\u4EA4\uFF0C\u6B63\u5728\u6392\u961F\u2026");
      activeJobTimer = setInterval(() => {
        const el = $("jobElapsedText");
        if (el) el.textContent = `${((Date.now() - activeJobStartMs) / 1e3).toFixed(1)}s`;
      }, 250);
      return await new Promise((resolve) => {
        let settled = false;
        const finish = (val) => {
          if (settled) return;
          settled = true;
          resolve(val);
        };
        const handleTerminal = async (job) => {
          stopActiveJobWatch();
          activeJobId = null;
          if (job.status === "cancelled") {
            updateJobBar(0, "\u4EFB\u52A1\u5DF2\u4E2D\u6B62");
            setStatus("\u540E\u53F0\u4EFB\u52A1\u5DF2\u4E2D\u6B62", "warn");
            setTimeout(() => {
              if (!activeJobId && $("jobProgressBarWrap")) $("jobProgressBarWrap").hidden = true;
            }, 1200);
            finish(null);
            return;
          }
          if (job.status === "failed") {
            updateJobBar(100, "\u4EFB\u52A1\u5931\u8D25");
            setStatus(`\u4EFB\u52A1\u5931\u8D25: ${job.error || job.message || "\u672A\u77E5\u9519\u8BEF"}`, "err");
            setTimeout(() => {
              if (!activeJobId && $("jobProgressBarWrap")) $("jobProgressBarWrap").hidden = true;
            }, 1800);
            finish(null);
            return;
          }
          updateJobBar(100, "\u5DF2\u5B8C\u6210");
          setTimeout(() => {
            if (!activeJobId && $("jobProgressBarWrap")) $("jobProgressBarWrap").hidden = true;
          }, 1200);
          let fullJob = job;
          if (!fullJob.result) {
            try {
              const fetched = await requestBridge(`/api/jobs/${job.job_id}`, "GET");
              fullJob = fetched.job || job;
            } catch {
            }
          }
          const resultPayload = fullJob.result || fullJob;
          try {
            if (onComplete) onComplete(resultPayload, fullJob);
          } catch (cbErr) {
            setStatus(`\u7ED3\u679C\u6E32\u67D3\u5931\u8D25: ${cbErr && cbErr.message ? cbErr.message : String(cbErr)}`, "err");
          }
          finish(resultPayload);
        };
        const startPolling = () => {
          if (activeJobPoll) return;
          activeJobPoll = setInterval(async () => {
            if (!activeJobId) {
              stopActiveJobWatch();
              finish(null);
              return;
            }
            try {
              const resp = await requestBridge(`/api/jobs/${activeJobId}`, "GET");
              const j = resp.job;
              if (!j) return;
              updateJobBar(j.progress_pct, j.message || j.stage);
              if (["completed", "failed", "cancelled"].includes(j.status)) {
                await handleTerminal(j);
              }
            } catch {
            }
          }, 800);
        };
        if (typeof EventSource === "function") {
          try {
            const es = new EventSource(`${getBridgeBase()}/api/jobs/${activeJobId}/events`);
            activeJobEs = es;
            es.addEventListener("progress", (ev) => {
              try {
                const j = JSON.parse(ev.data);
                updateJobBar(j.progress_pct, j.message || j.stage);
              } catch {
              }
            });
            es.addEventListener("done", async (ev) => {
              try {
                const j = JSON.parse(ev.data);
                await handleTerminal(j);
              } catch {
                startPolling();
              }
            });
            es.onerror = () => {
              try {
                es.close();
              } catch {
              }
              activeJobEs = null;
              startPolling();
            };
          } catch {
            startPolling();
          }
        } else {
          startPolling();
        }
      });
    }
    async function collectSnapshot(opts = {}) {
      const api = getEda();
      if (!api) {
        if (state.standaloneSnapshot) {
          return state.standaloneSnapshot;
        }
        throw new Error("\u5F53\u524D\u4E3A\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\uFF0C\u8BF7\u70B9\u51FB\u9876\u90E8\u300C\u8F7D\u5165\u6F14\u793A\u677F\u300D\u6216\u300C\u5BFC\u5165\u5FEB\u7167\u300D\uFF0C\u6216\u5728\u5609\u7ACB\u521BEDA\u4E13\u4E1A\u7248\u5185\u6253\u5F00\u9762\u677F");
      }
      const projInfo = await api.dmt_Project.getCurrentProjectInfo();
      if (!projInfo) {
        throw new Error("\u8BF7\u5148\u6253\u5F00\u4E00\u4E2A\u5305\u542B PCB \u6587\u6863\u7684\u5DE5\u7A0B");
      }
      const allPolylines = await api.pcb_PrimitivePolyline.getAll();
      const outlines = [];
      for (const line of allPolylines || []) {
        if (Number(line.getState_Layer()) !== 11) continue;
        const poly = line.getState_Polygon();
        if (poly && typeof poly.getSource === "function") outlines.push(poly.getSource());
      }
      const rawComps = await api.pcb_PrimitiveComponent.getAll();
      const components = [];
      const pads = [];
      const seenPadIds = /* @__PURE__ */ new Set();
      const MECH_KEYS = [
        "3D Model Title",
        "3D Model Transform",
        "Supplier Footprint",
        "Supplier Part",
        "Z-Height of the Board",
        "Height",
        "Component Height",
        "Body Height",
        "Package Height",
        "Length of Mating Pin",
        "Insulation Height",
        "Length of End Connection Pin",
        "Mounting Type",
        "Center Height",
        "Length"
      ];
      const pickOther = (rawOther) => {
        const picked = {};
        if (rawOther && typeof rawOther === "object") {
          for (const k of MECH_KEYS) {
            if (rawOther[k] !== void 0 && rawOther[k] !== null && String(rawOther[k]).trim() !== "") {
              picked[k] = String(rawOther[k]);
            }
          }
        }
        return picked;
      };
      for (const comp of rawComps || []) {
        const cid = comp.getState_PrimitiveId();
        const designator = comp.getState_Designator() || "";
        const fpVal = comp.getState_Footprint();
        const fpName = typeof fpVal === "string" ? fpVal : fpVal && (fpVal.name || fpVal.title || fpVal.uuid) || "";
        const model3D = comp.getState_Model3D ? comp.getState_Model3D() : null;
        const model3DTitle = model3D && typeof model3D === "object" && model3D.name ? String(model3D.name) : "";
        let otherProperty = {};
        try {
          if (comp.getState_OtherProperty) {
            otherProperty = pickOther(comp.getState_OtherProperty());
          }
        } catch {
        }
        components.push({
          primitiveId: cid,
          designator,
          name: comp.getState_Name() || "",
          footprint: String(fpName || ""),
          layer: Number(comp.getState_Layer()),
          x: comp.getState_X(),
          y: comp.getState_Y(),
          rotation: comp.getState_Rotation(),
          model3D: Boolean(model3D),
          model3DTitle,
          otherProperty,
          supplierId: comp.getState_SupplierId() || ""
        });
        const pins = await api.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid);
        for (const p of pins || []) {
          const pid = p.getState_PrimitiveId();
          if (seenPadIds.has(pid)) continue;
          seenPadIds.add(pid);
          pads.push({
            primitiveId: pid,
            componentId: cid,
            designator,
            padNumber: p.getState_PadNumber(),
            net: p.getState_Net() || "",
            layer: Number(p.getState_Layer()),
            x: p.getState_X(),
            y: p.getState_Y(),
            rotation: p.getState_Rotation(),
            pad: p.getState_Pad(),
            hole: p.getState_Hole(),
            metallization: Boolean(p.getState_Metallization()),
            padType: Number(p.getState_PadType())
          });
        }
      }
      const standalonePads = api.pcb_PrimitivePad ? await api.pcb_PrimitivePad.getAll() : [];
      for (const p of standalonePads || []) {
        const pid = p.getState_PrimitiveId();
        if (seenPadIds.has(pid)) continue;
        seenPadIds.add(pid);
        pads.push({
          primitiveId: pid,
          componentId: "",
          designator: "",
          padNumber: p.getState_PadNumber(),
          net: p.getState_Net() || "",
          layer: Number(p.getState_Layer()),
          x: p.getState_X(),
          y: p.getState_Y(),
          rotation: p.getState_Rotation(),
          pad: p.getState_Pad(),
          hole: p.getState_Hole(),
          metallization: Boolean(p.getState_Metallization()),
          padType: Number(p.getState_PadType())
        });
      }
      const rawVias = await api.pcb_PrimitiveVia.getAll();
      const vias = (rawVias || []).map((v) => ({
        primitiveId: v.getState_PrimitiveId(),
        net: v.getState_Net() || "",
        x: v.getState_X(),
        y: v.getState_Y(),
        diameter: v.getState_Diameter(),
        holeDiameter: v.getState_HoleDiameter(),
        tentedBottom: true
      }));
      let pcbUuid = null;
      try {
        if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === "function") {
          const pcbInfo = await api.dmt_Pcb.getCurrentPcbInfo();
          if (pcbInfo && pcbInfo.uuid) pcbUuid = pcbInfo.uuid;
        }
      } catch {
      }
      if (api.lib_Device && typeof api.lib_Device.getByLcscIds === "function") {
        try {
          const needIds = Array.from(new Set(
            components.filter((c) => c.supplierId && !(c.otherProperty && (c.otherProperty["Z-Height of the Board"] || c.otherProperty["Height"] || c.otherProperty["Length of Mating Pin"] || c.otherProperty["3D Model Title"]))).map((c) => c.supplierId)
          ));
          for (let i = 0; i < needIds.length; i += 20) {
            const batch = needIds.slice(i, i + 20);
            const devs = await api.lib_Device.getByLcscIds(batch);
            if (!Array.isArray(devs)) continue;
            const byId = /* @__PURE__ */ new Map();
            for (const d of devs) {
              const op = d && d.otherProperty || {};
              const sp = String(op["Supplier Part"] || "").trim();
              if (sp) byId.set(sp, d);
            }
            for (const c of components) {
              const d = byId.get(c.supplierId);
              if (!d) continue;
              if (!c.model3DTitle && d.model3DName) c.model3DTitle = String(d.model3DName);
              c.otherProperty = Object.assign({}, pickOther(d.otherProperty), c.otherProperty || {});
            }
          }
        } catch {
        }
      }
      let obj3DText = "";
      let obj3DZipBase64 = "";
      const real3dEl = $("chkReal3dModels");
      const real3dPref = real3dEl ? Boolean(real3dEl.checked) : true;
      const want3D = Boolean(opts && (opts.include3DObj === true || opts.include3DObj === "auto" && real3dPref));
      const forceRefresh3D = Boolean(opts && opts.forceRefresh3D);
      const cacheKey3D = `${projInfo.uuid || ""}:${pcbUuid || ""}`;
      const cached3D = want3D && !forceRefresh3D && state.obj3DCache ? state.obj3DCache.get(cacheKey3D) : null;
      if (cached3D) {
        obj3DText = cached3D.obj3DText || "";
        obj3DZipBase64 = cached3D.obj3DZipBase64 || "";
        update3DModelStatus({
          mode: "cached_3d",
          label: `3D\u7F13\u5B58 ${formatBytesCompact(cached3D.bytes)}`,
          reason: `\u5DF2\u590D\u7528\u591A\u677F LRU \u7F13\u5B58\uFF08${state.obj3DCache.size}/8 \u5757\u677F\uFF09\uFF0C\u5982\u9700\u91CD\u65B0\u5BFC\u51FA\u8BF7\u70B9\u51FB\u300C\u540C\u6B65 3D \u5B9E\u6D4B\u5C42\u9AD8\u300D`,
          bytes: cached3D.bytes
        });
      } else if (!want3D) {
        update3DModelStatus({
          mode: "fallback_disabled",
          label: "\u5206\u8272\u5305\u7EDC\uFF08\u672A\u542F\u7528 3D\uFF09",
          reason: real3dPref ? "\u5F53\u524D\u64CD\u4F5C\u672A\u8BF7\u6C42\u5BFC\u51FA\u771F\u5B9E 3D \u6A21\u578B\uFF0C\u4F7F\u7528\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002" : "\u5DF2\u5173\u95ED\u300C\u771F\u5B9E 3D \u5668\u4EF6\u300D\u5F00\u5173\uFF0C\u4F7F\u7528\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002"
        });
      } else if (!api.pcb_ManufactureData || typeof api.pcb_ManufactureData.get3DFile !== "function") {
        update3DModelStatus({
          mode: "fallback_no_api",
          label: "\u5206\u8272\u5305\u7EDC\uFF08\u65E0 3D \u63A5\u53E3\uFF09",
          reason: "\u5F53\u524D\u5609\u7ACB\u521BEDA\u73AF\u5883\u672A\u63D0\u4F9B pcb_ManufactureData.get3DFile\uFF0C\u5DF2\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002"
        });
      } else {
        try {
          setStatus("\u6B63\u5728\u5BFC\u51FA 3D OBJ+MTL \u771F\u5B9E\u5668\u4EF6\u6A21\u578B...");
          const objFile = await api.pcb_ManufactureData.get3DFile("jigcraft_3d", "obj", ["Component Model"], "Parts", true);
          if (objFile) {
            const ab = await objFile.arrayBuffer();
            const u8 = new Uint8Array(ab);
            if (u8.length <= 18 * 1024 * 1024) {
              if (u8.length >= 2 && u8[0] === 80 && u8[1] === 75) {
                let bin = "";
                const chunk = 32768;
                for (let i = 0; i < u8.length; i += chunk) {
                  bin += String.fromCharCode.apply(null, u8.subarray(i, i + chunk));
                }
                obj3DZipBase64 = btoa(bin);
              } else {
                obj3DText = new TextDecoder().decode(u8);
              }
              if (obj3DText || obj3DZipBase64) {
                state.obj3DCache.set(cacheKey3D, { obj3DText, obj3DZipBase64, bytes: u8.length });
                update3DModelStatus({
                  mode: "real_3d",
                  label: `\u771F\u5B9E 3D ${formatBytesCompact(u8.length)}`,
                  reason: `\u5DF2\u5BFC\u51FA\u5E76\u7F13\u5B58\u5F53\u524D\u677F\u771F\u5B9E 3D \u6A21\u578B\uFF08${state.obj3DCache.size}/8 \u5757\u677F\uFF09\u3002`,
                  bytes: u8.length
                });
              } else {
                update3DModelStatus({
                  mode: "fallback_empty",
                  label: "\u5206\u8272\u5305\u7EDC\uFF08\u7A7A 3D \u6587\u4EF6\uFF09",
                  reason: "\u5BFC\u51FA\u7684 3D \u6587\u4EF6\u5185\u5BB9\u4E3A\u7A7A\uFF0C\u5DF2\u81EA\u52A8\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002"
                });
                setStatus("\u5BFC\u51FA\u7684 3D \u6A21\u578B\u4E3A\u7A7A\uFF0C\u5DF2\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002", "warn");
              }
            } else {
              update3DModelStatus({
                mode: "fallback_oversize",
                label: `\u5206\u8272\u5305\u7EDC\uFF08${formatBytesCompact(u8.length)} \u8D85\u9650\uFF09`,
                reason: `\u771F\u5B9E 3D \u6A21\u578B ${formatBytesCompact(u8.length)} \u8D85\u8FC7 18 MB \u4E0A\u9650\uFF0C\u5DF2\u81EA\u52A8\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002`,
                bytes: u8.length
              });
              setStatus(`\u771F\u5B9E 3D \u6A21\u578B\u8D85\u8FC7 18MB \u4E0A\u9650\uFF08${formatBytesCompact(u8.length)}\uFF09\uFF0C\u5DF2\u81EA\u52A8\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002`, "warn");
            }
          } else {
            update3DModelStatus({
              mode: "fallback_empty",
              label: "\u5206\u8272\u5305\u7EDC\uFF08\u65E0\u6A21\u578B\u6570\u636E\uFF09",
              reason: "\u5609\u7ACB\u521BEDA\u672A\u8FD4\u56DE 3D \u6A21\u578B\u6587\u4EF6\uFF0C\u5DF2\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002"
            });
            setStatus("\u672A\u83B7\u53D6\u5230\u771F\u5B9E 3D \u6A21\u578B\u6587\u4EF6\uFF0C\u5DF2\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002", "warn");
          }
        } catch (err) {
          const msg = err && err.message ? String(err.message) : String(err || "\u672A\u77E5\u9519\u8BEF");
          update3DModelStatus({
            mode: "fallback_error",
            label: "\u5206\u8272\u5305\u7EDC\uFF08\u5BFC\u51FA\u5931\u8D25\uFF09",
            reason: `\u5BFC\u51FA\u771F\u5B9E 3D \u6A21\u578B\u5931\u8D25\uFF1A${msg}\uFF0C\u5DF2\u81EA\u52A8\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002`
          });
          setStatus(`\u771F\u5B9E 3D \u6A21\u578B\u5BFC\u51FA\u5931\u8D25\uFF08${msg.slice(0, 80)}\uFF09\uFF0C\u5DF2\u56DE\u9000\u4E3A\u5206\u8272\u5668\u4EF6\u5305\u7EDC\u3002`, "warn");
        }
      }
      return {
        schemaVersion: "1.0.0",
        sourceExtension: `eprj3-jigcraft-companion@${EXT_VERSION}`,
        projectName: projInfo.friendlyName || projInfo.name || "dut_pcb",
        projectUuid: projInfo.uuid,
        pcbUuid,
        outlines,
        components,
        pads,
        vias,
        ...obj3DText ? { obj3DText } : {},
        ...obj3DZipBase64 ? { obj3DZipBase64 } : {},
        warnings: []
      };
    }
    function savePrefs(patch = {}) {
      try {
        const cur = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
        const next = { ...cur, ...patch };
        localStorage.setItem(PREFS_KEY, JSON.stringify(next));
      } catch {
      }
    }
    function restorePrefs() {
      try {
        const prefs = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
        const fields = [
          "shellStyle",
          "shellFastener",
          "shellWall",
          "shellClearance",
          "mbStyle",
          "mbFastener",
          "mbMargin",
          "jigProbeType",
          "aiFastener",
          "aiWall"
        ];
        for (const id of fields) {
          const el = $(id);
          if (el && prefs[id] != null && prefs[id] !== "") {
            el.value = String(prefs[id]);
          }
          if (el) {
            el.addEventListener("change", () => savePrefs({ [id]: el.value }));
          }
        }
        const real3dChk = $("chkReal3dModels");
        if (real3dChk) {
          if (prefs.real3dModels != null) real3dChk.checked = Boolean(prefs.real3dModels);
          real3dChk.addEventListener("change", () => savePrefs({ real3dModels: real3dChk.checked }));
        }
        if (prefs.activeTab && (TAB_GROUP_MAP[prefs.activeTab] || $(`pane-${prefs.activeTab}`))) {
          activateTab(prefs.activeTab || "shell", false);
        } else {
          activateTab("audit", false);
        }
      } catch {
      }
    }
    async function refreshTelemetry() {
      const isStandalone = !getEda();
      const demoBtn = $("btnLoadDemoBoard");
      const presetSel = $("demoPresetSelect");
      const impBtn = $("btnImportSnapshot");
      if (demoBtn) demoBtn.hidden = !isStandalone;
      if (presetSel) presetSel.hidden = !isStandalone;
      if (impBtn) impBtn.hidden = !isStandalone;
      const online = await checkBridge();
      if (!online) return;
      if (isStandalone) {
        if (state.standaloneSnapshot) {
          setStatus("\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\uFF1A\u5DF2\u8F7D\u5165\u677F\u5361\u6570\u636E\uFF0C\u5168\u90E8\u6A21\u5757\u5747\u53EF\u76F4\u63A5\u8FD0\u884C\u3002", "ok");
        } else {
          setStatus("\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\uFF1A\u70B9\u51FB\u9876\u90E8\u300C\u8F7D\u5165\u6F14\u793A\u677F\u300D\u6216\u300C\u5BFC\u5165\u5FEB\u7167\u300D\uFF0C\u5373\u53EF\u4F53\u9A8C\u5168\u90E8\u6A21\u5757\u3002");
        }
        return;
      }
      try {
        const snapshot = await collectSnapshot();
        const data = await requestBridge("/api/inspect", "POST", { snapshot });
        updateTelemetry(data.board);
        setStatus(`\u5DF2\u540C\u6B65\u5DE5\u7A0B\u9065\u6D4B: ${data.project_name}`, "ok");
      } catch (err) {
        setStatus(err && err.message ? err.message : String(err));
      }
    }
    const tabBtns = Array.from(document.querySelectorAll(".rail-tab"));
    const subTabBtns = Array.from(document.querySelectorAll("[data-sub-tab]"));
    const ctxItems = Array.from(document.querySelectorAll("[data-ctx-tab]"));
    function activateTab(tabName, persist = true) {
      const resolved = resolveTabTarget(tabName, state.groupLastTab, state.aiMode);
      const { group, paneName, subKey, nextAiMode } = resolved;
      if (nextAiMode) state.aiMode = nextAiMode;
      state.activeTab = subKey;
      if (!state.groupLastTab) state.groupLastTab = { enclosure: "shell", inspect: "audit", tools: "ai-mesh" };
      state.groupLastTab[group] = subKey;
      const toolsHint = $("toolsMaintHint");
      if (toolsHint) toolsHint.hidden = group !== "tools";
      for (const btn of tabBtns) {
        const active = btn.dataset.group === group;
        btn.setAttribute("aria-selected", String(active));
        btn.tabIndex = active ? 0 : -1;
        if (active) btn.scrollIntoView({ block: "nearest", inline: "center" });
      }
      for (const sb of subTabBtns) {
        const inGroup = sb.dataset.subGroup === group;
        sb.hidden = !inGroup;
        sb.setAttribute("aria-pressed", String(sb.dataset.subTab === subKey));
      }
      for (const el of ctxItems) {
        const match = el.dataset.ctxTab;
        el.hidden = match !== paneName && match !== subKey;
      }
      document.querySelectorAll(".tabpanel").forEach((pane) => {
        pane.hidden = pane.id !== `pane-${paneName}`;
      });
      if (paneName === "ai" && typeof switchAiMode === "function") {
        switchAiMode(state.aiMode, false);
      }
      activeViewers.forEach((entry, stageId) => {
        if (!entry || !entry.ctrl || typeof entry.ctrl.setPaused !== "function") return;
        const stageEl = $(stageId);
        const pane = stageEl ? stageEl.closest(".tabpanel") : null;
        const shouldPause = pane ? pane.id !== `pane-${paneName}` : false;
        entry.ctrl.setPaused(shouldPause);
      });
      if (persist) savePrefs({ activeTab: subKey });
    }
    tabBtns.forEach((btn, idx) => {
      btn.addEventListener("click", () => activateTab(btn.dataset.group || btn.dataset.tab));
      btn.addEventListener("keydown", (e) => {
        if (!["ArrowDown", "ArrowUp", "ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
        e.preventDefault();
        let next = idx;
        if (e.key === "ArrowDown" || e.key === "ArrowRight") next = (idx + 1) % tabBtns.length;
        if (e.key === "ArrowUp" || e.key === "ArrowLeft") next = (idx - 1 + tabBtns.length) % tabBtns.length;
        if (e.key === "Home") next = 0;
        if (e.key === "End") next = tabBtns.length - 1;
        tabBtns[next].focus();
        activateTab(tabBtns[next].dataset.group || tabBtns[next].dataset.tab);
      });
    });
    subTabBtns.forEach((sb) => {
      sb.addEventListener("click", () => activateTab(sb.dataset.subTab));
    });
    async function fetchRemoteText(path) {
      const api = getEda();
      const url = `${getBridgeBase()}${path}`;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === "function") {
        const resp2 = await api.sys_ClientUrl.request(url, "GET");
        if (!resp2.ok) throw new Error(`HTTP ${resp2.status}`);
        return await resp2.text();
      }
      const resp = await fetch(url, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      return await resp.text();
    }
    async function ensureViewer3DLoaded() {
      if (window.JigCraftViewer3D && typeof window.JigCraftViewer3D.createViewer === "function") {
        return window.JigCraftViewer3D;
      }
      if (!viewer3dLoadingPromise) {
        viewer3dLoadingPromise = new Promise((resolve, reject) => {
          const isStandalonePreview = window.location && window.location.origin === getBridgeBase();
          const primarySrc = isStandalonePreview ? `${getBridgeBase()}/ui/viewer3d.js` : "./viewer3d.bundle.js";
          const fallbackSrc = isStandalonePreview ? "./viewer3d.bundle.js" : `${getBridgeBase()}/ui/viewer3d.js`;
          const tryInlineBridge = async () => {
            try {
              const jsCode = await fetchRemoteText("/ui/viewer3d.js");
              if (!jsCode || jsCode.length < 100) {
                throw new Error("\u8FD4\u56DE\u7684 viewer3d.js \u4E3A\u7A7A");
              }
              const inlineScript = document.createElement("script");
              inlineScript.textContent = jsCode;
              document.head.appendChild(inlineScript);
              if (window.JigCraftViewer3D && typeof window.JigCraftViewer3D.createViewer === "function") {
                resolve(window.JigCraftViewer3D);
              } else {
                reject(new Error("\u5185\u8054\u6CE8\u5165 viewer3d.js \u540E\u672A\u6CE8\u518C JigCraftViewer3D"));
              }
            } catch (e) {
              reject(new Error(`\u65E0\u6CD5\u52A0\u8F7D\u672C\u5730 3D \u67E5\u770B\u5668\u811A\u672C (${primarySrc} / ${fallbackSrc} / inline): ${e && e.message ? e.message : String(e)}`));
            }
          };
          const tryLoad = (src, nextStep) => {
            const script = document.createElement("script");
            script.src = src;
            script.async = true;
            script.onload = () => {
              if (window.JigCraftViewer3D && typeof window.JigCraftViewer3D.createViewer === "function") {
                resolve(window.JigCraftViewer3D);
              } else {
                nextStep();
              }
            };
            script.onerror = () => nextStep();
            document.head.appendChild(script);
          };
          tryLoad(primarySrc, () => tryLoad(fallbackSrc, () => {
            void tryInlineBridge();
          }));
        }).catch((err) => {
          viewer3dLoadingPromise = null;
          throw err;
        });
      }
      return viewer3dLoadingPromise;
    }
    function base64ToArrayBuffer(b64) {
      const bin = atob(b64);
      const len = bin.length;
      const bytes = new Uint8Array(len);
      for (let i = 0; i < len; i += 1) bytes[i] = bin.charCodeAt(i);
      return bytes.buffer;
    }
    async function fetchBundleParts(bundle) {
      if (!bundle || !bundle.token || !Array.isArray(bundle.parts)) return [];
      const out = [];
      for (const p of bundle.parts) {
        const cacheKey = `${bundle.token}:${p.key}`;
        let buf = viewerMeshCache.get(cacheKey);
        if (!buf) {
          const data = await requestBridge(`/api/viewer-mesh?token=${encodeURIComponent(bundle.token)}&part=${encodeURIComponent(p.key)}&encoding=base64`, "GET");
          buf = base64ToArrayBuffer(data.b64 || "");
          if (viewerMeshCache.size >= VIEWER_CACHE_LIMIT) {
            const oldestKey = viewerMeshCache.keys().next().value;
            if (oldestKey !== void 0) viewerMeshCache.delete(oldestKey);
          }
          viewerMeshCache.set(cacheKey, buf);
        }
        out.push({
          key: p.key,
          label: p.label,
          color: p.color,
          explodeDir: Number(p.explode_dir || 0),
          opacity: p.opacity != null ? Number(p.opacity) : p.key === "mold_top" ? 0.72 : 1,
          highlight: Boolean(p.highlight || p.key === "clash"),
          format: p.format || "stl",
          defaultVisible: p.default_visible !== false,
          buffer: buf.slice(0)
        });
      }
      return out;
    }
    function disposeStageViewer(stageEl) {
      if (!stageEl || !stageEl.id) return;
      const prev = activeViewers.get(stageEl.id);
      if (prev && prev.ctrl && typeof prev.ctrl.dispose === "function") {
        prev.ctrl.dispose();
      }
      activeViewers.delete(stageEl.id);
    }
    async function mountViewerBundle(stageEl, zoomBtn, bundle, title, fallbackImg, initialViewState = null) {
      if (!stageEl) return null;
      disposeStageViewer(stageEl);
      if (!bundle || !bundle.token || !bundle.parts || bundle.parts.length === 0) {
        stageEl.classList.remove("has-image");
        stageEl.onclick = null;
        if (zoomBtn) zoomBtn.disabled = true;
        stageEl.innerHTML = '<div class="empty"><p>\u5F53\u524D\u7ED3\u679C\u6682\u672A\u5305\u542B 3D \u7F51\u683C\uFF0C\u8BF7\u5148\u751F\u6210 3D \u5939\u5177\u6216\u5916\u58F3\u3002</p></div>';
        return null;
      }
      stageEl.classList.remove("has-image");
      stageEl.onclick = null;
      stageEl.innerHTML = '<div class="skeleton" aria-label="\u6B63\u5728\u52A0\u8F7D 3D \u4EA4\u4E92\u6A21\u578B"></div>';
      try {
        const lib = await ensureViewer3DLoaded();
        if (!lib.isWebGLAvailable()) {
          if (fallbackImg) {
            const reason = "\u5F53\u524D\u6E32\u67D3\u73AF\u5883\u4E0D\u652F\u6301 WebGL\uFF0C\u5DF2\u56DE\u9000\u4E3A\u9759\u6001 2D \u5DE5\u7A0B\u56FE";
            renderStageImage(stageEl, zoomBtn, fallbackImg, title);
            const warnBar = document.createElement("div");
            warnBar.className = "result-banner warn";
            warnBar.style.marginBottom = "6px";
            warnBar.textContent = `3D \u4EA4\u4E92\u56DE\u9000\u4E3A\u9759\u6001 2D \u56FE\uFF1A${reason}`;
            stageEl.insertBefore(warnBar, stageEl.firstChild);
            setStatus(reason, "err");
          } else {
            stageEl.innerHTML = '<div class="empty"><p>\u5F53\u524D\u73AF\u5883\u4E0D\u652F\u6301 WebGL\uFF0C\u65E0\u6CD5\u542F\u52A8 3D \u4EA4\u4E92\u89C6\u53E3\u3002</p></div>';
          }
          return null;
        }
        const loadedParts = await fetchBundleParts(bundle);
        const wrap = document.createElement("div");
        wrap.className = "viewer3d-wrap";
        const host = document.createElement("div");
        host.className = "viewer3d-host";
        const bar = document.createElement("div");
        bar.className = "viewer3d-bar";
        const row1 = document.createElement("div");
        row1.className = "viewer3d-row";
        row1.innerHTML = `
          <div class="seg" role="group" aria-label="\u89C6\u89D2\u9884\u8BBE">
            <button type="button" data-v3d="preset" data-preset="top">\u9876</button>
            <button type="button" data-v3d="preset" data-preset="front">\u524D</button>
            <button type="button" data-v3d="preset" data-preset="right">\u53F3</button>
            <button type="button" data-v3d="preset" data-preset="iso">\u7B49\u8F74</button>
            <button type="button" data-v3d="reset">\u590D\u4F4D</button>
          </div>
          <button type="button" class="btn sm" data-v3d="wire" aria-pressed="false">\u7EBF\u6846</button>
          <button type="button" class="btn sm" data-v3d="measure" aria-pressed="false" title="\u70B9\u51FB\u6A21\u578B\u8868\u9762\u4E24\u70B9\u6D4B\u91CF\u8DDD\u79BB">\u6D4B\u8DDD</button>
          <button type="button" class="btn sm" data-v3d="clearMeasure" hidden>\u6E05\u6D4B\u8DDD</button>
          <label class="viewer3d-ctrl"><span>\u7206\u70B8</span><input type="range" min="0" max="24" step="1" value="0" data-v3d="explode" /><span class="mono" data-v3d="explodeVal">0mm</span></label>
          <label class="viewer3d-ctrl"><span>\u5256\u5207</span><select data-v3d="clipAxis"><option value="none">\u5173\u95ED</option><option value="z">Z \u6C34\u5E73</option><option value="x">X \u7EB5\u5411</option></select><input type="range" min="0" max="100" step="1" value="100" data-v3d="clipPos" disabled /></label>
        `;
        const chipsWrap = document.createElement("div");
        chipsWrap.className = "viewer3d-chips";
        bar.appendChild(row1);
        bar.appendChild(chipsWrap);
        wrap.appendChild(host);
        wrap.appendChild(bar);
        stageEl.innerHTML = "";
        stageEl.appendChild(wrap);
        const hint = document.createElement("span");
        hint.className = "viewer3d-hint";
        hint.textContent = "\u5DE6\u952E\u65CB\u8F6C \xB7 \u6EDA\u8F6E\u7F29\u653E \xB7 \u53F3\u952E\u5E73\u79FB";
        const pickCard = document.createElement("div");
        pickCard.className = "viewer3d-pick-card";
        pickCard.hidden = true;
        const measureHud = document.createElement("div");
        measureHud.className = "viewer3d-measure-hud mono";
        measureHud.hidden = true;
        const clearMeasureBtn = row1.querySelector('[data-v3d="clearMeasure"]');
        const curTheme = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
        const ctrl = lib.createViewer(host, {
          theme: curTheme,
          onPick: (t) => {
            if (!t) {
              pickCard.hidden = true;
              return;
            }
            pickCard.innerHTML = `
              <div class="viewer3d-pick-head">
                <span>${escapeHtml(t.designator || "\u5668\u4EF6")}${t.board_id ? " \xB7 " + escapeHtml(t.board_id) : ""}</span>
                <button type="button" class="btn sm" data-pick-close="1" style="height:20px;padding:0 5px;font-size:10.5px;">\xD7</button>
              </div>
              <div class="viewer3d-pick-meta">${escapeHtml(t.name || "")} ${t.footprint ? "(" + escapeHtml(t.footprint) + ")" : ""}</div>
              <div class="viewer3d-pick-meta mono">\u9AD8\u5EA6 ${Number(t.height_mm || 0).toFixed(2)} mm \xB7 ${escapeHtml(t.height_source || "unknown")}</div>
              <button type="button" class="btn sm primary" data-pick-locate="1" style="margin-top:2px;">\u5728\u5609\u7ACB\u521BEDA\u5B9A\u4F4D</button>
            `;
            pickCard.hidden = false;
            const cBtn = pickCard.querySelector("[data-pick-close]");
            if (cBtn) cBtn.onclick = () => {
              pickCard.hidden = true;
              if (typeof ctrl.selectComponent === "function") ctrl.selectComponent(null);
            };
            const lBtn = pickCard.querySelector("[data-pick-locate]");
            if (lBtn) lBtn.onclick = async () => {
              const api = getEda();
              if (api && t.designator && api.pcb_SelectControl && typeof api.pcb_SelectControl.doCrossProbeSelect === "function") {
                try {
                  await api.pcb_SelectControl.doCrossProbeSelect([t.designator], [], [], true, true);
                  setStatus(`\u5DF2\u5728\u5609\u7ACB\u521BEDA\u753B\u5E03\u5B9A\u4F4D ${t.designator}`, "ok");
                } catch (e) {
                  setStatus(`\u753B\u5E03\u5B9A\u4F4D\u5931\u8D25: ${e && e.message ? e.message : String(e)}`, "warn");
                }
              } else {
                setStatus(`\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\uFF1A\u5DF2\u9009\u4E2D ${t.designator}\uFF08\u5728\u5609\u7ACB\u521BEDA\u5185\u53EF\u4E00\u952E\u4EA4\u53C9\u5B9A\u4F4D\uFF09`, "warn");
              }
            };
          },
          onMeasure: (m) => {
            if (!m) {
              measureHud.hidden = true;
              if (clearMeasureBtn) clearMeasureBtn.hidden = true;
              return;
            }
            if (clearMeasureBtn) clearMeasureBtn.hidden = false;
            if (m.dist_mm == null) {
              measureHud.textContent = `A: (${m.p1[0]}, ${m.p1[1]}, ${m.p1[2]}) \xB7 \u8BF7\u70B9\u51FB\u7B2C 2 \u70B9`;
            } else {
              measureHud.textContent = `d=${m.dist_mm.toFixed(2)} mm | \u0394X=${m.dx_mm.toFixed(2)} \u0394Y=${m.dy_mm.toFixed(2)} \u0394Z=${m.dz_mm.toFixed(2)}`;
            }
            measureHud.hidden = false;
          }
        });
        host.appendChild(hint);
        host.appendChild(pickCard);
        host.appendChild(measureHud);
        await ctrl.loadParts(loadedParts, { pickTargets: bundle.pick_targets || [] });
        const st = typeof ctrl.getStats === "function" ? ctrl.getStats() : null;
        if (st && Array.isArray(st.sizeMm) && (st.sizeMm[0] > 0 || st.sizeMm[1] > 0 || st.sizeMm[2] > 0)) {
          const dimsBadge = document.createElement("span");
          dimsBadge.className = "viewer3d-dims mono";
          const modeTag = bundle.has_real_3d ? " \xB7 \u771F\u5B9E 3D \u5668\u4EF6" : " \xB7 \u5206\u8272\u5668\u4EF6\u5305\u7EDC";
          dimsBadge.textContent = `${st.sizeMm[0]} \xD7 ${st.sizeMm[1]} \xD7 ${st.sizeMm[2]} mm \xB7 ${(st.triangles / 1e3).toFixed(1)}k \u9762${modeTag}`;
          host.appendChild(dimsBadge);
        }
        const chipByKey = /* @__PURE__ */ new Map();
        for (const p of loadedParts) {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = "viewer3d-chip";
          const initVis = p.defaultVisible !== false;
          chip.setAttribute("aria-pressed", String(initVis));
          chip.innerHTML = `<span class="viewer3d-swatch" style="background:${escapeHtml(p.color)};"></span><span>${escapeHtml(p.label)}</span>`;
          chip.addEventListener("click", () => {
            const next = chip.getAttribute("aria-pressed") !== "true";
            chip.setAttribute("aria-pressed", String(next));
            ctrl.setPartVisible(p.key, next);
          });
          chipsWrap.appendChild(chip);
          chipByKey.set(p.key, chip);
        }
        const explodeEl = row1.querySelector('[data-v3d="explode"]');
        const explodeVal = row1.querySelector('[data-v3d="explodeVal"]');
        const clipAxisEl = row1.querySelector('[data-v3d="clipAxis"]');
        const clipPosEl = row1.querySelector('[data-v3d="clipPos"]');
        const wireBtn = row1.querySelector('[data-v3d="wire"]');
        const measureBtn = row1.querySelector('[data-v3d="measure"]');
        const resetBtn = row1.querySelector('[data-v3d="reset"]');
        explodeEl.addEventListener("input", () => {
          const v = Number(explodeEl.value || 0);
          explodeVal.textContent = `${v}mm`;
          ctrl.setExplode(v);
        });
        const updateClip = () => {
          const axis = clipAxisEl.value;
          clipPosEl.disabled = axis === "none";
          ctrl.setClip(axis, Number(clipPosEl.value || 100) / 100);
        };
        clipAxisEl.addEventListener("change", updateClip);
        clipPosEl.addEventListener("input", updateClip);
        wireBtn.addEventListener("click", () => {
          const next = wireBtn.getAttribute("aria-pressed") !== "true";
          wireBtn.setAttribute("aria-pressed", String(next));
          ctrl.setWireframe(next);
        });
        if (measureBtn) {
          measureBtn.addEventListener("click", () => {
            const next = measureBtn.getAttribute("aria-pressed") !== "true";
            measureBtn.setAttribute("aria-pressed", String(next));
            if (typeof ctrl.setMeasureMode === "function") ctrl.setMeasureMode(next);
            if (next) {
              measureHud.textContent = "\u6D4B\u8DDD\u6A21\u5F0F\uFF1A\u4F9D\u6B21\u70B9\u51FB\u6A21\u578B\u8868\u9762\u4E24\u70B9";
              measureHud.hidden = false;
            }
          });
        }
        if (clearMeasureBtn) {
          clearMeasureBtn.addEventListener("click", () => {
            if (typeof ctrl.clearMeasure === "function") ctrl.clearMeasure();
          });
        }
        row1.querySelectorAll('[data-v3d="preset"]').forEach((pBtn) => {
          pBtn.addEventListener("click", () => {
            if (typeof ctrl.setViewPreset === "function") ctrl.setViewPreset(pBtn.dataset.preset || "iso");
          });
        });
        resetBtn.addEventListener("click", () => ctrl.resetCamera());
        if (initialViewState && typeof ctrl.applyViewState === "function") {
          ctrl.applyViewState(initialViewState);
          if (initialViewState.explode != null) {
            explodeEl.value = String(initialViewState.explode);
            explodeVal.textContent = `${initialViewState.explode}mm`;
          }
          if (initialViewState.clipAxis != null) {
            clipAxisEl.value = initialViewState.clipAxis;
            clipPosEl.disabled = initialViewState.clipAxis === "none";
          }
          if (initialViewState.clipRatio != null) {
            clipPosEl.value = String(Math.round(Number(initialViewState.clipRatio) * 100));
          }
          if (initialViewState.wireframe != null) {
            wireBtn.setAttribute("aria-pressed", String(Boolean(initialViewState.wireframe)));
          }
          if (Array.isArray(initialViewState.hiddenKeys)) {
            const hiddenSet = new Set(initialViewState.hiddenKeys);
            chipByKey.forEach((chip, key) => chip.setAttribute("aria-pressed", String(!hiddenSet.has(key))));
          }
        }
        const handle = { ctrl, bundle, explodeEl, explodeVal, clipAxisEl, clipPosEl, wireBtn };
        if (stageEl.id) activeViewers.set(stageEl.id, handle);
        if (zoomBtn) {
          zoomBtn.disabled = false;
          zoomBtn.onclick = () => {
            const snapState = typeof ctrl.getState === "function" ? ctrl.getState() : null;
            open3DLightbox(bundle, title, snapState);
          };
        }
        return handle;
      } catch (err) {
        const rawReason = err && err.message ? err.message : String(err);
        const isExpired = /404|token.*not found/i.test(rawReason);
        const reason = isExpired ? "\u5386\u53F2\u4EFB\u52A1\u7684 3D \u7F51\u683C\u7F13\u5B58\u5DF2\u968F\u6865\u63A5\u91CD\u542F\u6E05\u7406\uFF0C\u5DF2\u663E\u793A\u4FDD\u5B58\u7684\u9759\u6001\u5DE5\u7A0B\u56FE\uFF08\u91CD\u65B0\u751F\u6210\u5373\u53EF\u6062\u590D\u4EA4\u4E92 3D\uFF09" : rawReason;
        if (fallbackImg) {
          renderStageImage(stageEl, zoomBtn, fallbackImg, title);
          const warnBar = document.createElement("div");
          warnBar.className = "result-banner warn";
          warnBar.style.marginBottom = "6px";
          warnBar.textContent = isExpired ? reason : `3D \u4EA4\u4E92\u56DE\u9000\u4E3A\u9759\u6001 2D \u56FE\uFF1A${reason}`;
          stageEl.insertBefore(warnBar, stageEl.firstChild);
          setStatus(reason, isExpired ? "warn" : "err");
        } else {
          stageEl.innerHTML = `<div class="empty"><p>3D \u89C6\u53E3\u52A0\u8F7D\u5931\u8D25: ${escapeHtml(reason)}</p></div>`;
        }
        return null;
      }
    }
    async function open3DLightbox(bundle, title, initialViewState = null) {
      if (!bundle) return;
      if (lightboxViewerHandle && typeof lightboxViewerHandle.dispose === "function") {
        lightboxViewerHandle.dispose();
        lightboxViewerHandle = null;
      }
      $("lightboxTitle").textContent = title || "3D \u4EA4\u4E92\u9AD8\u6E05\u9884\u89C8";
      $("btnToggleZoom").hidden = true;
      const body = $("lightboxBody");
      body.classList.remove("zoom-actual");
      body.classList.add("has-3d");
      body.innerHTML = "";
      const dlgStage = document.createElement("div");
      dlgStage.style.width = "100%";
      dlgStage.style.height = "100%";
      dlgStage.style.display = "flex";
      body.appendChild(dlgStage);
      lightbox.showModal();
      const handle = await mountViewerBundle(dlgStage, null, bundle, title, "", initialViewState);
      lightboxViewerHandle = handle ? handle.ctrl : null;
    }
    function setStageLoading(stageEl) {
      disposeStageViewer(stageEl);
      stageEl.classList.remove("has-image");
      stageEl.onclick = null;
      stageEl.innerHTML = '<div class="skeleton" aria-label="\u6B63\u5728\u751F\u6210\u9884\u89C8"></div>';
    }
    function renderStageImage(stageEl, zoomBtn, dataUri, title) {
      disposeStageViewer(stageEl);
      if (!dataUri) {
        stageEl.classList.remove("has-image");
        stageEl.onclick = null;
        if (zoomBtn) zoomBtn.disabled = true;
        stageEl.innerHTML = '<div class="empty"><p>\u5F53\u524D\u89C6\u56FE\u6682\u65E0\u6E32\u67D3\u56FE\u50CF\uFF0C\u8BF7\u5207\u6362\u6A21\u5F0F\u6216\u91CD\u65B0\u751F\u6210\u3002</p></div>';
        return;
      }
      stageEl.classList.add("has-image");
      const img = document.createElement("img");
      img.src = dataUri;
      img.alt = title;
      stageEl.innerHTML = "";
      stageEl.appendChild(img);
      const hint = document.createElement("span");
      hint.className = "zoom-hint";
      hint.textContent = "\u70B9\u51FB\u653E\u5927";
      stageEl.appendChild(hint);
      const openFn = () => openLightbox(dataUri, title);
      stageEl.onclick = openFn;
      if (zoomBtn) {
        zoomBtn.disabled = false;
        zoomBtn.onclick = openFn;
      }
    }
    const lightbox = $("lightboxDialog");
    lightbox.addEventListener("close", () => {
      if (lightboxViewerHandle && typeof lightboxViewerHandle.dispose === "function") {
        lightboxViewerHandle.dispose();
        lightboxViewerHandle = null;
      }
      $("lightboxBody").classList.remove("has-3d");
      $("btnToggleZoom").hidden = false;
    });
    function openLightbox(src, title) {
      if (!src) return;
      if (lightboxViewerHandle && typeof lightboxViewerHandle.dispose === "function") {
        lightboxViewerHandle.dispose();
        lightboxViewerHandle = null;
      }
      state.lightboxZoomActual = false;
      $("btnToggleZoom").hidden = false;
      $("lightboxTitle").textContent = title || "\u5DE5\u7A0B\u56FE\u9AD8\u6E05\u9884\u89C8";
      const body = $("lightboxBody");
      body.classList.remove("zoom-actual", "has-3d");
      body.innerHTML = "";
      const img = document.createElement("img");
      img.src = src;
      img.alt = title || "\u5DE5\u7A0B\u56FE\u653E\u5927\u9884\u89C8";
      body.appendChild(img);
      $("btnToggleZoom").textContent = "\u539F\u59CB\u5927\u5C0F (100%)";
      lightbox.showModal();
    }
    $("btnToggleZoom").addEventListener("click", () => {
      state.lightboxZoomActual = !state.lightboxZoomActual;
      $("lightboxBody").classList.toggle("zoom-actual", state.lightboxZoomActual);
      $("btnToggleZoom").textContent = state.lightboxZoomActual ? "\u9002\u914D\u7A97\u53E3" : "\u539F\u59CB\u5927\u5C0F (100%)";
    });
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dlg) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      let pressedOut = false;
      lightbox.addEventListener("pointerdown", (e) => {
        pressedOut = outside(e, lightbox);
      });
      lightbox.addEventListener("pointerup", (e) => {
        if (pressedOut && outside(e, lightbox)) lightbox.close();
      });
    }
    async function locateDesignator(designator) {
      if (!designator) return;
      const api = getEda();
      if (!api) return;
      try {
        await api.pcb_SelectControl.doCrossProbeSelect([designator], [], [], true, true);
        if (api.dmt_EditorControl && typeof api.dmt_EditorControl.zoomToSelectedPrimitives === "function") {
          await api.dmt_EditorControl.zoomToSelectedPrimitives();
        }
        setStatus(`\u5DF2\u5728 PCB \u753B\u5E03\u9AD8\u4EAE\u5E76\u7F29\u653E\u5B9A\u4F4D: ${designator}`, "ok");
      } catch (err) {
        setStatus(`\u753B\u5E03\u5B9A\u4F4D\u5931\u8D25 (${designator}): ${err && err.message ? err.message : String(err)}`, "err");
      }
    }
    function renderAuditIssues() {
      const list = $("auditIssueList");
      list.innerHTML = "";
      const filtered = state.auditIssues.filter((item) => {
        if (state.auditFilter === "all") return true;
        return String(item.severity || "info").toLowerCase() === state.auditFilter;
      });
      if (filtered.length === 0) {
        const li = document.createElement("li");
        li.className = "empty";
        li.style.margin = "auto";
        li.innerHTML = "<p>\u5F53\u524D\u7B5B\u9009\u6761\u4EF6\u4E0B\u65E0\u673A\u68B0\u5BA1\u8BA1\u53D1\u73B0\u9879\u3002</p>";
        list.appendChild(li);
        return;
      }
      for (const item of filtered) {
        const sev = String(item.severity || "info").toLowerCase();
        const li = document.createElement("li");
        li.className = "issue-item";
        const main = document.createElement("div");
        main.className = "issue-main";
        const badge = document.createElement("span");
        badge.className = `badge ${sev === "error" ? "error" : sev === "warning" ? "warning" : "info"}`;
        badge.textContent = sev === "error" ? "\u9519\u8BEF" : sev === "warning" ? "\u8B66\u544A" : "\u63D0\u793A";
        const text = document.createElement("span");
        text.className = "issue-text";
        text.textContent = item.message || "";
        main.appendChild(badge);
        main.appendChild(text);
        li.appendChild(main);
        if (item.designator) {
          const pill = document.createElement("span");
          pill.className = "locate-pill mono";
          pill.textContent = `\u5B9A\u4F4D ${item.designator}`;
          li.appendChild(pill);
          li.addEventListener("click", () => locateDesignator(item.designator));
        }
        list.appendChild(li);
      }
    }
    document.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.auditFilter = btn.dataset.filter;
        document.querySelectorAll("[data-filter]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        renderAuditIssues();
      });
    });
    document.querySelectorAll("[data-jig-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.jigView = btn.dataset.jigView;
        document.querySelectorAll("[data-jig-view]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        if (state.jigView === "3d") {
          mountViewerBundle($("jigStage"), $("btnZoomJig"), state.jigViewerBundle, "\u5355\u677F\u9488\u5E8A 3D \u4EA4\u4E92\u9884\u89C8", state.jigAssets.cad);
        } else {
          const src = state.jigAssets[state.jigView];
          const title = state.jigView === "svg" ? "\u5355\u677F\u9488\u5E8A 2D \u955C\u50CF\u6838\u9A8C SVG" : "\u5355\u677F\u9488\u5E8A 4 \u89C6\u56FE\u9884\u89C8";
          if (src) renderStageImage($("jigStage"), $("btnZoomJig"), src, title);
        }
      });
    });
    document.querySelectorAll("[data-shell-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.shellView = btn.dataset.shellView;
        document.querySelectorAll("[data-shell-view]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        if (state.shellView === "3d") {
          mountViewerBundle($("shellStage"), $("btnZoomShell"), state.shellViewerBundle, "\u5F02\u5F62\u5916\u58F3 3D \u4EA4\u4E92\u9884\u89C8", state.shellAssets.preview);
        } else {
          const src = state.shellAssets[state.shellView];
          const title = state.shellView === "preview" ? "\u5916\u58F3\u4E0E\u88C5\u914D 4 \u89C6\u56FE\u9884\u89C8" : "\u62D4\u6A21\u89D2\u4E0E\u5012\u6263\u70ED\u529B\u56FE";
          if (src) renderStageImage($("shellStage"), $("btnZoomShell"), src, title);
        }
      });
    });
    document.querySelectorAll("[data-ai-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.aiView = btn.dataset.aiView;
        document.querySelectorAll("[data-ai-view]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        if (state.aiView === "3d") {
          mountViewerBundle($("aiStage"), $("btnZoomAi"), state.aiViewerBundle, "AI 3D \u5851\u58F3\u4EA4\u4E92\u9884\u89C8", state.aiAssets.preview);
        } else {
          const src = state.aiAssets[state.aiView];
          const title = state.aiView === "preview" ? "AI 3D \u5851\u58F3 4 \u89C6\u56FE\u9884\u89C8" : "AI 3D \u5851\u58F3\u62D4\u6A21\u70ED\u529B\u56FE";
          if (src) renderStageImage($("aiStage"), $("btnZoomAi"), src, title);
        }
      });
    });
    document.querySelectorAll("[data-dxf-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.dxfView = btn.dataset.dxfView;
        document.querySelectorAll("[data-dxf-view]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        if (state.dxfView === "3d") {
          mountViewerBundle($("dxfStage"), $("btnZoomDxf"), state.dxfViewerBundle, "DXF \u6539\u7248 3D \u5939\u5177\u4EA4\u4E92\u9884\u89C8", state.dxfAssets.cad);
        } else if (state.dxfAssets.cad) {
          renderStageImage($("dxfStage"), $("btnZoomDxf"), state.dxfAssets.cad, "DXF \u6539\u7248 4 \u89C6\u56FE\u9884\u89C8");
        }
      });
    });
    $("aiProvider").addEventListener("change", () => {
      const p = $("aiProvider").value;
      $("aiMeshPathField").hidden = p !== "file";
      $("aiEndpointField").hidden = p !== "hunyuan_http";
    });
    function switchAiMode(mode, syncHeader = true) {
      state.aiMode = mode === "codegen" ? "codegen" : "mesh";
      document.querySelectorAll("[data-ai-mode]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.aiMode === state.aiMode));
      });
      const isCg = state.aiMode === "codegen";
      const subKey = isCg ? "ai-codegen" : "ai-mesh";
      $("aiMeshControls").hidden = isCg;
      $("aiMeshKpis").hidden = isCg;
      $("aiCodegenControls").hidden = !isCg;
      $("cgInspector").hidden = !isCg;
      if (syncHeader && state.activeTab && (state.activeTab === "ai-mesh" || state.activeTab === "ai-codegen" || state.activeTab === "ai")) {
        state.activeTab = subKey;
        if (state.groupLastTab) state.groupLastTab.enclosure = subKey;
        subTabBtns.forEach((sb) => {
          if (sb.dataset.subGroup === "enclosure") {
            sb.setAttribute("aria-pressed", String(sb.dataset.subTab === subKey));
          }
        });
      }
      if (isCg && state.cgAttempts.length > 0 && state.cgSelectedIdx >= 0) {
        renderCgAttempt(state.cgSelectedIdx);
      } else if (!isCg) {
        $("cgClashBadge").hidden = true;
      }
    }
    document.querySelectorAll("[data-ai-mode]").forEach((btn) => {
      btn.addEventListener("click", () => switchAiMode(btn.dataset.aiMode));
    });
    document.querySelectorAll("[data-cg-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("cgPrompt").value = btn.dataset.cgPreset || "";
      });
    });
    function renderCgCodeBox(att) {
      const box = $("cgDiffBox");
      box.innerHTML = "";
      if (!att) {
        box.innerHTML = '<div class="diff-line ctx">\u6682\u65E0\u4EE3\u7801\u8F93\u51FA\u3002</div>';
        return;
      }
      if (state.cgCodeView === "diff" && Array.isArray(att.code_diff_lines) && att.code_diff_lines.length > 0) {
        for (const ln of att.code_diff_lines) {
          const div = document.createElement("div");
          div.className = `diff-line ${ln.kind || "ctx"}`;
          div.textContent = ln.text || "";
          box.appendChild(div);
        }
        return;
      }
      const lines = String(att.code || "").split("\n");
      for (let i = 0; i < lines.length; i += 1) {
        const div = document.createElement("div");
        div.className = "diff-line ctx";
        div.textContent = `${String(i + 1).padStart(3, " ")}  ${lines[i]}`;
        box.appendChild(div);
      }
    }
    function renderCgAttempt(idx) {
      const att = state.cgAttempts[idx];
      if (!att) return;
      state.cgSelectedIdx = idx;
      document.querySelectorAll(".attempt-pill").forEach((p, i) => {
        p.setAttribute("aria-pressed", String(i === idx));
      });
      const okEl = $("kpiCgOk");
      okEl.textContent = att.ok ? "PASS" : (att.stage_failed || "FAIL").toUpperCase();
      okEl.className = "kpi-val " + (att.ok ? "ok" : "err");
      const brepEl = $("kpiCgBrep");
      brepEl.textContent = `${att.brep_valid ? "\u6709\u6548" : "\u65E0\u6548"} / ${att.watertight ? "\u6C34\u5BC6" : "\u5F00\u5B54"}`;
      brepEl.className = "kpi-val " + (att.brep_valid && att.watertight ? "ok" : "warn");
      const iDelta = att.interference_delta_mm3 != null ? `${att.interference_delta_mm3 > 0 ? "+" : ""}${Number(att.interference_delta_mm3).toFixed(2)} mm\xB3` : "";
      const iEl = $("kpiCgInterf");
      iEl.innerHTML = `${Number(att.interference_mm3 || 0).toFixed(2)} mm\xB3` + (iDelta ? `<div class="kpi-sub ${att.interference_delta_mm3 <= 0 ? "ok" : "err"}">\u0394 ${escapeHtml(iDelta)}</div>` : "");
      iEl.className = "kpi-val mono " + (Number(att.interference_mm3 || 0) > 0 ? "err" : "ok");
      const vDelta = att.volume_delta_mm3 != null ? `${att.volume_delta_mm3 > 0 ? "+" : ""}${(Number(att.volume_delta_mm3) / 1e3).toFixed(2)} cm\xB3` : "";
      $("kpiCgVol").innerHTML = `${(Number(att.total_volume_mm3 || 0) / 1e3).toFixed(2)} cm\xB3` + (vDelta ? `<div class="kpi-sub">\u0394 ${escapeHtml(vDelta)}</div>` : "");
      $("cgClashBadge").hidden = !att.has_clash_overlay;
      const list = $("cgDiagList");
      list.innerHTML = "";
      const clashes = Array.isArray(att.clashes) ? att.clashes : [];
      const diags = Array.isArray(att.diagnostics) ? att.diagnostics : [];
      if (clashes.length === 0 && diags.length === 0) {
        const li = document.createElement("li");
        li.className = "issue-item";
        li.innerHTML = '<div class="issue-main"><span class="badge info">\u901A\u8FC7</span><span class="issue-text">B-Rep \u6709\u6548\u3001\u7F51\u683C\u6C34\u5BC6\u4E14\u4E0E\u771F\u5B9E PCB/\u5668\u4EF6\u96F6\u5E72\u6D89\u3002</span></div>';
        list.appendChild(li);
      } else if (clashes.length > 0) {
        for (const c of clashes.slice(0, 8)) {
          const li = document.createElement("li");
          li.className = "issue-item";
          const main = document.createElement("div");
          main.className = "issue-main";
          const badge = document.createElement("span");
          badge.className = "badge error";
          badge.textContent = "\u5E72\u6D89";
          const txt = document.createElement("span");
          txt.className = "issue-text";
          txt.textContent = `${c.part} \xD7 ${c.target_designator}: ${Number(c.volume_mm3 || 0).toFixed(2)} mm\xB3 \xB7 ${c.suggestion || ""}`;
          main.appendChild(badge);
          main.appendChild(txt);
          li.appendChild(main);
          if (c.target_designator && c.target_designator !== "DUT_PCB") {
            const loc = document.createElement("span");
            loc.className = "issue-loc mono";
            loc.textContent = "\u70B9\u51FB\u5B9A\u4F4D";
            loc.addEventListener("click", () => locateDesignator(c.target_designator));
            li.appendChild(loc);
          }
          list.appendChild(li);
        }
      } else {
        for (const d of diags.slice(0, 6)) {
          const li = document.createElement("li");
          li.className = "issue-item";
          const sev = att.ok ? "info" : "error";
          li.innerHTML = `<div class="issue-main"><span class="badge ${sev}">${att.ok ? "\u63D0\u793A" : "\u62E6\u622A"}</span><span class="issue-text">${escapeHtml(d)}</span></div>`;
          list.appendChild(li);
        }
      }
      if (att.code) $("cgCodeEditor").value = att.code;
      renderCgCodeBox(att);
      state.aiAssets.preview = att.preview_png_b64 ? `data:image/png;base64,${att.preview_png_b64}` : "";
      state.aiAssets.draft = att.draft_heatmap_b64 ? `data:image/png;base64,${att.draft_heatmap_b64}` : "";
      state.aiViewerBundle = att.viewer_bundle || null;
      if (state.aiView === "3d" && state.aiViewerBundle) {
        mountViewerBundle($("aiStage"), $("btnZoomAi"), state.aiViewerBundle, `\u7B2C ${att.attempt_index} \u8F6E 3D \u4EA4\u4E92\u9884\u89C8`, state.aiAssets.preview);
      } else if (state.aiAssets.preview) {
        renderStageImage($("aiStage"), $("btnZoomAi"), state.aiAssets[state.aiView] || state.aiAssets.preview, `\u7B2C ${att.attempt_index} \u8F6E 4 \u89C6\u56FE\u9884\u89C8`);
      } else if (state.aiViewerBundle) {
        mountViewerBundle($("aiStage"), $("btnZoomAi"), state.aiViewerBundle, `\u7B2C ${att.attempt_index} \u8F6E 3D \u4EA4\u4E92\u9884\u89C8`, "");
      }
    }
    function renderCgTabs(attempts) {
      const wrap = $("cgAttemptTabs");
      wrap.innerHTML = "";
      attempts.forEach((att, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "attempt-pill";
        btn.setAttribute("aria-pressed", "false");
        const label = att.ok ? `\u7B2C ${att.attempt_index} \u8F6E \xB7 PASS 0.00mm\xB3` : att.interference_mm3 > 0 ? `\u7B2C ${att.attempt_index} \u8F6E \xB7 \u5E72\u6D89 ${Number(att.interference_mm3).toFixed(1)}mm\xB3` : `\u7B2C ${att.attempt_index} \u8F6E \xB7 ${(att.stage_failed || "FAIL").toUpperCase()}`;
        btn.innerHTML = `<span class="attempt-dot ${att.ok ? "ok" : "err"}"></span><span>${escapeHtml(label)}</span>`;
        btn.addEventListener("click", () => renderCgAttempt(idx));
        wrap.appendChild(btn);
      });
    }
    document.querySelectorAll("[data-cg-code-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.cgCodeView = btn.dataset.cgCodeView || "diff";
        document.querySelectorAll("[data-cg-code-view]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        renderCgCodeBox(state.cgAttempts[state.cgSelectedIdx]);
      });
    });
    function applyCodegenResult(data) {
      updateTelemetry(data.board);
      state.cgAttempts = Array.isArray(data.attempts) ? data.attempts : [];
      renderCgTabs(state.cgAttempts);
      if (state.cgAttempts.length > 0) {
        const lastIdx = state.cgAttempts.length - 1;
        state.cgCodeView = (state.cgAttempts[lastIdx].code_diff_lines || []).length > 0 ? "diff" : "full";
        document.querySelectorAll("[data-cg-code-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.cgCodeView === state.cgCodeView)));
        renderCgAttempt(lastIdx);
      }
      setDeliverables(data.output_dir, data.files);
      setStatus(
        `\u4EE3\u7801\u6C99\u7BB1\u95ED\u73AF\u5B8C\u6210: ${data.ok ? "PASS" : "\u672A\u901A\u8FC7"}\uFF08\u5171 ${state.cgAttempts.length} \u8F6E \xB7 \u6765\u6E90 ${data.source || "sandbox"}\uFF09`,
        data.ok ? "ok" : "err"
      );
    }
    async function executeCodegen(mode) {
      const isDirect = mode === "code";
      setStatus(isDirect ? "\u6B63\u5728\u53D7\u9650\u6C99\u7BB1\u4E2D\u6267\u884C\u5F53\u524D build123d \u4EE3\u7801..." : "\u6B63\u5728\u751F\u6210 build123d \u4EE3\u7801\u5E76\u6267\u884C\u5E72\u6D89\u81EA\u6108\u95ED\u73AF...");
      setStageLoading($("aiStage"));
      const snapshot = await collectSnapshot({ include3DObj: "auto" });
      const payload = {
        snapshot,
        mode,
        prompt: $("cgPrompt").value,
        code: isDirect ? $("cgCodeEditor").value : null,
        graft_outer: $("cgGraftOuter").checked,
        mold: $("cgMold").checked,
        simulate_clash: !isDirect && $("cgSimClash").checked,
        max_attempts: Number($("cgMaxAttempts").value || 3),
        timeout_sec: Number($("cgTimeout").value || 30),
        wall_thickness_mm: Number($("cgWall").value || 2.2),
        fastener_type: $("cgFastener").value,
        preset: $("cgPreset") ? $("cgPreset").value : "",
        enable_vision_reflection: $("cgVisionReflect") ? $("cgVisionReflect").checked : false,
        component_overrides: state.componentOverrides || []
      };
      if (!payload.simulate_clash && typeof runAsyncJob === "function") {
        await runAsyncJob("ai_codegen", payload, applyCodegenResult);
      } else {
        applyCodegenResult(await requestBridge("/api/ai-codegen", "POST", payload));
      }
    }
    $("btnRunCodegen").addEventListener("click", () => runWithBusy($("btnRunCodegen"), "\u81EA\u6108\u95ED\u73AF\u4E2D...", () => executeCodegen("prompt")));
    $("btnRunCodeDirect").addEventListener("click", () => runWithBusy($("btnRunCodeDirect"), "\u6C99\u7BB1\u8FD0\u884C\u4E2D...", () => executeCodegen("code")));
    async function runWithBusy(btn, busyLabel, fn) {
      const origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = busyLabel;
      try {
        await fn();
      } catch (err) {
        setStatus(err && err.message ? err.message : String(err), "err");
      } finally {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    }
    async function executeAudit(include3DObj) {
      setStatus(include3DObj ? "\u6B63\u5728\u91C7\u96C6 PCB \u4E0E 3D \u5B9E\u6D4B\u6A21\u578B\u5E76\u6267\u884C\u5BA1\u8BA1..." : "\u6B63\u5728\u91C7\u96C6 PCB \u5FEB\u7167\u5E76\u6267\u884C\u673A\u68B0\u5BA1\u8BA1...");
      const snapshot = await collectSnapshot({ include3DObj, forceRefresh3D: Boolean(include3DObj) });
      const data = await requestBridge("/api/audit", "POST", { snapshot });
      updateTelemetry(data.board);
      state.auditIssues = data.issues || [];
      state.auditProjectKey = data.project_key || data.board && data.board.project_name || "";
      renderHeightSummary(data.height_summary || null);
      renderUncertainOverrides(data.uncertain_components || []);
      const stEl = $("kpiAuditStatus");
      stEl.textContent = data.ok ? "PASS" : "FAIL";
      stEl.className = "kpi-val " + (data.ok ? "ok" : "err");
      const errEl = $("kpiAuditErr");
      errEl.textContent = String(data.error_count ?? 0);
      errEl.className = "kpi-val " + ((data.error_count || 0) > 0 ? "err" : "ok");
      const warnEl = $("kpiAuditWarn");
      warnEl.textContent = String(data.warning_count ?? 0);
      warnEl.className = "kpi-val " + ((data.warning_count || 0) > 0 ? "warn" : "");
      renderAuditIssues();
      setStatus(`\u673A\u68B0\u5BA1\u8BA1\u5B8C\u6210: ${data.ok ? "PASS" : "FAIL"}\uFF08\u9519\u8BEF ${data.error_count ?? 0}\uFF0C\u8B66\u544A ${data.warning_count ?? 0}\uFF09`, data.ok ? "ok" : "err");
    }
    $("btnRunAudit").addEventListener("click", () => runWithBusy($("btnRunAudit"), "\u5BA1\u8BA1\u4E2D...", () => executeAudit(false)));
    if ($("btnSync3DHeights")) {
      $("btnSync3DHeights").addEventListener("click", () => runWithBusy($("btnSync3DHeights"), "\u540C\u6B65 3D \u4E2D...", () => executeAudit(true)));
    }
    function applyJigResult(data) {
      updateTelemetry(data.board);
      state.jigAssets.svg = data.overlay_svg_b64 ? `data:image/svg+xml;base64,${data.overlay_svg_b64}` : "";
      state.jigAssets.cad = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : "";
      state.jigViewerBundle = data.viewer_bundle || null;
      if (state.jigViewerBundle) {
        state.jigView = "3d";
        document.querySelectorAll("[data-jig-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.jigView === "3d")));
        mountViewerBundle($("jigStage"), $("btnZoomJig"), state.jigViewerBundle, "\u5355\u677F\u9488\u5E8A 3D \u4EA4\u4E92\u9884\u89C8", state.jigAssets.cad);
      } else {
        state.jigView = state.jigAssets[state.jigView] ? state.jigView : state.jigAssets.svg ? "svg" : "cad";
        document.querySelectorAll("[data-jig-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.jigView === state.jigView)));
        renderStageImage($("jigStage"), $("btnZoomJig"), state.jigAssets[state.jigView], state.jigView === "svg" ? "\u5355\u677F\u9488\u5E8A 2D \u955C\u50CF\u6838\u9A8C SVG" : "\u5355\u677F\u9488\u5E8A 4 \u89C6\u56FE\u9884\u89C8");
      }
      $("kpiJigProbes").textContent = `${data.probe_count ?? "--"} / ${data.target_net_count ?? "--"}`;
      $("kpiJigCov").textContent = `${Math.round(Number(data.coverage_ratio || 0) * 100)}%`;
      $("kpiJigAlign").textContent = data.alignment_strategy || "--";
      $("kpiJigInterf").textContent = data.interference_mm3 == null ? "\u672A\u6267\u884C" : `${Number(data.interference_mm3).toFixed(3)} mm\xB3`;
      const issWrap = $("jigIssuesWrap");
      const issList = $("jigIssueList");
      issList.innerHTML = "";
      if (data.issues && data.issues.length > 0) {
        issWrap.hidden = false;
        for (const iss of data.issues) {
          const li = document.createElement("li");
          li.className = "issue-item";
          li.style.cursor = "default";
          li.innerHTML = `<div class="issue-main"><span class="badge ${iss.severity === "error" ? "error" : "warning"}">${escapeHtml(iss.net || iss.code)}</span><span class="issue-text">${escapeHtml(iss.message)}</span></div>`;
          issList.appendChild(li);
        }
      } else {
        issWrap.hidden = true;
      }
      setDeliverables(data.output_dir, data.files);
      setStatus(`\u9488\u5E8A\u89C4\u5212\u5B8C\u6210: \u547D\u4E2D ${data.probe_count ?? 0}/${data.target_net_count ?? 0} (${Math.round(Number(data.coverage_ratio || 0) * 100)}%)`, data.ok ? "ok" : "err");
    }
    $("btnRunJig").addEventListener("click", () => runWithBusy($("btnRunJig"), "\u89C4\u5212\u4E2D...", async () => {
      const mode = $("jig3dMode").value;
      setStatus(mode === "fast" ? "\u6B63\u5728\u89C4\u5212 DFT \u5F39\u7C27\u63A2\u9488\u4E0E 2D \u955C\u50CF SVG..." : "\u6B63\u5728\u89C4\u5212 DFT \u9488\u5E8A\u5E76\u7F16\u8BD1 3D \u5939\u5177\u4E0E\u5E72\u6D89\u6821\u9A8C...");
      setStageLoading($("jigStage"));
      const snapshot = await collectSnapshot({ include3DObj: mode !== "fast" ? "auto" : false });
      const payload = {
        snapshot,
        probe_type: $("jigProbeType").value,
        nets: $("jigNets").value.trim() || null,
        allow_vias: $("jigAllowVias").checked,
        allow_downgrade: $("jigAllowDowngrade").checked,
        generate_3d: mode !== "fast",
        enclosure_mode: mode === "enc",
        build_report: $("jigBuildReport").checked
      };
      if (mode !== "fast" && typeof runAsyncJob === "function") {
        await runAsyncJob("plan_jig", payload, applyJigResult);
      } else {
        applyJigResult(await requestBridge("/api/plan-jig", "POST", payload));
      }
    }));
    async function createCarrierPcbInEda(api, args) {
      let curProj = null;
      try {
        curProj = await api.dmt_Project.getCurrentProjectInfo();
      } catch {
      }
      let curPcb = null;
      try {
        if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === "function") {
          curPcb = await api.dmt_Pcb.getCurrentPcbInfo();
        }
      } catch {
      }
      const projectUuid = args.projectUuid || curProj && curProj.uuid || "";
      const dutPcbUuid = args.dutPcbUuid || curPcb && curPcb.uuid || "";
      const carrierName = args.carrierName;
      const existingPcbs = await api.dmt_Pcb.getAllPcbsInfo();
      for (const p of existingPcbs || []) {
        if (p.name === carrierName) {
          if (dutPcbUuid && p.uuid === dutPcbUuid) {
            throw new Error(`REFUSE_DELETE_DUT_PCB: \u62D2\u7EDD\u5220\u9664\u539F DUT PCB (${carrierName})`);
          }
          await api.dmt_Pcb.deletePcb(p.uuid);
          if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 6e4);
        }
      }
      const pcbUuid = await api.dmt_Pcb.createPcb();
      if (!pcbUuid) throw new Error("dmt_Pcb.createPcb() \u8FD4\u56DE\u7A7A");
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 6e4);
      await api.dmt_Pcb.modifyPcbName(pcbUuid, carrierName);
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 6e4);
      const tabId = await api.dmt_EditorControl.openDocument(pcbUuid);
      if (tabId) await api.dmt_EditorControl.waitForDocumentReady(tabId, 6e4);
      const ob = args.outlineMil;
      let outlinePoly = args.outlinePolyFlat && args.outlinePolyFlat.length >= 8 ? api.pcb_MathPolygon.createPolygon(args.outlinePolyFlat) : null;
      if (!outlinePoly) outlinePoly = api.pcb_MathPolygon.createPolygon(["R", ob.xLeft, ob.yTop, ob.w, ob.h, 0, ob.r]);
      await api.pcb_PrimitivePolyline.create("", 11, outlinePoly, 10, false);
      const db = args.dutRefMil;
      let dutRefPoly = args.dutRefPolyFlat && args.dutRefPolyFlat.length >= 8 ? api.pcb_MathPolygon.createPolygon(args.dutRefPolyFlat) : null;
      if (!dutRefPoly) dutRefPoly = api.pcb_MathPolygon.createPolygon(["R", db.xLeft, db.yTop, db.w, db.h, 0, db.r]);
      await api.pcb_PrimitivePolyline.create("", 3, dutRefPoly, 8, false);
      for (const mh of args.mountingHolesMil || []) {
        await api.pcb_PrimitivePad.create(12, mh.label, mh.x, mh.y, 0, ["ELLIPSE", 197, 197], "", ["ROUND", 126], 0, 0, 0, false, 0);
      }
      for (const pr of args.probesMil || []) {
        await api.pcb_PrimitivePad.create(12, pr.padNumber, pr.x, pr.y, 0, ["ELLIPSE", pr.padDiaMil, pr.padDiaMil], pr.net, ["ROUND", pr.drillDiaMil], 0, 0, 0, true, 0);
      }
      for (const hp of args.headerPadsMil || []) {
        await api.pcb_PrimitivePad.create(12, hp.padNumber, hp.x, hp.y, 0, ["RECT", 67, 67, 0], hp.net, ["ROUND", 39.4], 0, 0, 0, true, 0);
      }
      for (const sp of args.silkscreenSpecs || []) {
        try {
          await api.pcb_PrimitiveString.create(3, sp.xMil, sp.yMil, sp.text, "default", sp.fontSize, sp.lineWidth, sp.alignMode, sp.rotation, false, 0, false, false);
        } catch {
        }
      }
      if (api.pcb_Document && typeof api.pcb_Document.save === "function") {
        try {
          await api.pcb_Document.save();
        } catch {
        }
      } else {
        try {
          await api.dmt_Project.saveProject();
        } catch {
        }
      }
      let routeNote = "\u672A\u81EA\u52A8\u5E03\u7EBF";
      if (args.runAutoroute && api.pcb_Document && typeof api.pcb_Document.autoRouting === "function") {
        try {
          const rr = await api.pcb_Document.autoRouting();
          routeNote = rr ? `\u5E03\u901A ${rr.successNetsCount ?? "?"}/${rr.totalNetsCount ?? "?"}` : "\u5DF2\u89E6\u53D1\u81EA\u52A8\u5E03\u7EBF";
        } catch (re) {
          routeNote = `\u81EA\u52A8\u5E03\u7EBF\u8DF3\u8FC7 (${re && re.message ? re.message : re})`;
        }
      }
      if (api.pcb_Document && typeof api.pcb_Document.save === "function") {
        try {
          await api.pcb_Document.save();
        } catch {
        }
      } else {
        try {
          await api.dmt_Project.saveProject();
        } catch {
        }
      }
      const drcOk = await api.pcb_Drc.check(true, false, false);
      const drcRaw = await api.pcb_Drc.check(true, false, true);
      const drcViolations = Array.isArray(drcRaw) ? drcRaw.length : 0;
      if (api.pcb_Document && typeof api.pcb_Document.save === "function") {
        try {
          await api.pcb_Document.save();
        } catch {
        }
      } else {
        try {
          await api.dmt_Project.saveProject();
        } catch {
        }
      }
      return { pcbUuid, carrierName, drcOk: Boolean(drcOk), drcViolations, routeNote };
    }
    $("btnGenCarrierPcb").addEventListener("click", () => runWithBusy($("btnGenCarrierPcb"), "\u751F\u6210\u5E95\u677F\u4E2D...", async () => {
      setStatus("\u6B63\u5728\u8BA1\u7B97 1:1 \u955C\u50CF\u6D4B\u8BD5\u5E95\u677F\u51E0\u4F55\u4E0E\u4E1D\u5370...");
      const snapshot = await collectSnapshot();
      const data = await requestBridge("/api/plan-carrier-pcb", "POST", {
        snapshot,
        probe_type: $("jigProbeType").value,
        nets: $("jigNets").value.trim() || null,
        allow_vias: $("jigAllowVias").checked,
        allow_downgrade: $("jigAllowDowngrade").checked,
        margin_mm: Number($("carrierMargin").value || 8),
        outline_mode: $("carrierOutlineMode").value,
        breakout_template: $("carrierTemplate") ? $("carrierTemplate").value : "header_254",
        enable_gnd_pour: $("carrierGndPour") ? $("carrierGndPour").checked : true,
        run_autoroute: $("carrierAutoroute").checked
      });
      updateTelemetry(data.board);
      if (data.overlay_svg_b64) {
        state.jigAssets.svg = `data:image/svg+xml;base64,${data.overlay_svg_b64}`;
        if (state.jigView === "svg") {
          renderStageImage($("jigStage"), $("btnZoomJig"), state.jigAssets.svg, "\u6D4B\u8BD5\u5E95\u677F 2D \u955C\u50CF\u6838\u9A8C SVG");
        }
      }
      setDeliverables(data.output_dir, data.files);
      const banner = $("carrierBanner");
      banner.hidden = false;
      const api = getEda();
      if (api && api.dmt_Pcb && typeof api.dmt_Pcb.createPcb === "function") {
        setStatus(`\u6B63\u5728\u5609\u7ACB\u521BEDA\u65B0\u5EFA\u6D4B\u8BD5\u5E95\u677F ${data.carrier_name}...`);
        const live = await createCarrierPcbInEda(api, data.eda_args);
        state.lastCarrierPcbUuid = live.pcbUuid || "";
        state.lastCarrierStem = live.carrierName || "";
        banner.className = "result-banner " + (live.drcOk ? "ok" : "warn");
        banner.textContent = `\u5DF2\u65B0\u5EFA ${live.carrierName} | ${data.probe_count} \u9488 \xB7 ${live.routeNote} \xB7 DRC=${live.drcOk ? "0 \u8FDD\u89C4\u901A\u8FC7" : `${live.drcViolations} \u9879\u8FDD\u89C4`}`;
        setStatus(`\u6D4B\u8BD5\u5E95\u677F\u5DF2\u5199\u5165\u5609\u7ACB\u521BEDA: ${live.carrierName}`, live.drcOk ? "ok" : "err");
      } else {
        banner.className = "result-banner ok";
        banner.textContent = `\u5DF2\u5C31\u7EEA ${data.carrier_name}\uFF08${data.probe_count} \u9488 \xB7 ${data.outline_mode}\uFF09\u2014 \u5728\u5609\u7ACB\u521BEDA\u5185\u6253\u5F00\u5373\u53EF\u4E00\u952E\u5EFA\u677F`;
        setStatus(`\u6D4B\u8BD5\u5E95\u677F\u89C4\u5212\u5B8C\u6210\uFF08\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\uFF09: ${data.carrier_name}`, "ok");
      }
    }));
    $("btnRunPanel").addEventListener("click", () => runWithBusy($("btnRunPanel"), "\u5C55\u5F00\u62FC\u677F\u4E2D...", async () => {
      setStatus("\u6B63\u5728\u751F\u6210\u591A\u8054\u62FC\u677F DFT \u9488\u5E8A\u4E0E\u5206\u69FD\u4EA7\u6D4B\u811A\u672C...");
      setStageLoading($("panelStage"));
      const snapshot = await collectSnapshot();
      const data = await requestBridge("/api/panel-dft", "POST", {
        snapshot,
        cols: Number($("panelCols").value || 2),
        rows: Number($("panelRows").value || 2),
        gap_x_mm: Number($("panelGapX").value || 3),
        gap_y_mm: Number($("panelGapY").value || 3),
        rail_y_mm: Number($("panelRailY").value || 5),
        probe_type: $("panelProbeType").value,
        generate_3d: $("panelGen3d").checked
      });
      updateTelemetry(data.board);
      state.panelAssets.svg = data.overlay_svg_b64 ? `data:image/svg+xml;base64,${data.overlay_svg_b64}` : "";
      renderStageImage($("panelStage"), $("btnZoomPanel"), state.panelAssets.svg, `${data.cols}\xD7${data.rows} \u62FC\u677F\u5168\u5C40\u955C\u50CF SVG`);
      $("kpiPanelSize").textContent = `${Number(data.panel_width_mm || 0).toFixed(1)}\xD7${Number(data.panel_height_mm || 0).toFixed(1)}`;
      $("kpiPanelSlots").textContent = `${data.slot_count} (${data.cols}\xD7${data.rows})`;
      $("kpiPanelProbes").textContent = String(data.total_probes ?? 0);
      $("kpiPanelPerSlot").textContent = String(data.probes_per_slot ?? 0);
      setDeliverables(data.output_dir, data.files);
      setStatus(`\u62FC\u677F DFT \u5B8C\u6210: ${data.cols}\xD7${data.rows} \u5171 ${data.total_probes} \u63A2\u9488`, data.ok ? "ok" : "err");
    }));
    function syncCustomRecipeVisibility() {
      $("customRecipeBox").hidden = $("shellStyle").value !== "custom";
      $("recCutoutFields").hidden = !$("recCutoutOn").checked;
    }
    $("shellStyle").addEventListener("change", syncCustomRecipeVisibility);
    $("recCutoutOn").addEventListener("change", syncCustomRecipeVisibility);
    syncCustomRecipeVisibility();
    function buildCustomRecipePayload() {
      const cutouts = [];
      if ($("recCutoutOn").checked) {
        cutouts.push({
          shape: $("recCutoutShape").value,
          offset_x_mm: Number($("recCutoutX").value || 0),
          offset_y_mm: Number($("recCutoutY").value || 0),
          width_mm: Number($("recCutoutW").value || 20),
          height_mm: Number($("recCutoutH").value || 12)
        });
      }
      return {
        body_shape: $("recShape").value,
        corner_radius_mm: Number($("recRadius").value || 5),
        extra_margin_mm: 0,
        slope_deg: Number($("recSlope").value || 0),
        mount_feature: $("recMount").value,
        ornament: $("recOrnament").value,
        top_engrave_text: $("recEngrave").value.trim(),
        top_cutouts: cutouts
      };
    }
    $("btnParseRecipe").addEventListener("click", () => runWithBusy($("btnParseRecipe"), "\u89E3\u6790\u4E2D...", async () => {
      const prompt = $("recipePrompt").value.trim();
      if (!prompt) {
        setStatus("\u8BF7\u5148\u8F93\u5165\u4E00\u53E5\u8BDD\u5916\u89C2\u63CF\u8FF0\uFF0C\u4F8B\u5982\uFF1A\u516B\u89D2\u5F62\u684C\u9762\u76D2\uFF0C\u58C1\u6302\u8033\uFF0C\u523B\u5B57 LED", "err");
        return;
      }
      const data = await requestBridge("/api/parse-recipe", "POST", { prompt });
      const rec = data.recipe || {};
      $("shellStyle").value = "custom";
      $("recShape").value = rec.body_shape || "rounded_rect";
      $("recRadius").value = String(rec.corner_radius_mm ?? 5);
      $("recSlope").value = String(rec.slope_deg ?? 0);
      $("recMount").value = rec.mount_feature || "none";
      $("recOrnament").value = rec.ornament || "none";
      $("recEngrave").value = rec.top_engrave_text || "";
      if (rec.top_cutouts && rec.top_cutouts.length > 0) {
        const co = rec.top_cutouts[0];
        $("recCutoutOn").checked = true;
        $("recCutoutShape").value = co.shape || "rect";
        $("recCutoutW").value = String(co.width_mm ?? 20);
        $("recCutoutH").value = String(co.height_mm ?? 12);
        $("recCutoutX").value = String(co.offset_x_mm ?? 0);
        $("recCutoutY").value = String(co.offset_y_mm ?? 0);
      } else {
        $("recCutoutOn").checked = false;
      }
      if (data.fastener_type) $("shellFastener").value = data.fastener_type;
      if (data.vent_grille === true) $("shellVent").checked = true;
      if (data.generate_mold === true) $("shellMold").checked = true;
      syncCustomRecipeVisibility();
      if ($("customRecipeBox")) $("customRecipeBox").open = true;
      const notesEl = $("recipeNotes");
      notesEl.hidden = false;
      notesEl.textContent = (data.matched_notes || []).join(" \xB7 ");
      setStatus(`\u5DF2\u89E3\u6790\u5916\u89C2\u914D\u65B9 (${data.source || "rules"})\uFF0C\u70B9\u51FB\u300C\u751F\u6210\u5F02\u5F62\u5916\u58F3\u4E0E\u9884\u89C8\u300D\u7F16\u8BD1\u771F CAD`, "ok");
    }));
    function readFileAsBase64(file) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const s = String(reader.result || "");
          const idx = s.indexOf(",");
          resolve(idx >= 0 ? s.slice(idx + 1) : s);
        };
        reader.onerror = () => reject(reader.error || new Error("\u8BFB\u53D6\u6587\u4EF6\u5931\u8D25"));
        reader.readAsDataURL(file);
      });
    }
    async function handleMeshFile(file) {
      if (!file) return;
      if (file.size > 30 * 1024 * 1024) {
        setStatus("3D \u6A21\u578B\u6587\u4EF6\u8D85\u8FC7 30MB \u9650\u5236\uFF0C\u8BF7\u5148\u51CF\u9762\u540E\u4E0A\u4F20", "err");
        return;
      }
      const b64 = await readFileAsBase64(file);
      state.aiUploadMeshB64 = b64;
      state.aiUploadMeshName = file.name;
      $("aiMeshDropLabel").textContent = `\u5DF2\u9009: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      $("btnClearMesh").hidden = false;
      $("aiProvider").value = "file";
      $("aiMeshPathField").hidden = false;
      setStatus(`\u5DF2\u8F7D\u5165\u672C\u5730 3D \u6A21\u578B: ${file.name}`, "ok");
    }
    async function handleImgFile(file) {
      if (!file) return;
      const b64 = await readFileAsBase64(file);
      state.aiUploadImgB64 = b64;
      state.aiUploadImgName = file.name;
      $("aiImgDropLabel").textContent = `\u5DF2\u9009: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      $("btnClearImg").hidden = false;
      setStatus(`\u5DF2\u8F7D\u5165\u6982\u5FF5\u56FE: ${file.name}`, "ok");
    }
    $("aiMeshFile").addEventListener("change", (e) => handleMeshFile(e.target.files && e.target.files[0]));
    $("aiImgFile").addEventListener("change", (e) => handleImgFile(e.target.files && e.target.files[0]));
    $("btnClearMesh").addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.aiUploadMeshB64 = "";
      state.aiUploadMeshName = "";
      $("aiMeshFile").value = "";
      $("aiMeshDropLabel").textContent = "\u70B9\u51FB\u9009\u62E9\u6216\u62D6\u5165\u4EFB\u610F 3D \u6A21\u578B\u6587\u4EF6";
      $("btnClearMesh").hidden = true;
    });
    $("btnClearImg").addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.aiUploadImgB64 = "";
      state.aiUploadImgName = "";
      $("aiImgFile").value = "";
      $("aiImgDropLabel").textContent = "\u70B9\u51FB\u9009\u62E9\u53C2\u8003\u6982\u5FF5\u56FE";
      $("btnClearImg").hidden = true;
    });
    const meshDrop = $("aiMeshDrop");
    meshDrop.addEventListener("dragover", (e) => {
      e.preventDefault();
      meshDrop.classList.add("dragover");
    });
    meshDrop.addEventListener("dragleave", () => meshDrop.classList.remove("dragover"));
    meshDrop.addEventListener("drop", (e) => {
      e.preventDefault();
      meshDrop.classList.remove("dragover");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) handleMeshFile(f);
    });
    function applyShellResult(data) {
      updateTelemetry(data.board);
      state.shellAssets.preview = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : "";
      state.shellAssets.draft = data.draft_heatmap_b64 ? `data:image/png;base64,${data.draft_heatmap_b64}` : "";
      state.shellViewerBundle = data.viewer_bundle || null;
      if (state.shellViewerBundle) {
        state.shellView = "3d";
        document.querySelectorAll("[data-shell-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.shellView === "3d")));
        mountViewerBundle($("shellStage"), $("btnZoomShell"), state.shellViewerBundle, "\u5F02\u5F62\u5916\u58F3 3D \u4EA4\u4E92\u9884\u89C8", state.shellAssets.preview);
      } else {
        renderStageImage(
          $("shellStage"),
          $("btnZoomShell"),
          state.shellAssets[state.shellView] || state.shellAssets.preview,
          state.shellView === "draft" ? "\u62D4\u6A21\u89D2\u4E0E\u5012\u6263\u70ED\u529B\u56FE" : "\u5916\u58F3\u4E0E\u88C5\u914D 4 \u89C6\u56FE\u9884\u89C8"
        );
      }
      const okEl = $("kpiShellOk");
      okEl.textContent = data.ok ? "PASS" : "FAIL";
      okEl.className = "kpi-val " + (data.ok ? "ok" : "err");
      $("kpiShellInterf").textContent = `${Number(data.interference_mm3 ?? 0).toFixed(4)} mm\xB3`;
      const dr = data.draft_report || {};
      $("kpiShellUndercut").textContent = dr.undercut_area_ratio != null ? `${(Number(dr.undercut_area_ratio) * 100).toFixed(2)}%` : "--";
      $("kpiShellParting").textContent = dr.recommended_parting_z_mm != null ? `${Number(dr.recommended_parting_z_mm).toFixed(2)} mm` : "--";
      setDeliverables(data.output_dir, data.files);
      setStatus(`\u5916\u58F3\u751F\u6210\u5B8C\u6210: ${data.ok ? "PASS" : "FAIL"} | \u5E72\u6D89 ${Number(data.interference_mm3 ?? 0).toFixed(4)} mm\xB3`, data.ok ? "ok" : "err");
    }
    $("btnRunShell").addEventListener("click", () => runWithBusy($("btnRunShell"), "\u7F16\u8BD1\u5916\u58F3\u4E2D...", async () => {
      setStatus("\u6B63\u5728\u7F16\u8BD1\u53C2\u6570\u5316\u5F02\u5F62\u5916\u58F3\u4E0E\u62D4\u6A21\u89D2\u5206\u6790...");
      setStageLoading($("shellStage"));
      const snapshot = await collectSnapshot({ include3DObj: "auto" });
      const style = $("shellStyle").value;
      const body = {
        snapshot,
        style,
        fastener_type: $("shellFastener").value,
        wall_thickness_mm: Number($("shellWall").value || 2.2),
        clearance_mm: Number($("shellClearance").value || 0.6),
        print_profile: $("shellPrintProfile") ? $("shellPrintProfile").value : "custom",
        plug_overmold_recess: $("shellPlugOvermold") ? $("shellPlugOvermold").checked : true,
        vent_grille: $("shellVent").checked,
        led_windows: $("shellLed").checked,
        auto_parting_z: $("shellAutoParting").checked,
        mold: $("shellMold").checked,
        mold_mode: $("shellMoldMode").value,
        mold_type: $("shellMoldType").value,
        vent_grille_pro: $("shellVentPro") ? $("shellVentPro").checked : false,
        vent_pattern: $("shellVentPattern") ? $("shellVentPattern").value : "louver",
        led_light_tubes: $("shellLedTubes") ? $("shellLedTubes").checked : false,
        battery_door: $("shellBatteryDoor") ? $("shellBatteryDoor").checked : false,
        oring_seal_groove: $("shellOringGroove") ? $("shellOringGroove").checked : false,
        top_engrave_text: $("recEngrave") ? $("recEngrave").value.trim() : "",
        component_overrides: state.componentOverrides || []
      };
      if (style === "custom") {
        body.custom_recipe = buildCustomRecipePayload();
      }
      if (typeof runAsyncJob === "function") {
        await runAsyncJob("gen_form", body, applyShellResult);
      } else {
        applyShellResult(await requestBridge("/api/gen-form", "POST", body));
      }
    }));
    $("btnRunNativeShell").addEventListener("click", () => runWithBusy($("btnRunNativeShell"), "\u7F16\u8BD1 .epcb2...", async () => {
      setStatus("\u6B63\u5728\u751F\u6210\u5609\u7ACB\u521BEDA\u539F\u751F .epcb2 3D \u5916\u58F3\u5E76\u6821\u9A8C...");
      const snapshot = await collectSnapshot();
      const data = await requestBridge("/api/gen-shell", "POST", {
        snapshot,
        shell_type: $("nativeShellType").value,
        validate: true
      });
      updateTelemetry(data.board);
      const banner = $("nativeShellBanner");
      banner.hidden = false;
      const validOk = data.validation_ok === true;
      banner.className = "result-banner " + (validOk ? "ok" : "warn");
      const errDetail = data.validation_summary && data.validation_summary.error ? ` \xB7 ${data.validation_summary.error}` : "";
      banner.textContent = `\u539F\u751F\u58F3 ${data.shell_type} | \u57FA\u51C6\u7EBF=${data.crease_count} \xB7 \u6316\u69FD=${data.slot_count} \xB7 \u6821\u9A8C=${validOk ? "\u901A\u8FC7" : "\u672A\u901A\u8FC7"}${errDetail}`;
      setDeliverables(data.output_dir, data.files);
      setStatus(`\u539F\u751F .epcb2 \u5916\u58F3\u5DF2\u8F93\u51FA: ${data.epcb2_path}`, validOk ? "ok" : "");
    }));
    function applyAiMeshResult(data) {
      updateTelemetry(data.board);
      state.aiAssets.preview = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : "";
      state.aiAssets.draft = data.draft_heatmap_b64 ? `data:image/png;base64,${data.draft_heatmap_b64}` : "";
      state.aiViewerBundle = data.viewer_bundle || null;
      if (state.aiViewerBundle) {
        state.aiView = "3d";
        document.querySelectorAll("[data-ai-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.aiView === "3d")));
        mountViewerBundle($("aiStage"), $("btnZoomAi"), state.aiViewerBundle, "AI 3D \u5851\u58F3\u4EA4\u4E92\u9884\u89C8", state.aiAssets.preview);
      } else {
        renderStageImage(
          $("aiStage"),
          $("btnZoomAi"),
          state.aiAssets[state.aiView] || state.aiAssets.preview,
          state.aiView === "draft" ? "AI 3D \u5851\u58F3\u62D4\u6A21\u70ED\u529B\u56FE" : "AI 3D \u5851\u58F3 4 \u89C6\u56FE\u9884\u89C8"
        );
      }
      $("kpiAiFaces").textContent = String(data.faces_raw ?? "--");
      const wtEl = $("kpiAiWatertight");
      wtEl.textContent = data.raw_watertight ? "\u6C34\u5BC6" : "\u5DF2\u81EA\u52A8\u4FEE\u8865";
      wtEl.className = "kpi-val " + (data.raw_watertight ? "ok" : "warn");
      $("kpiAiInterf").textContent = `${Number(data.interference_mm3 ?? 0).toFixed(4)} mm\xB3`;
      const dr = data.draft_report || {};
      $("kpiAiUndercut").textContent = dr.undercut_area_ratio != null ? `${(Number(dr.undercut_area_ratio) * 100).toFixed(2)}%` : "--";
      setDeliverables(data.output_dir, data.files);
      setStatus(`AI 3D \u5851\u58F3\u7F16\u8BD1\u5B8C\u6210: ${data.ok ? "PASS" : "FAIL"} | \u5E72\u6D89 ${Number(data.interference_mm3 ?? 0).toFixed(4)} mm\xB3`, data.ok ? "ok" : "err");
    }
    $("btnRunAi").addEventListener("click", () => runWithBusy($("btnRunAi"), "\u7F16\u8BD1 AI \u5851\u58F3...", async () => {
      setStatus("\u6B63\u5728\u6267\u884C AI 3D \u7F51\u683C\u4FEE\u8865\u3001\u638F\u7A7A\u5206\u58F3\u4E0E\u5E72\u6D89\u95E8\u7981...");
      setStageLoading($("aiStage"));
      const snapshot = await collectSnapshot({ include3DObj: "auto" });
      const payload = {
        snapshot,
        provider: state.aiUploadMeshB64 ? "file" : $("aiProvider").value,
        up_axis: $("aiUpAxis").value,
        prompt: $("aiPrompt").value,
        endpoint_url: $("aiEndpoint").value.trim() || null,
        rotate_z_deg: Number($("aiRotateZ").value || 0),
        scale: $("aiScale").value ? Number($("aiScale").value) : null,
        fastener_type: $("aiFastener").value,
        wall_thickness_mm: Number($("aiWall").value || 2.2),
        auto_repair_mesh: $("aiRepair").checked,
        auto_parting_z: $("aiAutoParting").checked,
        export_step: $("aiHybridStep").checked,
        export_hybrid_step: $("aiHybridStep").checked,
        component_overrides: state.componentOverrides || []
      };
      if (state.aiUploadMeshB64) {
        payload.mesh_file_b64 = state.aiUploadMeshB64;
        payload.mesh_filename = state.aiUploadMeshName || "upload.glb";
      }
      if (state.aiUploadImgB64) {
        payload.image_b64 = state.aiUploadImgB64;
        payload.image_filename = state.aiUploadImgName || "concept.png";
      }
      if (typeof runAsyncJob === "function") {
        await runAsyncJob("ai_shell", payload, applyAiMeshResult);
      } else {
        applyAiMeshResult(await requestBridge("/api/ai-shell", "POST", payload));
      }
    }));
    async function handleDxfFile(file) {
      if (!file) return;
      if (!file.name.toLowerCase().endsWith(".dxf")) {
        setStatus("\u4EC5\u652F\u6301 .dxf \u6587\u4EF6", "err");
        return;
      }
      if (file.size > 10 * 1024 * 1024) {
        setStatus("DXF \u6587\u4EF6\u8D85\u8FC7 10MB \u9650\u5236", "err");
        return;
      }
      const b64 = await readFileAsBase64(file);
      state.dxfUploadB64 = b64;
      state.dxfUploadName = file.name;
      $("dxfDropLabel").textContent = `\u5DF2\u9009: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      $("btnClearDxf").hidden = false;
      setStatus(`\u5DF2\u8F7D\u5165\u6539\u7248 DXF: ${file.name}`, "ok");
    }
    $("dxfFile").addEventListener("change", (e) => handleDxfFile(e.target.files && e.target.files[0]));
    $("btnClearDxf").addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.dxfUploadB64 = "";
      state.dxfUploadName = "";
      $("dxfFile").value = "";
      $("dxfDropLabel").textContent = "\u70B9\u51FB\u9009\u62E9\u6216\u62D6\u5165\u6539\u7248 .dxf \u6587\u4EF6\uFF08\u6700\u5927 10MB\uFF09";
      $("btnClearDxf").hidden = true;
    });
    const dxfDrop = $("dxfDrop");
    dxfDrop.addEventListener("dragover", (e) => {
      e.preventDefault();
      dxfDrop.classList.add("dragover");
    });
    dxfDrop.addEventListener("dragleave", () => dxfDrop.classList.remove("dragover"));
    dxfDrop.addEventListener("drop", (e) => {
      e.preventDefault();
      dxfDrop.classList.remove("dragover");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) handleDxfFile(f);
    });
    function renderDxfIssues(diff) {
      const list = $("dxfIssueList");
      list.innerHTML = "";
      const holes = diff && diff.hole_changes || [];
      const viols = diff && diff.clearance_violations || [];
      if (holes.length === 0 && viols.length === 0) {
        list.innerHTML = '<li class="empty" style="padding:14px 8px;"><p>\u51E0\u4F55 diff \u4E0E\u51C0\u8DDD\u6821\u9A8C\u5168\u90E8\u901A\u8FC7\uFF0C\u65E0\u5B89\u88C5\u5B54\u53D8\u66F4\u6216\u8FDD\u89C4\u9879\u3002</p></li>';
        return;
      }
      for (const v of viols) {
        const li = document.createElement("li");
        li.className = "issue-item";
        const des = v.designator || "";
        li.innerHTML = `<div class="issue-main"><span class="badge error">${escapeHtml(des || v.net || v.kind)}</span><span class="issue-text">${escapeHtml(v.message)}</span></div><span class="issue-loc">${des ? "\u70B9\u51FB\u5B9A\u4F4D" : `${Number(v.distance_mm || 0).toFixed(2)}mm`}</span>`;
        if (des) li.addEventListener("click", () => locateDesignator(des));
        list.appendChild(li);
      }
      for (const h of holes) {
        const li = document.createElement("li");
        li.className = "issue-item";
        li.style.cursor = "default";
        const dTxt = h.delta_mm ? ` \u0394(${Number(h.delta_mm[0]).toFixed(2)}, ${Number(h.delta_mm[1]).toFixed(2)})mm` : "";
        li.innerHTML = `<div class="issue-main"><span class="badge warning">${escapeHtml(h.kind)}</span><span class="issue-text">\u5B89\u88C5\u5B54 ${escapeHtml(h.hole_id)} \xD8${Number(h.diameter_mm || 0).toFixed(2)}mm${escapeHtml(dTxt)}</span></div>`;
        list.appendChild(li);
      }
    }
    function applyDxfResult(data) {
      const diff = data.diff || {};
      const dw = Number(diff.delta_width_mm || 0);
      const dh = Number(diff.delta_height_mm || 0);
      const holeCount = (diff.hole_changes || []).length;
      const vCount = (diff.clearance_violations || []).length;
      $("kpiDxfDw").textContent = `${dw >= 0 ? "+" : ""}${dw.toFixed(2)} mm`;
      $("kpiDxfDh").textContent = `${dh >= 0 ? "+" : ""}${dh.toFixed(2)} mm`;
      $("kpiDxfHoles").textContent = String(holeCount);
      const vEl = $("kpiDxfViolations");
      vEl.textContent = String(vCount);
      vEl.className = "kpi-val mono " + (vCount > 0 ? "err" : "ok");
      renderDxfIssues(diff);
      state.dxfApplyArgs = data.live_apply_args || null;
      $("btnApplyDxfClone").disabled = !state.dxfApplyArgs;
      state.dxfAssets.cad = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : "";
      state.dxfViewerBundle = data.viewer_bundle || null;
      if (state.dxfView === "3d" && state.dxfViewerBundle) {
        mountViewerBundle($("dxfStage"), $("btnZoomDxf"), state.dxfViewerBundle, "DXF \u6539\u7248 3D \u5939\u5177\u4EA4\u4E92\u9884\u89C8", state.dxfAssets.cad);
      } else if (state.dxfAssets.cad) {
        renderStageImage($("dxfStage"), $("btnZoomDxf"), state.dxfAssets.cad, "DXF \u6539\u7248 4 \u89C6\u56FE\u9884\u89C8");
      }
      setDeliverables(data.output_dir, data.files);
    }
    $("btnRunDxfSync").addEventListener("click", () => runWithBusy($("btnRunDxfSync"), "\u6821\u9A8C DXF \u4E2D...", async () => {
      if (!state.dxfUploadB64) {
        setStatus("\u8BF7\u5148\u62D6\u5165\u6216\u9009\u62E9\u6539\u7248\u540E\u7684 .dxf \u6587\u4EF6", "err");
        return;
      }
      setStatus("\u6B63\u5728\u89E3\u6790\u6539\u7248 DXF\u3001\u6267\u884C\u51C0\u8DDD\u6821\u9A8C\u5E76\u6309\u9700\u91CD\u751F\u6210 3D...");
      if ($("dxfRegen3d").checked) setStageLoading($("dxfStage"));
      const snapshot = await collectSnapshot({ include3DObj: $("dxfRegen3d").checked ? "auto" : false });
      const data = await requestBridge("/api/sync-dxf", "POST", {
        snapshot,
        dxf_b64: state.dxfUploadB64,
        dxf_filename: state.dxfUploadName || "modified_layout.dxf",
        regenerate_3d: $("dxfRegen3d").checked,
        clone_name: $("dxfCloneName").value.trim() || null
      });
      updateTelemetry(data.board);
      applyDxfResult(data);
      const api = getEda();
      if (api && data.highlight_designators && data.highlight_designators.length > 0) {
        try {
          await api.pcb_SelectControl.doCrossProbeSelect(data.highlight_designators, [], [], true, true);
        } catch {
        }
      }
      const vLen = data.diff && data.diff.clearance_violations ? data.diff.clearance_violations.length : 0;
      setStatus(`DXF \u6821\u9A8C\u5B8C\u6210: ${data.ok ? "PASS" : `\u53D1\u73B0 ${vLen} \u9879\u51C0\u8DDD\u8FDD\u89C4`}`, data.ok ? "ok" : "err");
    }));
    $("btnApplyDxfClone").addEventListener("click", () => runWithBusy($("btnApplyDxfClone"), "\u5199\u5165\u514B\u9686\u677F...", async () => {
      const args = state.dxfApplyArgs;
      if (!args) {
        setStatus("\u8BF7\u5148\u6267\u884C DXF \u51C0\u8DDD\u6821\u9A8C", "err");
        return;
      }
      const api = getEda();
      const banner = $("dxfApplyBanner");
      banner.hidden = false;
      if (!api || !api.dmt_Pcb || typeof api.dmt_Pcb.createPcb !== "function") {
        banner.className = "result-banner ok";
        banner.textContent = `\u514B\u9686 PCB \u6570\u636E\u5DF2\u5C31\u7EEA\uFF08${args.pcbName}\uFF09\uFF0C\u8BF7\u5728\u5609\u7ACB\u521BEDA\u5185\u6253\u5F00\u9762\u677F\u4E00\u952E\u5199\u5165`;
        setStatus("\u5F53\u524D\u4E3A\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\uFF0C\u672A\u8FDE\u63A5\u5609\u7ACB\u521BEDA\u753B\u5E03");
        return;
      }
      let curProj = null;
      try {
        curProj = await api.dmt_Project.getCurrentProjectInfo();
      } catch {
      }
      let curPcb = null;
      try {
        if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === "function") {
          curPcb = await api.dmt_Pcb.getCurrentPcbInfo();
        }
      } catch {
      }
      const projectUuid = args.projectUuid || curProj && curProj.uuid || "";
      const dutPcbUuid = args.dutPcbUuid || curPcb && curPcb.uuid || "";
      const existing = await api.dmt_Pcb.getAllPcbsInfo();
      for (const p of existing || []) {
        if (p.name === args.pcbName) {
          if (dutPcbUuid && p.uuid === dutPcbUuid) {
            throw new Error(`REFUSE_DELETE_DUT_PCB: \u62D2\u7EDD\u5220\u9664\u539F DUT PCB (${args.pcbName})`);
          }
          await api.dmt_Pcb.deletePcb(p.uuid);
          if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 6e4);
        }
      }
      const pcbUuid = await api.dmt_Pcb.createPcb();
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 6e4);
      await api.dmt_Pcb.modifyPcbName(pcbUuid, args.pcbName);
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 6e4);
      const tabId = await api.dmt_EditorControl.openDocument(pcbUuid);
      if (tabId) await api.dmt_EditorControl.waitForDocumentReady(tabId, 6e4);
      let poly = api.pcb_MathPolygon.createPolygon(args.outlinePolyFlat);
      if (!poly) poly = api.pcb_MathPolygon.createPolygon(["R", args.outlineRectMil.xLeft, args.outlineRectMil.yTop, args.outlineRectMil.w, args.outlineRectMil.h, 0, 0]);
      await api.pcb_PrimitivePolyline.create("", 11, poly, 10, false);
      for (const pad of args.padsMil || []) {
        const layer = pad.holeMil > 0 ? 12 : pad.layerId === 1 ? 1 : 2;
        await api.pcb_PrimitivePad.create(layer, pad.padNumber, pad.xMil, pad.yMil, 0, ["ELLIPSE", pad.wMil, pad.hMil], pad.net, pad.holeMil > 0 ? ["ROUND", pad.holeMil] : null, 0, 0, 0, true, 0);
      }
      for (const mh of args.holesMil || []) {
        await api.pcb_PrimitivePad.create(12, mh.id, mh.xMil, mh.yMil, 0, ["ELLIPSE", mh.diaMil, mh.diaMil], "", ["ROUND", mh.diaMil], 0, 0, 0, false, 0);
      }
      if (api.pcb_Document && typeof api.pcb_Document.save === "function") {
        try {
          await api.pcb_Document.save();
        } catch {
        }
      } else {
        try {
          await api.dmt_Project.saveProject();
        } catch {
        }
      }
      const drcOk = await api.pcb_Drc.check(true, false, false);
      const drcRaw = await api.pcb_Drc.check(true, false, true);
      const viols = Array.isArray(drcRaw) ? drcRaw.length : 0;
      banner.className = "result-banner " + (drcOk ? "ok" : "warn");
      banner.textContent = `\u5DF2\u5199\u5165\u514B\u9686\u677F ${args.pcbName} | DRC=${drcOk ? "0 \u8FDD\u89C4\u901A\u8FC7" : `${viols} \u9879\u8FDD\u89C4`}`;
      setStatus(`\u514B\u9686 PCB \u5DF2\u65B0\u5EFA: ${args.pcbName}`, drcOk ? "ok" : "err");
    }));
    $("btnCheckBridge").addEventListener("click", refreshTelemetry);
    $("btnRefreshBoard").addEventListener("click", refreshTelemetry);
    $("btnCopyDir").addEventListener("click", () => copyText(state.lastOutputDir, `\u5DF2\u590D\u5236\u8F93\u51FA\u76EE\u5F55: ${state.lastOutputDir}`));
    if ($("btnOpenDir")) {
      $("btnOpenDir").addEventListener("click", async () => {
        if (!state.lastOutputDir) return;
        try {
          await requestBridge("/api/open-dir", "POST", { path: state.lastOutputDir });
          setStatus(`\u5DF2\u6253\u5F00\u8F93\u51FA\u76EE\u5F55: ${state.lastOutputDir}`, "ok");
        } catch (err) {
          setStatus(`\u6253\u5F00\u76EE\u5F55\u5931\u8D25: ${err && err.message ? err.message : String(err)}`, "err");
        }
      });
    }
    if ($("btnCopyServeCmd")) {
      $("btnCopyServeCmd").addEventListener("click", () => copyText("jigcraft serve", "\u5DF2\u590D\u5236\u542F\u52A8\u547D\u4EE4: jigcraft serve"));
    }
    if ($("btnRetryBridge")) {
      $("btnRetryBridge").addEventListener("click", refreshTelemetry);
    }
    const PROFILE_DEFAULTS = {
      fdm_04: { wall: "2.4", clr: "0.6" },
      jlc_sla: { wall: "1.8", clr: "0.45" },
      sls_nylon: { wall: "2.0", clr: "0.5" }
    };
    if ($("shellPrintProfile")) {
      $("shellPrintProfile").addEventListener("change", () => {
        const d = PROFILE_DEFAULTS[$("shellPrintProfile").value];
        if (d) {
          if ($("shellWall")) $("shellWall").value = d.wall;
          if ($("shellClearance")) $("shellClearance").value = d.clr;
        }
      });
    }
    async function loadDemoPreset(presetId) {
      const pid = presetId || ($("demoPresetSelect") ? $("demoPresetSelect").value : "demo_single");
      const data = await requestBridge(`/api/demo-board?preset=${encodeURIComponent(pid)}`, "GET");
      state.standaloneSnapshot = data.dut_ir;
      updateTelemetry(data.board);
      const bName = data.board && data.board.project_name || pid;
      setStatus(`\u5DF2\u8F7D\u5165\u9884\u8BBE\u677F\u5361 (${bName})\uFF0C\u5168\u90E8\u6A21\u5757\u5747\u53EF\u76F4\u63A5\u4F53\u9A8C\u3002`, "ok");
    }
    if ($("btnLoadDemoBoard")) {
      $("btnLoadDemoBoard").addEventListener("click", () => runWithBusy($("btnLoadDemoBoard"), "\u52A0\u8F7D\u4E2D...", async () => {
        await loadDemoPreset();
      }));
    }
    if ($("demoPresetSelect")) {
      $("demoPresetSelect").addEventListener("change", () => {
        if (!getEda()) {
          loadDemoPreset($("demoPresetSelect").value).catch((err) => {
            setStatus(`\u8F7D\u5165\u9884\u8BBE\u5931\u8D25: ${err && err.message ? err.message : String(err)}`, "err");
          });
        }
      });
    }
    if ($("btnImportSnapshot") && $("globalSnapshotInput")) {
      $("btnImportSnapshot").addEventListener("click", () => $("globalSnapshotInput").click());
      $("globalSnapshotInput").addEventListener("change", async (ev) => {
        const file = ev.target.files && ev.target.files[0];
        if (!file) return;
        try {
          const parsed = JSON.parse(await file.text());
          state.standaloneSnapshot = parsed;
          const res = await requestBridge("/api/inspect", "POST", { snapshot: parsed });
          updateTelemetry(res.board);
          setStatus(`\u5DF2\u5BFC\u5165\u677F\u5361\u5FEB\u7167: ${res.project_name || file.name}`, "ok");
        } catch (err) {
          setStatus(`\u5BFC\u5165\u5FEB\u7167\u5931\u8D25: ${err && err.message ? err.message : String(err)}`, "err");
        } finally {
          ev.target.value = "";
        }
      });
    }
    $("btnThemeToggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "dark" ? "light" : "dark");
    });
    function update3DModelStatus(info) {
      state.last3DModelStatus = info || null;
      const el = $("model3dStatusBadge");
      if (!el) return;
      if (!info) {
        el.hidden = true;
        return;
      }
      el.hidden = false;
      el.textContent = info.label || "3D \u72B6\u6001";
      el.title = info.reason || "";
      const isOk = info.mode === "real_3d" || info.mode === "cached_3d";
      const isWarn = info.mode === "fallback_oversize" || info.mode === "fallback_error" || info.mode === "fallback_empty";
      el.className = "model3d-badge" + (isOk ? " ok" : isWarn ? " warn" : "");
    }
    function initBridgeConfigUi() {
      const dlg = $("bridgeConfigDialog");
      const btnOpen = $("btnBridgeConfig");
      const btnClose = $("btnCloseBridgeConfig");
      const btnSave = $("btnSaveBridgeConfig");
      const btnReset = $("btnResetBridgeConfig");
      const input = $("bridgeBaseInput");
      const errEl = $("bridgeConfigErr");
      const lbl = $("bridgeOfflineAddr");
      if (lbl) lbl.textContent = getBridgeBase().replace(/^https?:\/\//, "");
      if (!dlg || !btnOpen) return;
      btnOpen.addEventListener("click", () => {
        if (input) input.value = getBridgeBase();
        if (errEl) errEl.textContent = "";
        if (typeof dlg.showModal === "function") dlg.showModal();
        else dlg.setAttribute("open", "");
      });
      if (btnClose) btnClose.addEventListener("click", () => {
        if (typeof dlg.close === "function") dlg.close();
        else dlg.removeAttribute("open");
      });
      if (btnReset) btnReset.addEventListener("click", () => {
        const defVal = resetBridgeBase();
        if (input) input.value = defVal;
        if (errEl) errEl.textContent = "";
        if (lbl) lbl.textContent = defVal.replace(/^https?:\/\//, "");
        checkBridge();
      });
      if (btnSave) btnSave.addEventListener("click", () => {
        const res = setBridgeBase(input ? input.value : "");
        if (!res.ok) {
          if (errEl) errEl.textContent = res.error || "\u5730\u5740\u683C\u5F0F\u65E0\u6548";
          return;
        }
        if (errEl) errEl.textContent = "";
        if (lbl) lbl.textContent = res.value.replace(/^https?:\/\//, "");
        if (typeof dlg.close === "function") dlg.close();
        else dlg.removeAttribute("open");
        setStatus(`\u5DF2\u5207\u6362\u6865\u63A5\u5730\u5740\u81F3 ${res.value}\uFF0C\u6B63\u5728\u91CD\u65B0\u8FDE\u63A5...`);
        checkBridge();
      });
    }
    initBridgeConfigUi();
    Object.assign(window, {
      update3DModelStatus,
      getBridgeBase,
      activateTab,
      updateTelemetry,
      renderStageImage,
      openLightbox,
      mountViewerBundle,
      applyDxfResult,
      setDeliverables,
      setStatus,
      applyTheme,
      syncCustomRecipeVisibility,
      switchAiMode,
      renderCgTabs,
      renderCgAttempt,
      renderCgCodeBox
    });
    async function fetchRemoteUiHtml() {
      const api = getEda();
      const url = `${getBridgeBase()}/ui?t=${Date.now()}`;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === "function") {
        const resp = await api.sys_ClientUrl.request(url, "GET");
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.text();
      }
      const ctrl = typeof AbortController === "function" ? new AbortController() : null;
      const timer = ctrl ? setTimeout(() => ctrl.abort(), 1500) : null;
      try {
        const resp = await fetch(url, ctrl ? { signal: ctrl.signal, cache: "no-store" } : { cache: "no-store" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.text();
      } finally {
        if (timer) clearTimeout(timer);
      }
    }
    async function bootWithHotReload() {
      const search = window.location.search || "";
      const allowHot = search.includes("dev_hot=1") && !window.__JIGCRAFT_HOT_LOADED__;
      if (allowHot) {
        try {
          const remoteHtml = await fetchRemoteUiHtml();
          const parsed = new DOMParser().parseFromString(remoteHtml, "text/html");
          const remoteStyle = parsed.getElementById("jigcraft-style");
          const remoteScript = parsed.getElementById("jigcraft-app");
          const localStyle = document.getElementById("jigcraft-style");
          const localScript = document.getElementById("jigcraft-app");
          const remoteBodyHtml = parsed.body ? parsed.body.innerHTML : "";
          const changed = remoteScript && (!localScript || remoteScript.textContent !== localScript.textContent || remoteStyle && localStyle && remoteStyle.textContent !== localStyle.textContent || remoteBodyHtml.length !== document.body.innerHTML.length);
          if (changed) {
            window.__JIGCRAFT_HOT_LOADED__ = true;
            window.__JIGCRAFT_HOT_SYNCED__ = true;
            if (remoteStyle && localStyle) {
              localStyle.textContent = remoteStyle.textContent;
            }
            if (parsed.title) {
              document.title = parsed.title;
            }
            const clonedBody = parsed.body.cloneNode(true);
            clonedBody.querySelectorAll("script").forEach((s) => s.remove());
            document.body.innerHTML = clonedBody.innerHTML;
            const nextScript = document.createElement("script");
            nextScript.id = "jigcraft-app";
            nextScript.textContent = remoteScript.textContent;
            document.body.appendChild(nextScript);
            return;
          }
        } catch {
        }
      }
      initTheme();
      restorePrefs();
      await refreshTelemetry();
      if (window.__JIGCRAFT_HOT_SYNCED__) {
        const cur = $("statusMsg").textContent || "";
        setStatus(`${cur} \xB7 \u5DF2\u4ECE\u672C\u5730\u6865\u63A5\u70ED\u52A0\u8F7D\u6700\u65B0\u754C\u9762`, "ok");
      }
    }
    const cancelBtn = $("btnCancelJob");
    if (cancelBtn) {
      cancelBtn.addEventListener("click", async () => {
        if (!activeJobId) return;
        try {
          await requestBridge(`/api/jobs/${activeJobId}/cancel`, "POST", {});
        } catch {
        }
      });
    }
    function renderHeightSummary(summary) {
      const box = $("auditHeightSummary");
      if (!box) return;
      if (!summary || !summary.total) {
        box.hidden = true;
        box.innerHTML = "";
        return;
      }
      box.hidden = false;
      box.innerHTML = [
        `<span class="badge">\u5171 ${summary.total} \u9897</span>`,
        `<span class="badge ok">3D/\u8986\u5199 ${summary.measured || 0}</span>`,
        `<span class="badge" style="color:var(--accent);border-color:var(--accent);">\u7ACB\u521B/\u8BB0\u5FC6\u5E93 ${summary.catalog_or_lcsc || 0}</span>`,
        `<span class="badge">\u5C01\u88C5\u89E3\u6790 ${summary.estimated || 0}</span>`,
        `<span class="badge ${summary.fallback ? "error" : ""}">\u7F3A\u5931\u515C\u5E95 ${summary.fallback || 0}</span>`,
        `<span class="badge ${summary.tht_protrusion_count ? "warning" : ""}">\u901A\u5B54\u7A7F\u811A ${summary.tht_protrusion_count || 0}</span>`
      ].join("");
    }
    function renderUncertainOverrides(items) {
      const card = $("uncertainCompCard");
      const body = $("uncertainCompBody");
      if (!card || !body) return;
      body.innerHTML = "";
      if (!items || items.length === 0) {
        card.hidden = true;
        return;
      }
      card.hidden = false;
      const srcClass = (s) => {
        if (s === "model_3d" || s === "user_override") return "ok";
        if (s === "default_fallback") return "error";
        if (s === "catalog" || s === "lcsc_property" || s === "model_title") return "";
        return "warning";
      };
      for (const c of items) {
        const tr = document.createElement("tr");
        if (c.height_source === "default_fallback") tr.className = "is-fallback";
        tr.dataset.designator = c.designator || "";
        tr.dataset.supplierId = c.supplier_id || "";
        tr.dataset.footprint = c.footprint || "";
        const supTag = c.supplier_id ? `<span class="badge mono">${escapeHtml(c.supplier_id)}</span>` : "";
        tr.innerHTML = `
          <th class="mono"><button type="button" class="btn sm" data-ov-locate="${escapeHtml(c.designator || "")}" title="\u5728\u5609\u7ACB\u521BEDA\u753B\u5E03\u9AD8\u4EAE\u5B9A\u4F4D" style="padding:1px 6px;">${escapeHtml(c.designator || "-")}</button></th>
          <td>${escapeHtml(c.footprint || c.name || "-")} ${supTag} <span class="badge">${escapeHtml(c.semantic_role || "generic")}</span></td>
          <td><span class="badge ${srcClass(c.height_source)}">${escapeHtml(c.height_source || "")}</span></td>
          <td><input type="number" step="0.1" min="0.1" max="120" value="${Number(c.height_mm || 2).toFixed(2)}" data-ov-h style="width:72px;" /></td>
          <td><input type="number" step="0.1" min="0" max="30" value="${Number(c.through_protrusion_mm || 0).toFixed(2)}" data-ov-prot style="width:66px;" title="\u901A\u5B54\u710A\u811A/\u5B9A\u4F4D\u811A\u7A7F\u900F PCB \u80CC\u9762\u4F38\u51FA\u91CF" /></td>
          <td>
            <select data-ov-act>
              <option value="avoid" ${c.keepout_action === "avoid" ? "selected" : ""}>\u666E\u901A\u907F\u8BA9</option>
              <option value="top_cutout" ${c.keepout_action === "top_cutout" ? "selected" : ""}>\u9876\u90E8\u5F00\u7A97</option>
              <option value="side_slot" ${c.keepout_action === "side_slot" ? "selected" : ""}>\u8FB9\u6CBF\u51FA\u7EBF\u69FD</option>
              <option value="no_snap" ${c.keepout_action === "no_snap" ? "selected" : ""}>\u7981\u6B62\u5361\u6263</option>
            </select>
          </td>
        `;
        body.appendChild(tr);
      }
      body.querySelectorAll("[data-ov-locate]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const des = btn.dataset.ovLocate;
          const api = getEda();
          if (api && des && api.pcb_SelectControl && typeof api.pcb_SelectControl.doCrossProbeSelect === "function") {
            try {
              await api.pcb_SelectControl.doCrossProbeSelect([des], [], [], true, true);
              if (api.dmt_EditorControl && typeof api.dmt_EditorControl.zoomToSelectedPrimitives === "function") {
                await api.dmt_EditorControl.zoomToSelectedPrimitives();
              }
              setStatus(`\u5DF2\u5728\u753B\u5E03\u5B9A\u4F4D\u9AD8\u4EAE: ${des}`, "ok");
            } catch {
            }
          } else {
            setStatus(`\u4F4D\u53F7 ${des}\uFF08\u72EC\u7ACB\u9884\u89C8\u6A21\u5F0F\u65E0 EDA \u753B\u5E03\u5B9A\u4F4D\uFF09`, "warn");
          }
        });
      });
    }
    const saveOvBtn = $("btnSaveOverrides");
    if (saveOvBtn) {
      saveOvBtn.addEventListener("click", () => runWithBusy(saveOvBtn, "\u4FDD\u5B58\u4E2D...", async () => {
        const rows = Array.from(document.querySelectorAll("#uncertainCompBody tr"));
        const overrides = rows.map((tr) => ({
          designator: tr.dataset.designator,
          supplier_id: tr.dataset.supplierId || "",
          footprint: tr.dataset.footprint || "",
          height_mm: Number(tr.querySelector("[data-ov-h]").value || 2),
          through_protrusion_mm: Number(tr.querySelector("[data-ov-prot]").value || 0),
          keepout_action: tr.querySelector("[data-ov-act]").value
        })).filter((o) => o.designator);
        state.componentOverrides = overrides;
        const saveToCatalog = $("chkSaveToCatalog") ? $("chkSaveToCatalog").checked : true;
        if (state.auditProjectKey) {
          const r = await requestBridge("/api/component-overrides", "POST", {
            project: state.auditProjectKey,
            overrides,
            save_to_catalog: saveToCatalog
          });
          const catNote = r && r.catalog_updated ? `\uFF0C\u5E76\u8BB0\u5165\u672C\u5730\u5668\u4EF6\u5E93 ${r.catalog_updated} \u952E` : "";
          setStatus(`\u5DF2\u4FDD\u5B58 ${overrides.length} \u6761\u5668\u4EF6\u5C42\u9AD8/\u907F\u8BA9\u8986\u5199${catNote}`, "ok");
        } else {
          setStatus(`\u5DF2\u4FDD\u5B58 ${overrides.length} \u6761\u5668\u4EF6\u9AD8\u5EA6/\u907F\u8BA9\u8986\u5199`, "ok");
        }
      }));
    }
    const exportFabBtn = $("btnExportCarrierFab");
    if (exportFabBtn) {
      exportFabBtn.addEventListener("click", () => runWithBusy(exportFabBtn, "\u5BFC\u51FA\u6253\u677F\u5305...", async () => {
        const stem = (state.lastCarrierStem || state.auditProjectKey || "carrier_pcb").replace(/[^\w-]+/g, "_");
        const payload = { stem };
        if (state.lastCarrierPcbUuid) payload.carrier_pcb_uuid = state.lastCarrierPcbUuid;
        const res = await requestBridge("/api/export-carrier-fab", "POST", payload);
        if (res.output_dir || Array.isArray(res.files) && res.files.length > 0) {
          setDeliverables(res.output_dir || "", res.files || []);
        }
        setStatus(res.ok ? `\u5DF2\u5BFC\u51FA\u6253\u677F\u5305: ${res.zip_path || res.output_dir}` : "\u6253\u677F\u5305\u5BFC\u51FA\u672A\u8FD4\u56DE\u6587\u4EF6", res.ok ? "ok" : "err");
      }));
    }
    const drawer = $("historyDrawer");
    const openHistoryBtn = $("btnOpenHistory");
    const closeHistoryBtn = $("btnCloseHistory");
    const refreshHistoryBtn = $("btnRefreshHistory");
    if (drawer && openHistoryBtn) {
      const openDrawer = async () => {
        if (!drawer.open) drawer.showModal();
        openHistoryBtn.setAttribute("aria-expanded", "true");
        await loadHistoryList();
      };
      const closeDrawer = () => {
        if (drawer.open) drawer.close();
        openHistoryBtn.setAttribute("aria-expanded", "false");
      };
      openHistoryBtn.addEventListener("click", openDrawer);
      if (closeHistoryBtn) closeHistoryBtn.addEventListener("click", closeDrawer);
      drawer.addEventListener("click", (ev) => {
        if (ev.target === drawer) closeDrawer();
      });
      drawer.addEventListener("cancel", (ev) => {
        if (ev.cancelable) {
          ev.preventDefault();
          closeDrawer();
        }
      });
    }
    async function restoreHistoryJob(jobId) {
      try {
        const resp = await requestBridge(`/api/jobs/${encodeURIComponent(jobId)}`, "GET");
        const job = resp.job;
        if (!job || !job.result) {
          setStatus("\u8BE5\u5386\u53F2\u4EFB\u52A1\u6682\u65E0\u53EF\u6062\u590D\u7684\u7ED3\u679C\u6570\u636E\u3002", "warn");
          return;
        }
        if (drawer) drawer.close();
        if (openHistoryBtn) openHistoryBtn.setAttribute("aria-expanded", "false");
        const kind = job.kind;
        const res = job.result;
        if (kind === "multiboard_shell") {
          activateTab("multiboard");
          applyMultiboardResult(res);
        } else if (kind === "gen_form") {
          activateTab("shell");
          applyShellResult(res);
        } else if (kind === "ai_shell") {
          activateTab("ai");
          switchAiMode("mesh");
          applyAiMeshResult(res);
        } else if (kind === "ai_codegen") {
          activateTab("ai");
          switchAiMode("codegen");
          applyCodegenResult(res);
        } else if (kind === "plan_jig") {
          activateTab("jig");
          applyJigResult(res);
        }
        setStatus(`\u5DF2\u6062\u590D\u5386\u53F2\u4EFB\u52A1: ${job.project_name || kind}`, "ok");
      } catch (err) {
        setStatus(`\u6062\u590D\u5386\u53F2\u4EFB\u52A1\u5931\u8D25: ${err && err.message ? err.message : String(err)}`, "err");
      }
    }
    async function loadHistoryList() {
      const list = $("historyList");
      if (!list) return;
      try {
        const res = await requestBridge("/api/jobs", "GET");
        const jobs = res.jobs || [];
        list.innerHTML = jobs.length ? "" : '<p style="font-size:12px;opacity:.7;">\u6682\u65E0\u5386\u53F2\u4EFB\u52A1\u8BB0\u5F55\u3002</p>';
        for (const j of jobs) {
          const card = document.createElement("div");
          card.className = "history-card";
          card.title = j.status === "completed" ? "\u70B9\u51FB\u5C06\u6B64\u5386\u53F2\u4EFB\u52A1\u7ED3\u679C\u6062\u590D\u5230\u5DE5\u4F5C\u53F0" : "";
          const thumbHtml = j.has_thumb ? `<img class="history-thumb" src="${getBridgeBase()}/api/jobs/${encodeURIComponent(j.job_id)}/thumb" alt="\u7F29\u7565\u56FE" />` : `<div class="history-thumb"></div>`;
          const resumeBtn = j.kind === "ai_codegen" && j.attempts_summary && j.attempts_summary.length > 0 ? `<button type="button" class="btn sm" data-resume-job="${escapeHtml(j.job_id)}" data-resume-att="${j.attempts_summary[j.attempts_summary.length - 1].attempt_index}">\u4ECE\u6B64\u8F6E\u5FAE\u8C03</button>` : "";
          card.innerHTML = `
            ${thumbHtml}
            <div style="min-width:0;">
              <div style="font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(j.project_name || j.kind)} \xB7 ${escapeHtml(j.status)}</div>
              <div style="font-size:11px;opacity:.75;">${escapeHtml(j.kind)} \xB7 ${(Number(j.elapsed_ms || 0) / 1e3).toFixed(1)}s</div>
              <div style="display:flex;gap:6px;margin-top:4px;">${resumeBtn}</div>
            </div>
          `;
          if (j.status === "completed") {
            card.addEventListener("click", () => restoreHistoryJob(j.job_id));
          }
          const rBtn = card.querySelector("[data-resume-job]");
          if (rBtn) {
            rBtn.addEventListener("click", async (e) => {
              e.stopPropagation();
              try {
                const snap = await collectSnapshot({ include3DObj: "auto" });
                if (drawer) drawer.close();
                if (openHistoryBtn) openHistoryBtn.setAttribute("aria-expanded", "false");
                activateTab("ai");
                switchAiMode("codegen");
                setStageLoading($("aiStage"));
                setStatus("\u6B63\u5728\u4ECE\u5386\u53F2\u8F6E\u6B21\u7EE7\u7EED\u5FAE\u8C03...");
                await runAsyncJob("ai_codegen", {
                  snapshot: snap,
                  resume_from_job_id: rBtn.dataset.resumeJob,
                  resume_attempt_index: Number(rBtn.dataset.resumeAtt || 1)
                }, applyCodegenResult);
              } catch (err) {
                setStatus(`\u5FAE\u8C03\u542F\u52A8\u5931\u8D25: ${err && err.message ? err.message : String(err)}`, "err");
              }
            });
          }
          list.appendChild(card);
        }
      } catch {
        list.innerHTML = '<p style="font-size:12px;opacity:.7;">\u65E0\u6CD5\u52A0\u8F7D\u5386\u53F2\u4EFB\u52A1\u3002</p>';
      }
    }
    if (refreshHistoryBtn) refreshHistoryBtn.addEventListener("click", loadHistoryList);
    const MB_PALETTE = ["#10b981", "#3b82f6", "#f59e0b", "#8b5cf6", "#ec4899"];
    const mbState = {
      boards: [],
      lastReport: null,
      viewerBundle: null,
      assets: { exploded: "", preview: "" },
      bomRows: [],
      view: "3d"
    };
    function mbRenderBoards() {
      const list = $("mbBoardList");
      if (!list) return;
      if (!mbState.boards.length) {
        list.innerHTML = `<div class="empty" style="padding:18px 8px;"><p>\u70B9\u51FB\u300C\u52A0\u8F7D\u6F14\u793A\u53CC\u677F\u300D\u5FEB\u901F\u4F53\u9A8C\uFF0C\u6216\u4ECE\u5F53\u524D\u5DE5\u7A0B\u52A0\u5165\u591A\u5757 PCB\u3002</p></div>`;
        return;
      }
      list.innerHTML = "";
      mbState.boards.forEach((b, idx) => {
        const card = document.createElement("div");
        card.className = "mb-board-card";
        const dotCol = MB_PALETTE[idx % MB_PALETTE.length];
        const mate = b.mate || { kind: "auto_hole_match", standoff_mm: 8, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false };
        const isFirst = idx === 0;
        const sizeLabel = b.dut_ir && b.dut_ir.outline ? `${Number(b.dut_ir.outline.width_mm).toFixed(0)}\xD7${Number(b.dut_ir.outline.height_mm).toFixed(0)}mm` : b.snapshot && (b.snapshot.projectName || b.snapshot.project_name) ? b.snapshot.projectName || b.snapshot.project_name : "PCB";
        card.innerHTML = `
          <div class="mb-board-head">
            <span class="mb-board-title">
              <span class="mb-layer-dot" style="background:${dotCol};"></span>
              <span>${idx + 1}. ${escapeHtml(b.label || b.board_id)}</span>
              <span class="mono" style="font-size:10.5px;opacity:.7;">(${escapeHtml(sizeLabel)})</span>
            </span>
            <span style="display:inline-flex;gap:4px;">
              <button type="button" class="btn sm" data-mb-up="${idx}" ${isFirst ? "disabled" : ""}>\u4E0A\u79FB</button>
              <button type="button" class="btn sm" data-mb-down="${idx}" ${idx === mbState.boards.length - 1 ? "disabled" : ""}>\u4E0B\u79FB</button>
              <button type="button" class="btn sm" data-mb-del="${idx}">\u79FB\u9664</button>
            </span>
          </div>
          <div class="mb-board-grid">
            <label class="mb-field">\u89D2\u8272
              <select data-mb-field="role" data-idx="${idx}">
                <option value="main" ${b.role === "main" ? "selected" : ""}>\u4E3B\u677F</option>
                <option value="daughter" ${b.role === "daughter" ? "selected" : ""}>\u6269\u5C55\u5B50\u677F</option>
                <option value="display_top" ${b.role === "display_top" ? "selected" : ""}>\u663E\u793A\u9876\u677F</option>
                <option value="power_bottom" ${b.role === "power_bottom" ? "selected" : ""}>\u7535\u6E90\u5E95\u677F</option>
                <option value="sensor" ${b.role === "sensor" ? "selected" : ""}>\u4F20\u611F\u5C0F\u677F</option>
              </select>
            </label>
            <label class="mb-field">\u56FA\u5B9A\u65B9\u5F0F
              <select data-mb-field="mount_target" data-idx="${idx}">
                <option value="bottom_shell" ${b.mount_target === "bottom_shell" ? "selected" : ""}>\u9501\u5E95\u58F3</option>
                <option value="standoff_stack" ${b.mount_target === "standoff_stack" ? "selected" : ""}>\u94DC\u67F1/\u9636\u68AF\u67F1</option>
                <option value="top_shell" ${b.mount_target === "top_shell" ? "selected" : ""}>\u9501\u4E0A\u76D6</option>
              </select>
            </label>
            ${isFirst ? "" : `
            <label class="mb-field">\u5BF9\u9F50\u65B9\u5F0F
              <select data-mb-mate="kind" data-idx="${idx}">
                <option value="auto_hole_match" ${mate.kind === "auto_hole_match" ? "selected" : ""}>\u5B54\u4F4D\u81EA\u52A8\u914D\u5BF9</option>
                <option value="center_offset" ${mate.kind === "center_offset" ? "selected" : ""}>\u4E2D\u5FC3\u504F\u79FB\u5BF9\u9F50</option>
              </select>
            </label>
            <label class="mb-field">\u94DC\u67F1\u9AD8(mm)
              <input type="number" step="0.5" min="1" max="120" data-mb-mate="standoff_mm" data-idx="${idx}" value="${mate.standoff_mm ?? 8}" />
            </label>
            <label class="mb-field">\u677F\u95F4\u4E92\u8054
              <select data-mb-mate="interconnect_kind" data-idx="${idx}">
                <option value="none" ${(mate.interconnect_kind || "none") === "none" ? "selected" : ""}>\u7EAF\u72EC\u7ACB\u94DC\u67F1</option>
                <option value="pin_header_254_11mm" ${mate.interconnect_kind === "pin_header_254_11mm" ? "selected" : ""}>2.54\u6392\u9488+\u6392\u6BCD(11mm)</option>
                <option value="smd_female_254_8p5mm" ${mate.interconnect_kind === "smd_female_254_8p5mm" ? "selected" : ""}>\u8D34\u7247\u6392\u6BCD(8.5mm)</option>
                <option value="b2b_low_profile_5mm" ${mate.interconnect_kind === "b2b_low_profile_5mm" ? "selected" : ""}>\u4F4E\u77EEB2B(5mm)</option>
                <option value="custom" ${mate.interconnect_kind === "custom" ? "selected" : ""}>\u81EA\u5B9A\u4E49\u5408\u9AD8</option>
              </select>
            </label>
            ${mate.interconnect_kind === "custom" ? `
            <label class="mb-field">\u4E92\u8054\u5B9A\u9AD8(mm)
              <input type="number" step="0.5" min="1" max="80" data-mb-mate="interconnect_height_mm" data-idx="${idx}" value="${mate.interconnect_height_mm ?? 11}" />
            </label>` : ""}
            <label class="mb-field">\u0394X / \u0394Y (mm)
              <span style="display:flex;gap:3px;">
                <input type="number" step="1" data-mb-mate="dx_mm" data-idx="${idx}" value="${mate.dx_mm ?? 0}" style="width:50%;" aria-label="X\u504F\u79FB" />
                <input type="number" step="1" data-mb-mate="dy_mm" data-idx="${idx}" value="${mate.dy_mm ?? 0}" style="width:50%;" aria-label="Y\u504F\u79FB" />
              </span>
            </label>
            <label class="mb-field">\u65CB\u8F6C(\xB0)
              <input type="number" step="90" data-mb-mate="rot_z_deg" data-idx="${idx}" value="${mate.rot_z_deg ?? 0}" />
            </label>
            <label style="display:inline-flex;align-items:center;gap:4px;font-size:11px;padding-bottom:4px;cursor:pointer;">
              <input type="checkbox" data-mb-mate="flip_180" data-idx="${idx}" ${mate.flip_180 ? "checked" : ""} />\u7FFB\u8F6C180\xB0
            </label>`}
          </div>
        `;
        list.appendChild(card);
      });
      list.querySelectorAll("[data-mb-del]").forEach((el) => el.addEventListener("click", () => {
        mbState.boards.splice(Number(el.dataset.mbDel), 1);
        mbRenderBoards();
      }));
      list.querySelectorAll("[data-mb-up]").forEach((el) => el.addEventListener("click", () => {
        const i = Number(el.dataset.mbUp);
        if (i > 0) {
          [mbState.boards[i - 1], mbState.boards[i]] = [mbState.boards[i], mbState.boards[i - 1]];
          mbRenderBoards();
        }
      }));
      list.querySelectorAll("[data-mb-down]").forEach((el) => el.addEventListener("click", () => {
        const i = Number(el.dataset.mbDown);
        if (i < mbState.boards.length - 1) {
          [mbState.boards[i + 1], mbState.boards[i]] = [mbState.boards[i], mbState.boards[i + 1]];
          mbRenderBoards();
        }
      }));
      list.querySelectorAll("[data-mb-field]").forEach((el) => el.addEventListener("change", () => {
        mbState.boards[Number(el.dataset.idx)][el.dataset.mbField] = el.value;
      }));
      list.querySelectorAll("[data-mb-mate]").forEach((el) => el.addEventListener("change", () => {
        const b = mbState.boards[Number(el.dataset.idx)];
        if (!b.mate) b.mate = { kind: "auto_hole_match", standoff_mm: 8, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false };
        const key = el.dataset.mbMate;
        if (key === "flip_180") b.mate[key] = el.checked;
        else if (["standoff_mm", "dx_mm", "dy_mm", "rot_z_deg", "interconnect_height_mm"].includes(key)) b.mate[key] = Number(el.value || 0);
        else b.mate[key] = el.value;
        if (key === "interconnect_kind") mbRenderBoards();
      }));
    }
    function mbBuildPayload() {
      return {
        assembly_name: ($("mbAssemblyName") ? $("mbAssemblyName").value.trim() : "") || "MultiBoard_Stack",
        safety_margin_mm: Number($("mbMargin") && $("mbMargin").value || 1),
        style: $("mbStyle") && $("mbStyle").value || "box_rounded",
        fastener_type: $("mbFastener") && $("mbFastener").value || "m2_insert",
        print_profile: $("mbPrintProfile") && $("mbPrintProfile").value || "custom",
        auto_fix_standoff: $("mbAutoFixStandoff") ? $("mbAutoFixStandoff").checked : false,
        boards: mbState.boards.map((b, idx) => ({
          board_id: b.board_id || `board_${idx}`,
          label: b.label || b.board_id || `board_${idx}`,
          role: b.role || (idx === 0 ? "main" : "daughter"),
          mount_target: b.mount_target || (idx === 0 ? "bottom_shell" : "standoff_stack"),
          ...b.dut_ir ? { dut_ir: b.dut_ir } : { snapshot: b.snapshot },
          mate: idx === 0 ? null : {
            ...b.mate || { kind: "auto_hole_match", standoff_mm: 8, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false },
            ref_board_id: mbState.boards[idx - 1] && mbState.boards[idx - 1].board_id || void 0
          }
        }))
      };
    }
    function mbRenderReport(rep, interfMm3) {
      mbState.lastReport = rep;
      const stEl = $("kpiMbStatus");
      if (stEl) {
        stEl.textContent = rep.ok ? "PASS" : "FAIL";
        stEl.className = "kpi-val " + (rep.ok ? "ok" : "err");
      }
      const gaps = rep.layer_gaps || [];
      if ($("kpiMbMinClr")) $("kpiMbMinClr").textContent = gaps.length ? `${Math.min(...gaps.map((g) => Number(g.min_clearance_mm))).toFixed(2)} mm` : "--";
      const maxRec = gaps.length ? Math.max(...gaps.map((g) => Number(g.recommended_commercial_standoff_mm))) : null;
      if ($("kpiMbRecStandoff")) $("kpiMbRecStandoff").textContent = maxRec != null ? `${maxRec.toFixed(0)} mm` : "--";
      if ($("kpiMbInterf")) $("kpiMbInterf").textContent = interfMm3 != null ? `${Number(interfMm3).toFixed(4)} mm\xB3` : "--";
      const needsStandoffUpdate = (g) => Number(g.min_clearance_mm) < 0 || g.interconnect_kind && g.interconnect_kind !== "none" && Math.abs(Number(g.current_standoff_mm) - Number(g.recommended_commercial_standoff_mm)) > 0.05;
      if ($("btnMbApplyRecommended")) $("btnMbApplyRecommended").disabled = !gaps.some(needsStandoffUpdate);
      const clList = $("mbClashList");
      if (clList) {
        clList.innerHTML = "";
        const clashes = rep.clashes || [];
        if (clashes.length) {
          for (const c of clashes) {
            const li = document.createElement("li");
            li.className = "issue-item error";
            li.innerHTML = `<span class="badge error">\u78B0\u649E</span><span>${escapeHtml(c.suggestion)} (\u4F59\u91CF ${Number(c.clearance_mm).toFixed(2)}mm)</span>`;
            clList.appendChild(li);
          }
        } else {
          const li = document.createElement("li");
          li.className = "issue-item";
          li.innerHTML = `<span class="badge ok">\u901A\u8FC7</span><span>${rep.board_count} \u5757 PCB \u677F\u95F4\u51C0\u7A7A\u5B89\u5168\uFF0C\u5171\u89C4\u5212 ${(rep.standoffs || []).length} \u6839\u94DC\u67F1/\u652F\u6491\u67F1\u3002</span>`;
          clList.appendChild(li);
        }
        for (const lg of gaps) {
          if (lg.bottleneck_summary) {
            const li = document.createElement("li");
            li.className = "issue-item " + (lg.interconnect_compatible === false ? "error" : "");
            li.innerHTML = `<span class="badge ${lg.interconnect_compatible === false ? "error" : "ok"}">\u5C42\u9AD8</span><span>${escapeHtml(lg.lower_board_id)} \u2192 ${escapeHtml(lg.upper_board_id)}\uFF1A${escapeHtml(lg.bottleneck_summary)}</span>`;
            clList.appendChild(li);
          }
        }
        for (const w of rep.warnings || []) {
          const li = document.createElement("li");
          li.className = "issue-item warning";
          li.innerHTML = `<span class="badge warning">\u63D0\u793A</span><span>${escapeHtml(w)}</span>`;
          clList.appendChild(li);
        }
      }
    }
    function mbRenderBom() {
      const body = $("mbBomBody");
      if (!body) return;
      body.innerHTML = "";
      for (const r of mbState.bomRows || []) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${escapeHtml(r.item)}</td><td>${escapeHtml(r.category)}</td><td class="mono">${escapeHtml(r.spec)}</td><td class="mono">${escapeHtml(r.qty)}</td><td class="mono">${escapeHtml(r.est_mass_g)}</td><td>${escapeHtml(r.notes)}</td>`;
        body.appendChild(tr);
      }
    }
    function mbRefreshStage() {
      const stage = $("mbStage");
      const bomWrap = $("mbBomWrap");
      const zoomBtn = $("btnZoomMb");
      if (!stage) return;
      document.querySelectorAll("[data-mb-view]").forEach((btn) => {
        btn.setAttribute("aria-pressed", btn.dataset.mbView === mbState.view ? "true" : "false");
      });
      if (mbState.view === "bom") {
        stage.hidden = true;
        if (bomWrap) bomWrap.hidden = false;
        if (zoomBtn) zoomBtn.disabled = true;
        mbRenderBom();
        return;
      }
      stage.hidden = false;
      if (bomWrap) bomWrap.hidden = true;
      if (mbState.view === "align2d") {
        if (zoomBtn) zoomBtn.disabled = true;
        const curTheme = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
        mountMultiBoardAlignCanvas(stage, {
          boards: mbState.boards,
          theme: curTheme,
          onPoseChange: (idx, dx, dy) => {
            if (mbState.boards[idx]) {
              if (!mbState.boards[idx].mate) mbState.boards[idx].mate = {};
              mbState.boards[idx].mate.dx_mm = dx;
              mbState.boards[idx].mate.dy_mm = dy;
              mbState.boards[idx].mate.kind = "offset_from_anchor";
            }
          }
        });
        return;
      }
      if (mbState.view === "3d" && mbState.viewerBundle) {
        mountViewerBundle(stage, zoomBtn, mbState.viewerBundle, "\u591A\u677F\u53E0\u5C42 3D \u4EA4\u4E92\u9884\u89C8", mbState.assets.exploded);
      } else {
        const src = mbState.assets[mbState.view] || mbState.assets.exploded || mbState.assets.preview;
        if (src) {
          renderStageImage(stage, zoomBtn, src, mbState.view === "preview" ? "\u591A\u677F 2x2 \u5DE5\u7A0B\u56FE" : "\u591A\u677F\u5206\u5C42\u88C5\u914D\u7206\u70B8\u56FE");
        }
      }
    }
    document.querySelectorAll("[data-mb-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        mbState.view = btn.dataset.mbView;
        mbRefreshStage();
      });
    });
    if ($("btnMbLoadDemo")) $("btnMbLoadDemo").addEventListener("click", () => runWithBusy($("btnMbLoadDemo"), "\u52A0\u8F7D\u4E2D...", async () => {
      const data = await requestBridge("/api/multiboard/demo", "GET");
      mbState.boards = data.boards || [];
      if ($("mbAssemblyName") && data.assembly_name) $("mbAssemblyName").value = data.assembly_name;
      mbRenderBoards();
      setStatus(`\u5DF2\u52A0\u8F7D\u6F14\u793A\u53CC\u677F (${mbState.boards.length} \u5757 PCB)\uFF0C\u53EF\u70B9\u51FB\u300C\u677F\u95F4\u9632\u649E\u4F53\u68C0\u300D\u6216\u300C\u751F\u6210\u591A\u677F\u5916\u58F3\u300D\u3002`, "ok");
    }));
    if ($("btnMbAddCurrent")) $("btnMbAddCurrent").addEventListener("click", () => runWithBusy($("btnMbAddCurrent"), "\u91C7\u96C6\u4E2D...", async () => {
      const snap = await collectSnapshot({ include3DObj: "auto" });
      const idx = mbState.boards.length;
      const pName = snap.projectName || snap.project_name || `PCB #${idx + 1}`;
      const isIr = Boolean(snap && snap.outline);
      mbState.boards.push({
        board_id: `board_${idx}_${String(pName).replace(/[^\w-]/g, "_").slice(0, 18)}`,
        label: pName,
        role: idx === 0 ? "main" : "daughter",
        mount_target: idx === 0 ? "bottom_shell" : "standoff_stack",
        ...isIr ? { dut_ir: snap } : { snapshot: snap },
        mate: idx === 0 ? null : { kind: "auto_hole_match", standoff_mm: 8, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false }
      });
      mbRenderBoards();
      setStatus(`\u5DF2\u5C06\u300C${pName}\u300D\u52A0\u5165\u53E0\u5C42\u6E05\u5355\uFF08\u5171 ${mbState.boards.length} \u5757\uFF09\u3002`, "ok");
    }));
    if ($("btnMbScanProject")) $("btnMbScanProject").addEventListener("click", () => runWithBusy($("btnMbScanProject"), "\u626B\u63CF\u4E2D...", async () => {
      const api = getEda();
      if (!api || !api.dmt_Pcb || !api.dmt_Pcb.getAllPcbsInfo) {
        setStatus("\u8BF7\u5728\u5609\u7ACB\u521BEDA\u4E13\u4E1A\u7248\u5BA2\u6237\u7AEF\u5185\u6253\u5F00\u5DE5\u7A0B\u540E\u4F7F\u7528\u300C\u626B\u63CF\u5DE5\u7A0B\u5168\u90E8 PCB\u300D\uFF0C\u6216\u70B9\u51FB\u300C\u5BFC\u5165\u5FEB\u7167 JSON / \u52A0\u8F7D\u6F14\u793A\u53CC\u677F\u300D\u3002", "err");
        return;
      }
      const allPcbs = await api.dmt_Pcb.getAllPcbsInfo();
      const pcbs = (allPcbs || []).filter((info) => !/^(JigCarrier_|SyncRoundtrip_)|_Clone$/i.test(String(info.name || "")));
      if (!pcbs.length) {
        setStatus("\u5F53\u524D\u5DE5\u7A0B\u672A\u53D1\u73B0\u53EF\u7528\u4E8E\u53E0\u5C42\u7684\u771F\u5B9E PCB \u6587\u6863\uFF08\u5DF2\u81EA\u52A8\u8FC7\u6EE4\u8F7D\u677F/\u514B\u9686\u677F\uFF09\u3002", "err");
        return;
      }
      let added = 0;
      for (const info of pcbs) {
        const uuid = info.uuid || info.pcbUuid;
        if (uuid && api.dmt_EditorControl && api.dmt_EditorControl.openDocument) {
          const tabId = await api.dmt_EditorControl.openDocument(uuid);
          if (tabId && typeof api.dmt_EditorControl.waitForDocumentReady === "function") {
            await api.dmt_EditorControl.waitForDocumentReady(tabId, 6e4);
          } else {
            await new Promise((r) => setTimeout(r, 400));
          }
        }
        const snap = await collectSnapshot({ include3DObj: "auto" });
        const idx = mbState.boards.length;
        const pName = info.name || snap.projectName || snap.project_name || `PCB #${idx + 1}`;
        mbState.boards.push({
          board_id: `board_${idx}_${String(pName).replace(/[^\w-]/g, "_").slice(0, 18)}`,
          label: pName,
          role: idx === 0 ? "main" : "daughter",
          mount_target: idx === 0 ? "bottom_shell" : "standoff_stack",
          snapshot: snap,
          mate: idx === 0 ? null : { kind: "auto_hole_match", standoff_mm: 8, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false }
        });
        added += 1;
      }
      mbRenderBoards();
      setStatus(`\u5DF2\u626B\u63CF\u5E76\u52A0\u5165\u5DE5\u7A0B\u5185 ${added} \u5757\u771F\u5B9E PCB\uFF08\u5DF2\u81EA\u52A8\u8DF3\u8FC7\u8F7D\u677F/\u514B\u9686\u677F\uFF09\u3002`, "ok");
    }));
    if ($("btnMbImportJson") && $("mbFileInput")) {
      $("btnMbImportJson").addEventListener("click", () => $("mbFileInput").click());
      $("mbFileInput").addEventListener("change", async (ev) => {
        const files = Array.from(ev.target.files || []);
        for (const f of files) {
          try {
            const parsed = JSON.parse(await f.text());
            const idx = mbState.boards.length;
            const isIr = Boolean(parsed && parsed.outline);
            mbState.boards.push({
              board_id: `board_${idx}_${f.name.replace(/\.json$/i, "").replace(/[^\w-]/g, "_").slice(0, 18)}`,
              label: parsed.project_name || f.name.replace(/\.json$/i, ""),
              role: idx === 0 ? "main" : "daughter",
              mount_target: idx === 0 ? "bottom_shell" : "standoff_stack",
              ...isIr ? { dut_ir: parsed } : { snapshot: parsed },
              mate: idx === 0 ? null : { kind: "auto_hole_match", standoff_mm: 8, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false }
            });
          } catch (err) {
            setStatus(`\u89E3\u6790 ${f.name} \u5931\u8D25: ${err}`, "err");
          }
        }
        ev.target.value = "";
        mbRenderBoards();
        setStatus(`\u5DF2\u5BFC\u5165 ${files.length} \u4E2A\u6587\u4EF6\uFF0C\u5F53\u524D\u53E0\u5C42\u5171 ${mbState.boards.length} \u5757\u677F\u3002`, "ok");
      });
    }
    if ($("btnMbCheck")) $("btnMbCheck").addEventListener("click", () => runWithBusy($("btnMbCheck"), "\u4F53\u68C0\u4E2D...", async () => {
      if (!mbState.boards.length) {
        setStatus("\u8BF7\u5148\u52A0\u5165\u81F3\u5C11 1 \u5757 PCB\uFF08\u6216\u70B9\u51FB\u300C\u52A0\u8F7D\u6F14\u793A\u53CC\u677F\u300D\uFF09\u3002", "err");
        return;
      }
      const data = await requestBridge("/api/multiboard/check", "POST", mbBuildPayload());
      mbRenderReport(data.report, null);
      const hasInterconnectMismatch = (data.report.layer_gaps || []).some(
        (g) => g.interconnect_kind && g.interconnect_kind !== "none" && Math.abs(Number(g.current_standoff_mm) - Number(g.recommended_commercial_standoff_mm)) > 0.05
      );
      if (data.ok && hasInterconnectMismatch) {
        setStatus("\u677F\u95F4\u51C0\u7A7A\u5B89\u5168\uFF0C\u4F46\u5F53\u524D\u94DC\u67F1\u4E0E\u9009\u5B9A\u4E92\u8054\u4EF6\u5408\u9AD8\u4E0D\u4E00\u81F4\uFF0C\u53EF\u70B9\u51FB\u300C\u91C7\u7EB3\u94DC\u67F1\u300D\u4E00\u952E\u5BF9\u9F50\u3002", "warn");
      } else {
        setStatus(data.ok ? "\u677F\u95F4\u9632\u649E\u4F53\u68C0\u901A\u8FC7\uFF1A\u65E0\u5668\u4EF6\u78B0\u649E\u3002" : `\u68C0\u6D4B\u5230 ${(data.report.clashes || []).length} \u5904\u677F\u95F4\u78B0\u649E\uFF0C\u53EF\u70B9\u51FB\u300C\u91C7\u7EB3\u63A8\u8350\u94DC\u67F1\u300D\u3002`, data.ok ? "ok" : "err");
      }
    }));
    if ($("btnMbApplyRecommended")) $("btnMbApplyRecommended").addEventListener("click", () => {
      const rep = mbState.lastReport;
      if (!rep || !rep.layer_gaps) return;
      for (const lg of rep.layer_gaps) {
        const needsUpdate = Number(lg.min_clearance_mm) < 0 || lg.interconnect_kind && lg.interconnect_kind !== "none" && Math.abs(Number(lg.current_standoff_mm) - Number(lg.recommended_commercial_standoff_mm)) > 0.05;
        if (needsUpdate) {
          const target = mbState.boards.find((b) => b.board_id === lg.upper_board_id);
          if (target) {
            if (!target.mate) target.mate = { kind: "auto_hole_match", standoff_mm: lg.recommended_commercial_standoff_mm, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false };
            else target.mate.standoff_mm = lg.recommended_commercial_standoff_mm;
          }
        }
      }
      mbRenderBoards();
      setStatus("\u5DF2\u6309\u63A8\u8350\u6807\u51C6\u94DC\u67F1\u9AD8\u5EA6\u66F4\u65B0\u53E0\u5C42\u53C2\u6570\uFF0C\u8BF7\u91CD\u65B0\u70B9\u51FB\u300C\u677F\u95F4\u9632\u649E\u4F53\u68C0\u300D\u6216\u300C\u751F\u6210\u591A\u677F\u5916\u58F3\u300D\u3002", "ok");
    });
    function applyMultiboardResult(data) {
      const res = data.result || {};
      mbState.assets.exploded = data.exploded_view_png_b64 ? `data:image/png;base64,${data.exploded_view_png_b64}` : "";
      mbState.assets.preview = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : "";
      mbState.viewerBundle = data.viewer_bundle || null;
      mbState.bomRows = data.mechanical_bom_rows || res.mechanical_bom_rows || [];
      if (res.stackup_report) mbRenderReport(res.stackup_report, res.total_interference_volume_mm3);
      mbState.view = mbState.viewerBundle ? "3d" : "exploded";
      mbRefreshStage();
      setDeliverables(data.output_dir, data.files);
      setStatus(`\u591A\u677F\u5916\u58F3\u751F\u6210\u5B8C\u6210: ${data.ok ? "PASS" : "FAIL"} | \u5E72\u6D89 ${Number(res.total_interference_volume_mm3 || 0).toFixed(4)} mm\xB3`, data.ok ? "ok" : "err");
    }
    if ($("btnMbGenerate")) $("btnMbGenerate").addEventListener("click", () => runWithBusy($("btnMbGenerate"), "\u751F\u6210\u4E2D...", async () => {
      if (!mbState.boards.length) {
        setStatus("\u8BF7\u5148\u52A0\u5165\u81F3\u5C11 1 \u5757 PCB\uFF08\u6216\u70B9\u51FB\u300C\u52A0\u8F7D\u6F14\u793A\u53CC\u677F\u300D\uFF09\u3002", "err");
        return;
      }
      const payload = mbBuildPayload();
      if (typeof runAsyncJob === "function") {
        await runAsyncJob("multiboard_shell", payload, applyMultiboardResult);
      } else {
        applyMultiboardResult(await requestBridge("/api/multiboard/generate", "POST", payload));
      }
    }));
    bootWithHotReload();
  }

  // src/panel/main.ts
  bootJigCraftPanel();
})();
