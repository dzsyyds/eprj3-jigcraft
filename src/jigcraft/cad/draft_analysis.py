"""网格拔模角分析、倒扣（Undercut）检测、最佳分型面 Z 搜索与热力图渲染。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field


class PartingCandidate(BaseModel):
    """单个候选分型面高度评估结果。"""

    z_mm: float
    undercut_area_ratio: float
    low_draft_area_ratio: float
    score: float


class DraftAnalysisReport(BaseModel):
    """拔模角与倒扣分析报告。"""

    parting_z_mm: float
    recommended_parting_z_mm: float
    min_draft_deg: float
    top_safe_area_ratio: float
    bottom_safe_area_ratio: float
    low_draft_area_ratio: float
    undercut_area_ratio: float
    recommended_mold_type: Literal["rigid", "silicone"]
    severity: Literal["pass", "warning", "high_risk"]
    recommendations: list[str] = Field(default_factory=list)
    candidates: list[PartingCandidate] = Field(default_factory=list)
    heatmap_png: str | None = None


def _load_fonts() -> tuple[Any, Any, Any]:
    candidates = [
        ("C:/Windows/Fonts/msyh.ttc", 14),
        ("C:/Windows/Fonts/simhei.ttf", 14),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 13),
        ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 13),
        ("C:/Windows/Fonts/consola.ttf", 14),
        ("C:/Windows/Fonts/segoeui.ttf", 14),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 13),
    ]
    for path, sz in candidates:
        if Path(path).exists():
            try:
                return (
                    ImageFont.truetype(path, sz + 4),
                    ImageFont.truetype(path, sz),
                    ImageFont.truetype(path, max(11, sz - 2)),
                )
            except Exception:
                pass
    d = ImageFont.load_default()
    return d, d, d


def _eval_draft_at_z(
    nz: np.ndarray,
    cz: np.ndarray,
    areas: np.ndarray,
    total_a: float,
    z: float,
    sin_thr: float,
) -> tuple[float, float, float, float]:
    """返回 (top_safe_ratio, bot_safe_ratio, low_draft_ratio, undercut_ratio)。"""
    upper = cz >= z
    lower = ~upper

    top_safe = float(areas[upper & (nz >= sin_thr)].sum()) / total_a
    top_under = float(areas[upper & (nz <= -sin_thr)].sum()) / total_a
    bot_safe = float(areas[lower & (nz <= -sin_thr)].sum()) / total_a
    bot_under = float(areas[lower & (nz >= sin_thr)].sum()) / total_a
    low_draft = float(areas[np.abs(nz) < sin_thr].sum()) / total_a
    undercut = top_under + bot_under
    return top_safe, bot_safe, low_draft, undercut


def analyze_mesh_draft(
    mesh: trimesh.Trimesh,
    parting_z_mm: float | None = None,
    *,
    min_draft_deg: float = 2.0,
    search_steps: int = 15,
) -> DraftAnalysisReport:
    """向量化分析网格在给定/推荐分型面 Z 处的拔模角与倒扣面积占比。"""
    if len(mesh.faces) == 0:
        return DraftAnalysisReport(
            parting_z_mm=float(parting_z_mm or 0.0),
            recommended_parting_z_mm=float(parting_z_mm or 0.0),
            min_draft_deg=float(min_draft_deg),
            top_safe_area_ratio=0.0,
            bottom_safe_area_ratio=0.0,
            low_draft_area_ratio=0.0,
            undercut_area_ratio=0.0,
            recommended_mold_type="silicone",
            severity="high_risk",
            recommendations=["网格为空，无法执行拔模角分析。"],
        )

    nz = np.asarray(mesh.face_normals[:, 2], dtype=np.float64)
    areas = np.asarray(mesh.area_faces, dtype=np.float64)
    total_a = max(float(areas.sum()), 1e-9)
    cz = np.asarray(mesh.triangles_center[:, 2], dtype=np.float64)
    sin_thr = math.sin(math.radians(max(0.1, float(min_draft_deg))))

    z_min = float(mesh.bounds[0, 2])
    z_max = float(mesh.bounds[1, 2])
    height = max(z_max - z_min, 1e-6)
    n_steps = max(3, int(search_steps))
    z_grid = np.linspace(z_min + 0.15 * height, z_max - 0.15 * height, n_steps)

    candidates: list[PartingCandidate] = []
    best_cand: PartingCandidate | None = None
    for z_val in z_grid:
        zf = float(z_val)
        _, _, low_r, under_r = _eval_draft_at_z(nz, cz, areas, total_a, zf, sin_thr)
        score = under_r * 3.0 + low_r * 0.5
        cand = PartingCandidate(
            z_mm=round(zf, 3),
            undercut_area_ratio=round(under_r, 5),
            low_draft_area_ratio=round(low_r, 5),
            score=round(score, 5),
        )
        candidates.append(cand)
        if best_cand is None or cand.score < best_cand.score:
            best_cand = cand

    assert best_cand is not None
    rec_z = best_cand.z_mm
    eval_z = rec_z if parting_z_mm is None else float(parting_z_mm)
    top_safe, bot_safe, low_draft, undercut = _eval_draft_at_z(
        nz, cz, areas, total_a, eval_z, sin_thr
    )

    if undercut <= 0.02:
        severity: Literal["pass", "warning", "high_risk"] = "pass"
        mold_type: Literal["rigid", "silicone"] = "rigid"
    elif undercut <= 0.08:
        severity = "warning"
        mold_type = "silicone"
    else:
        severity = "high_risk"
        mold_type = "silicone"

    recs: list[str] = []
    if undercut > 0.02:
        recs.append(
            f"当前分型面 Z={eval_z:.2f} mm 存在 {undercut * 100:.1f}% 倒扣面，建议切换硅胶软模 (--mold-type silicone) 或增加侧抽芯滑块。"
        )
    else:
        recs.append(
            f"当前分型面 Z={eval_z:.2f} mm 倒扣面仅 {undercut * 100:.2f}%，满足刚性两片模直出脱模条件。"
        )
    if low_draft > 0.15:
        recs.append(
            f"零/小拔模角区域（<{min_draft_deg:.1f}°）占 {low_draft * 100:.1f}%，刚性脱模建议增加拔模斜度或喷脱模剂。"
        )
    if parting_z_mm is not None and abs(rec_z - eval_z) > max(0.5, 0.05 * height):
        if best_cand.undercut_area_ratio + 0.005 < undercut:
            recs.append(
                f"可将分型面调整至推荐高度 Z={rec_z:.2f} mm（倒扣可由 {undercut * 100:.1f}% 降至 {best_cand.undercut_area_ratio * 100:.1f}%）。"
            )

    return DraftAnalysisReport(
        parting_z_mm=round(eval_z, 3),
        recommended_parting_z_mm=round(rec_z, 3),
        min_draft_deg=round(float(min_draft_deg), 2),
        top_safe_area_ratio=round(top_safe, 5),
        bottom_safe_area_ratio=round(bot_safe, 5),
        low_draft_area_ratio=round(low_draft, 5),
        undercut_area_ratio=round(undercut, 5),
        recommended_mold_type=mold_type,
        severity=severity,
        recommendations=recs,
        candidates=candidates,
    )


def _classify_faces(
    mesh: trimesh.Trimesh,
    parting_z: float,
    min_draft_deg: float,
) -> np.ndarray:
    """0=top_safe, 1=bot_safe, 2=low_draft, 3=undercut."""
    nz = np.asarray(mesh.face_normals[:, 2], dtype=np.float64)
    cz = np.asarray(mesh.triangles_center[:, 2], dtype=np.float64)
    sin_thr = math.sin(math.radians(max(0.1, float(min_draft_deg))))
    cls = np.full(len(mesh.faces), 2, dtype=np.uint8)
    upper = cz >= parting_z
    lower = ~upper
    cls[upper & (nz >= sin_thr)] = 0
    cls[lower & (nz <= -sin_thr)] = 1
    cls[upper & (nz <= -sin_thr)] = 3
    cls[lower & (nz >= sin_thr)] = 3
    return cls


def _render_draft_view(
    verts: np.ndarray,
    faces: np.ndarray,
    face_cls: np.ndarray,
    parting_z: float,
    center: np.ndarray,
    span: float,
    azim_deg: float,
    elev_deg: float,
    width: int,
    height: int,
) -> Image.Image:
    palette = np.array(
        [
            [22, 163, 74],   # top safe: emerald green
            [37, 99, 235],   # bottom safe: royal blue
            [217, 119, 6],   # low/zero draft: amber
            [220, 38, 38],   # undercut: crimson red
        ],
        dtype=np.float64,
    )

    v = (verts - center) / max(span, 1e-6)
    az = math.radians(azim_deg)
    el = math.radians(elev_deg)
    Rz = np.array([[math.cos(az), -math.sin(az), 0.0], [math.sin(az), math.cos(az), 0.0], [0.0, 0.0, 1.0]])
    Rx = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(el), math.sin(el)], [0.0, -math.sin(el), math.cos(el)]])
    vr = (v @ Rz.T) @ Rx.T

    tris = vr[faces]
    depths = tris[:, :, 1].mean(axis=1)
    order = np.argsort(depths)[::-1]

    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    normals = np.cross(e1, e2)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(norms, 1e-9)
    light = np.array([0.32, -0.82, 0.48])
    light /= np.linalg.norm(light)

    img = Image.new("RGB", (width, height), (247, 249, 252))
    draw = ImageDraw.Draw(img)
    cx_px, cy_px = width * 0.5, height * 0.52
    px_scale = min(width, height) * 0.72

    for idx in order:
        n = normals[idx]
        if n[1] > 0.25:
            continue
        shade = max(0.38, min(1.0, float(abs(np.dot(n, -light)) * 0.62 + 0.38)))
        rgb = np.clip(palette[face_cls[idx]] * shade, 0, 255).astype(int)
        t = tris[idx]
        pts = [(cx_px + float(t[k, 0]) * px_scale, cy_px - float(t[k, 2]) * px_scale) for k in range(3)]
        draw.polygon(pts, fill=(int(rgb[0]), int(rgb[1]), int(rgb[2])))

    # 绘制分型面虚线辅助参考
    pz_norm = (parting_z - float(center[2])) / max(span, 1e-6)
    p_line = (np.array([[-0.55, 0.0, pz_norm], [0.55, 0.0, pz_norm]]) @ Rx.T)
    y0 = cy_px - float(p_line[0, 2]) * px_scale
    y1 = cy_px - float(p_line[1, 2]) * px_scale
    if 0 <= y0 <= height or 0 <= y1 <= height:
        for sx in range(20, width - 20, 16):
            t0 = sx / width
            t1 = min(1.0, (sx + 8) / width)
            draw.line(
                [(sx, y0 + (y1 - y0) * t0), (sx + 8, y0 + (y1 - y0) * t1)],
                fill=(71, 85, 105),
                width=1,
            )

    return img


def render_draft_heatmap_png(
    mesh: trimesh.Trimesh,
    report: DraftAnalysisReport,
    out_png: str | Path,
) -> str:
    """渲染 1280×560 拔模角与倒扣热力图（Light Studio CAD 统一视觉主题）。"""
    out_path = Path(out_png)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    f_title, f_mono, f_sm = _load_fonts()
    bg_canvas = (243, 245, 248)
    card_bg = (255, 255, 255)
    border_col = (212, 220, 230)
    hairline = (236, 240, 246)
    text_pri = (24, 34, 48)
    text_sec = (78, 93, 114)
    brand_blue = (29, 108, 224)

    canvas = Image.new("RGB", (1280, 560), bg_canvas)
    draw = ImageDraw.Draw(canvas)

    # Top header bar
    draw.rectangle([0, 0, 1280, 52], fill=card_bg)
    draw.line([(0, 52), (1280, 52)], fill=border_col, width=1)
    draw.rectangle([0, 0, 5, 52], fill=brand_blue)
    draw.text((20, 14), "JigCraft 拔模角与倒扣分析", fill=text_pri, font=f_title)

    sev_meta = {
        "pass": ((233, 247, 238), (167, 221, 185), (21, 128, 61), "PASS · 可顺利脱模"),
        "warning": ((254, 244, 230), (245, 207, 160), (180, 83, 9), "WARN · 局部低拔模"),
        "high_risk": ((253, 236, 236), (242, 183, 183), (200, 30, 30), "RISK · 存在倒扣"),
    }.get(report.severity, ((236, 240, 246), border_col, text_sec, report.severity.upper()))
    p_bg, p_bd, p_fg, p_txt = sev_meta
    pw = int(draw.textlength(p_txt, font=f_sm)) + 24
    draw.rounded_rectangle([1280 - 20 - pw, 12, 1280 - 20, 40], radius=14, fill=p_bg, outline=p_bd, width=1)
    draw.text((1280 - 20 - pw + 12, 18), p_txt, fill=p_fg, font=f_sm)

    # Left & middle 3D viewport cards
    c1 = (16, 66, 464, 544)
    c2 = (478, 66, 926, 544)
    for box, label in [(c1, "1. 等轴测拔模视图 (-32°)"), (c2, "2. 正视分型面视图 (虚线=分型 Z)")]:
        draw.rounded_rectangle(list(box), radius=10, fill=card_bg, outline=border_col, width=1)
        draw.text((box[0] + 14, box[1] + 10), label, fill=text_pri, font=f_sm)
        draw.rounded_rectangle([box[0] + 10, box[1] + 34, box[2] - 10, box[3] - 10], radius=7, fill=(247, 249, 252), outline=(228, 234, 242), width=1)

    if len(mesh.faces) > 0:
        face_cls = _classify_faces(mesh, report.parting_z_mm, report.min_draft_deg)
        faces = np.asarray(mesh.faces)
        if len(faces) > 20000:
            step = max(1, len(faces) // 20000)
            faces = faces[::step]
            face_cls = face_cls[::step]
        verts = np.asarray(mesh.vertices, dtype=np.float64)
        mins, maxs = verts.min(axis=0), verts.max(axis=0)
        center = (mins + maxs) * 0.5
        span = float((maxs - mins).max())

        vw, vh = (c1[2] - c1[0]) - 22, (c1[3] - c1[1]) - 46
        iso = _render_draft_view(verts, faces, face_cls, report.parting_z_mm, center, span, -32.0, 22.0, vw, vh)
        front = _render_draft_view(verts, faces, face_cls, report.parting_z_mm, center, span, 0.0, 4.0, vw, vh)
        canvas.paste(iso, (c1[0] + 11, c1[1] + 35))
        canvas.paste(front, (c2[0] + 11, c2[1] + 35))

    # Right metrics & legend card
    px0, py0, px1, py1 = 940, 66, 1264, 544
    draw.rounded_rectangle([px0, py0, px1, py1], radius=10, fill=card_bg, outline=border_col, width=1)
    draw.text((px0 + 16, py0 + 10), "3. 分析指标与图例", fill=text_pri, font=f_sm)
    draw.line([(px0 + 12, py0 + 34), (px1 - 12, py0 + 34)], fill=border_col, width=1)

    metrics = [
        ("风险等级", report.severity.upper(), p_fg),
        ("当前分型 Z", f"{report.parting_z_mm:.2f} mm", text_pri),
        ("推荐分型 Z", f"{report.recommended_parting_z_mm:.2f} mm", brand_blue),
        ("最小拔模角", f"{report.min_draft_deg:.1f}°", text_pri),
        ("倒扣面积比", f"{report.undercut_area_ratio * 100:.2f} %", p_fg),
        ("低拔模面积比", f"{report.low_draft_area_ratio * 100:.2f} %", (180, 83, 9)),
        ("上模安全面积", f"{report.top_safe_area_ratio * 100:.2f} %", (21, 128, 61)),
        ("下模安全面积", f"{report.bottom_safe_area_ratio * 100:.2f} %", (37, 99, 235)),
        ("推荐模具类型", report.recommended_mold_type.upper(), (109, 40, 217)),
    ]
    y = py0 + 44
    row_h = 30
    for idx, (k_txt, v_txt, col) in enumerate(metrics):
        draw.text((px0 + 16, y + 4), k_txt, fill=text_sec, font=f_sm)
        vw_txt = draw.textlength(v_txt, font=f_mono)
        draw.text((px1 - 16 - vw_txt, y + 4), v_txt, fill=col, font=f_mono)
        if idx < len(metrics) - 1:
            draw.line([(px0 + 14, y + row_h), (px1 - 14, y + row_h)], fill=hairline, width=1)
        y += row_h

    draw.line([(px0 + 14, y + 8), (px1 - 14, y + 8)], fill=border_col, width=1)
    y += 20
    draw.text((px0 + 16, y), "色阶图例", fill=text_pri, font=f_sm)
    y += 26

    legend = [
        ((22, 163, 74), "上模安全拔模 (+Z 脱模)"),
        ((37, 99, 235), "下模安全拔模 (-Z 脱模)"),
        ((217, 119, 6), "低/零拔模 (< 最小拔模角)"),
        ((220, 38, 38), "倒扣区域 (需滑块/软模)"),
    ]
    for col, label in legend:
        draw.rounded_rectangle([px0 + 16, y + 2, px0 + 32, y + 16], radius=3, fill=col)
        draw.text((px0 + 42, y), label, fill=text_sec, font=f_sm)
        y += 28

    canvas.save(str(out_path))
    return str(out_path)
