// 2D top-down drag alignment canvas for multi-board stackups (0.5mm snap, Shift=0.1mm)

export interface AlignBoardItem {
  board_id: string;
  label?: string;
  dut_ir?: {
    outline?: {
      bbox_mm?: [number, number, number, number];
      width_mm?: number;
      height_mm?: number;
      points_mm?: [number, number][];
    };
    mounting_holes?: { id?: string; x_mm: number; y_mm: number; diameter_mm?: number }[];
  };
  snapshot?: {
    outline?: {
      bbox_mm?: [number, number, number, number];
      width_mm?: number;
      height_mm?: number;
      points_mm?: [number, number][];
    };
    mounting_holes?: { id?: string; x_mm: number; y_mm: number; diameter_mm?: number }[];
  };
  mate?: {
    kind?: string;
    dx_mm?: number;
    dy_mm?: number;
    rot_z_deg?: number;
    flip_180?: boolean;
  } | null;
}

export interface AlignCanvasOptions {
  boards: AlignBoardItem[];
  theme: 'light' | 'dark';
  onPoseChange: (boardIdx: number, dx: number, dy: number) => void;
}

const LAYER_COLORS = ['#10b981', '#3b82f6', '#f59e0b', '#8b5cf6', '#ec4899'];

function getBoardGeom(b: AlignBoardItem) {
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
  const holes = Array.isArray(src && src.mounting_holes) ? src!.mounting_holes! : [];
  return { bx0, by0, bx1, by1, cx, cy, w, h, holes };
}

function snapValue(val: number, step: number): number {
  return Math.round(val / step) * step;
}

function holeWorldXY(
  h: { x_mm: number; y_mm: number },
  geom: ReturnType<typeof getBoardGeom>,
  dx: number,
  dy: number,
  rotDeg: number,
): [number, number] {
  const lx = Number(h.x_mm) - geom.cx;
  const ly = Number(h.y_mm) - geom.cy;
  const rad = (rotDeg * Math.PI) / 180;
  const ca = Math.cos(rad);
  const sa = Math.sin(rad);
  return [geom.cx + dx + lx * ca - ly * sa, geom.cy + dy + lx * sa + ly * ca];
}

export function mountMultiBoardAlignCanvas(
  container: HTMLElement,
  options: AlignCanvasOptions,
): { dispose: () => void; redraw: () => void } {
  const boards = options.boards || [];
  const isDark = options.theme === 'dark';

  const wrap = document.createElement('div');
  wrap.className = 'mb-align2d-wrap';

  const toolbar = document.createElement('div');
  toolbar.className = 'mb-align2d-toolbar';
  const hud = document.createElement('span');
  hud.className = 'mb-align2d-hud mono';
  hud.textContent = boards.length > 1 ? '拖动上层板调整偏移 (0.5mm 吸附，按住 Shift 0.1mm)' : '请至少添加 2 块 PCB';

  const btnGroup = document.createElement('div');
  btnGroup.style.display = 'inline-flex';
  btnGroup.style.gap = '6px';
  const btnReset = document.createElement('button');
  btnReset.type = 'button';
  btnReset.className = 'btn sm';
  btnReset.textContent = '居中复位 (0,0)';
  const btnFit = document.createElement('button');
  btnFit.type = 'button';
  btnFit.className = 'btn sm';
  btnFit.textContent = '适应画布';
  btnGroup.appendChild(btnReset);
  btnGroup.appendChild(btnFit);
  toolbar.appendChild(hud);
  toolbar.appendChild(btnGroup);

  const canvas = document.createElement('canvas');
  canvas.className = 'mb-align2d-canvas';
  wrap.appendChild(toolbar);
  wrap.appendChild(canvas);
  container.innerHTML = '';
  container.appendChild(wrap);

  const ctx = canvas.getContext('2d');
  let selectedIdx = boards.length > 1 ? 1 : -1;
  let draggingIdx = -1;
  let dragStartWorldX = 0;
  let dragStartWorldY = 0;
  let dragBaseDx = 0;
  let dragBaseDy = 0;

  let viewScale = 4.0;
  let originX = 0;
  let originY = 0;
  let cssW = 480;
  let cssH = 260;

  function fitView(): void {
    cssW = Math.max(220, canvas.clientWidth || container.clientWidth || 480);
    cssH = Math.max(160, canvas.clientHeight || (container.clientHeight - 38) || 260);
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    boards.forEach((b, idx) => {
      const g = getBoardGeom(b);
      const dx = idx === 0 ? 0 : Number((b.mate && b.mate.dx_mm) || 0);
      const dy = idx === 0 ? 0 : Number((b.mate && b.mate.dy_mm) || 0);
      minX = Math.min(minX, g.bx0 + dx);
      minY = Math.min(minY, g.by0 + dy);
      maxX = Math.max(maxX, g.bx1 + dx);
      maxY = Math.max(maxY, g.by1 + dy);
    });
    if (!Number.isFinite(minX)) {
      minX = 0; minY = 0; maxX = 60; maxY = 40;
    }
    const spanX = Math.max(20, maxX - minX + 20);
    const spanY = Math.max(20, maxY - minY + 20);
    viewScale = Math.min(cssW / spanX, cssH / spanY) * 0.88;
    const midX = 0.5 * (minX + maxX);
    const midY = 0.5 * (minY + maxY);
    originX = cssW * 0.5 - midX * viewScale;
    originY = cssH * 0.5 + midY * viewScale;
  }

  function worldToScreen(wx: number, wy: number): [number, number] {
    return [originX + wx * viewScale, originY - wy * viewScale];
  }

  function screenToWorld(sx: number, sy: number): [number, number] {
    return [(sx - originX) / viewScale, (originY - sy) / viewScale];
  }

  function countAlignedHoles(targetIdx: number): { aligned: number; coords: [number, number][] } {
    if (boards.length < 2 || targetIdx <= 0) return { aligned: 0, coords: [] };
    const anchor = boards[0];
    const target = boards[targetIdx];
    const g0 = getBoardGeom(anchor);
    const g1 = getBoardGeom(target);
    const dx = Number((target.mate && target.mate.dx_mm) || 0);
    const dy = Number((target.mate && target.mate.dy_mm) || 0);
    const rot = Number((target.mate && target.mate.rot_z_deg) || 0);
    const coords: [number, number][] = [];
    for (const h1 of g1.holes) {
      const [wx1, wy1] = holeWorldXY(h1, g1, dx, dy, rot);
      const hit = g0.holes.some((h0) => Math.hypot(wx1 - h0.x_mm, wy1 - h0.y_mm) <= 0.35);
      if (hit) coords.push([wx1, wy1]);
    }
    return { aligned: coords.length, coords };
  }

  function redraw(): void {
    if (!ctx) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    cssW = Math.max(220, canvas.clientWidth || container.clientWidth || 480);
    cssH = Math.max(160, canvas.clientHeight || (container.clientHeight - 38) || 260);
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Background
    ctx.fillStyle = isDark ? '#0f172a' : '#f8fafc';
    ctx.fillRect(0, 0, cssW, cssH);

    // 5mm grid
    const [wxMin, wyMax] = screenToWorld(0, 0);
    const [wxMax, wyMin] = screenToWorld(cssW, cssH);
    const step = 5;
    ctx.lineWidth = 1;
    ctx.strokeStyle = isDark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)';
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

    // Draw boards bottom-to-top
    let totalAligned = 0;
    const alignedRings: [number, number][] = [];

    boards.forEach((b, idx) => {
      const g = getBoardGeom(b);
      const dx = idx === 0 ? 0 : Number((b.mate && b.mate.dx_mm) || 0);
      const dy = idx === 0 ? 0 : Number((b.mate && b.mate.dy_mm) || 0);
      const rotDeg = idx === 0 ? 0 : Number((b.mate && b.mate.rot_z_deg) || 0);
      const color = LAYER_COLORS[idx % LAYER_COLORS.length];

      const [scx, scy] = worldToScreen(g.cx + dx, g.cy + dy);
      ctx.save();
      ctx.translate(scx, scy);
      ctx.rotate((-rotDeg * Math.PI) / 180);
      const rw = g.w * viewScale;
      const rh = g.h * viewScale;

      ctx.fillStyle = idx === 0
        ? (isDark ? 'rgba(16,185,129,0.12)' : 'rgba(16,185,129,0.10)')
        : `${color}22`;
      ctx.strokeStyle = color;
      ctx.lineWidth = idx === selectedIdx ? 2.4 : 1.6;
      if (idx === 0) ctx.setLineDash([6, 4]);
      ctx.fillRect(-rw * 0.5, -rh * 0.5, rw, rh);
      ctx.strokeRect(-rw * 0.5, -rh * 0.5, rw, rh);
      ctx.setLineDash([]);

      // Crosshair at center
      ctx.strokeStyle = `${color}88`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(-6, 0); ctx.lineTo(6, 0);
      ctx.moveTo(0, -6); ctx.lineTo(0, 6);
      ctx.stroke();

      // Label
      ctx.fillStyle = isDark ? '#e2e8f0' : '#0f172a';
      ctx.font = '600 11px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(
        `${idx === 0 ? '基准' : 'L' + (idx + 1)}: ${b.label || b.board_id}`,
        0,
        idx === 0 ? -rh * 0.5 + 14 : rh * 0.5 - 8,
      );
      ctx.restore();

      // Mounting holes
      for (const h of g.holes) {
        const [hx, hy] = holeWorldXY(h, g, dx, dy, rotDeg);
        const [sx, sy] = worldToScreen(hx, hy);
        const radPx = Math.max(3, (Number(h.diameter_mm || 3.0) * 0.5) * viewScale);
        ctx.beginPath();
        ctx.arc(sx, sy, radPx, 0, Math.PI * 2);
        ctx.fillStyle = isDark ? '#0f172a' : '#ffffff';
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

    // Draw emerald concentric alignment rings for matched holes
    for (const [hx, hy] of alignedRings) {
      const [sx, sy] = worldToScreen(hx, hy);
      ctx.beginPath();
      ctx.arc(sx, sy, 9, 0, Math.PI * 2);
      ctx.strokeStyle = '#10b981';
      ctx.lineWidth = 2.0;
      ctx.stroke();
    }

    if (selectedIdx > 0 && boards[selectedIdx]) {
      const b = boards[selectedIdx];
      const dx = Number((b.mate && b.mate.dx_mm) || 0).toFixed(1);
      const dy = Number((b.mate && b.mate.dy_mm) || 0).toFixed(1);
      hud.textContent = `L${selectedIdx + 1} 偏移 ΔX=${dx}mm, ΔY=${dy}mm · 已对齐 ${totalAligned} 组安装孔`;
    } else if (boards.length > 1) {
      hud.textContent = `已对齐 ${totalAligned} 组安装孔 · 拖动任意上层板调整位置`;
    }
  }

  function hitTestBoard(sx: number, sy: number): number {
    const [wx, wy] = screenToWorld(sx, sy);
    for (let idx = boards.length - 1; idx >= 1; idx -= 1) {
      const b = boards[idx];
      const g = getBoardGeom(b);
      const dx = Number((b.mate && b.mate.dx_mm) || 0);
      const dy = Number((b.mate && b.mate.dy_mm) || 0);
      if (wx >= g.bx0 + dx && wx <= g.bx1 + dx && wy >= g.by0 + dy && wy <= g.by1 + dy) {
        return idx;
      }
    }
    return -1;
  }

  function onPointerDown(ev: PointerEvent): void {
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
      canvas.style.cursor = 'grabbing';
      redraw();
    }
  }

  function onPointerMove(ev: PointerEvent): void {
    const rect = canvas.getBoundingClientRect();
    const sx = ev.clientX - rect.left;
    const sy = ev.clientY - rect.top;
    if (draggingIdx < 1) {
      canvas.style.cursor = hitTestBoard(sx, sy) >= 1 ? 'grab' : 'default';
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
    b.mate.kind = 'offset_from_anchor';
    options.onPoseChange(draggingIdx, nextDx, nextDy);
    redraw();
  }

  function onPointerUp(ev: PointerEvent): void {
    if (draggingIdx >= 1) {
      try { canvas.releasePointerCapture(ev.pointerId); } catch { /* ignore */ }
      draggingIdx = -1;
      canvas.style.cursor = 'grab';
      redraw();
    }
  }

  btnReset.addEventListener('click', () => {
    const idx = selectedIdx >= 1 ? selectedIdx : (boards.length > 1 ? 1 : -1);
    if (idx < 1) return;
    if (!boards[idx].mate) boards[idx].mate = {};
    boards[idx].mate!.dx_mm = 0;
    boards[idx].mate!.dy_mm = 0;
    options.onPoseChange(idx, 0, 0);
    fitView();
    redraw();
  });

  btnFit.addEventListener('click', () => {
    fitView();
    redraw();
  });

  canvas.addEventListener('pointerdown', onPointerDown);
  canvas.addEventListener('pointermove', onPointerMove);
  canvas.addEventListener('pointerup', onPointerUp);
  canvas.addEventListener('pointercancel', onPointerUp);

  const ro = typeof ResizeObserver === 'function'
    ? new ResizeObserver(() => {
        fitView();
        redraw();
      })
    : null;
  if (ro) ro.observe(wrap);

  fitView();
  redraw();

  return {
    redraw,
    dispose: () => {
      if (ro) ro.disconnect();
      canvas.removeEventListener('pointerdown', onPointerDown);
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerup', onPointerUp);
      canvas.removeEventListener('pointercancel', onPointerUp);
    },
  };
}
