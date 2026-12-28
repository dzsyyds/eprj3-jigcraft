"""LLM / 规则 → 受限 build123d 沙箱 + B-Rep/真实 PCB 干涉自愈闭环引擎。

包含三项核心与进阶能力：
1. 双层隔离沙箱（AST 静态白名单 + 独立子进程硬超时 + 脱敏环境变量）；
2. 外廓嫁接模式（脚本仅产 ``outer_solid`` → 复用 ``generate_form_enclosure`` 工程掏腔/开孔/紧固/翻模）；
3. 3D 干涉红区网格导出（``clash_overlay.stl``）与多轮代码 Unified Diff / 体积与干涉 Δ 指标对比。
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Literal

import numpy as np
import trimesh
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from jigcraft.cad.custom_recipe import parse_prompt_to_recipe
from jigcraft.cad.form_shell import generate_form_enclosure, render_form_preview_png
from jigcraft.cad.form_verify import _check_topology
from jigcraft.cad.interference import ClashRecord, _build_component_mesh, _build_dut_pcb_mesh
from jigcraft.cad.mold_engine import FormShellParams, extract_pcb_features
from jigcraft.cad.sandbox_worker import validate_sandbox_ast
from jigcraft.ir.models import DutIR
from jigcraft.net_guard import MAX_JSON_RESPONSE_BYTES, safe_urlopen

_SAFE_ENV_KEYS = (
    "SYSTEMROOT",
    "WINDIR",
    "PATH",
    "TEMP",
    "TMP",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "OPENBLAS_NUM_THREADS",
)

_CODE_FENCE_RE = re.compile(r"```(?:python|py)?\s*(.*?)```", re.S | re.I)


class DiffLine(BaseModel):
    """单行代码差异记录，供前端 Diff 面板直接渲染。"""

    kind: Literal["hunk", "add", "del", "ctx"]
    text: str


class SandboxAttemptResult(BaseModel):
    """单轮受限沙箱执行与三层几何核验结果。"""

    attempt_index: int
    ok: bool
    stage_failed: str | None = None
    output_mode: str = "none"
    source: str = "rules"
    code: str
    code_diff_unified: str = ""
    code_diff_lines: list[DiffLine] = Field(default_factory=list)
    brep_valid: bool = False
    watertight: bool = False
    single_body: bool = False
    interference_mm3: float = 0.0
    total_volume_mm3: float = 0.0
    interference_delta_mm3: float | None = None
    volume_delta_mm3: float | None = None
    clashes: list[ClashRecord] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)
    extents_mm: list[float] | None = None
    elapsed_ms: int = 0
    need_expand_xy_mm: float = 0.0
    need_raise_top_mm: float = 0.0
    need_lower_bot_mm: float = 0.0
    bottom_shell_stl: str | None = None
    top_shell_stl: str | None = None
    result_stl: str | None = None
    outer_solid_stl: str | None = None
    clash_overlay_stl: str | None = None
    assembly_step: str | None = None
    preview_png: str | None = None
    draft_heatmap_png: str | None = None
    draft_report: dict[str, Any] | None = None
    mold_bottom_stl: str | None = None
    mold_top_stl: str | None = None
    files: dict[str, str] = Field(default_factory=dict)


class CodegenLoopResult(BaseModel):
    """多轮 build123d 自愈闭环总报告。"""

    ok: bool
    project_name: str
    prompt: str
    source: str
    graft_outer: bool = False
    final_attempt_index: int = 0
    final_code: str = ""
    output_dir: str
    script_path: str | None = None
    attempts: list[SandboxAttemptResult] = Field(default_factory=list)
    summary_json: str | None = None


def build_dut_context(
    dut_ir: DutIR,
    wall_mm: float = 2.2,
    clearance_mm: float = 0.6,
) -> dict[str, Any]:
    """构建传递给沙箱脚本的只读 DutIR 摘要上下文。"""
    feat = extract_pcb_features(dut_ir)
    d_min_x, d_min_y, d_max_x, d_max_y = feat.bbox_mm
    pcb_t = float(feat.thickness_mm)
    wall = max(1.6, float(wall_mm))
    bot_clear = max(1.0, float(feat.max_bot_h_mm) + float(clearance_mm))
    top_clear = max(2.6, float(feat.max_top_h_mm) + float(clearance_mm))
    z_bot = -(bot_clear + max(2.0, wall))
    z_split = pcb_t
    z_ceil = pcb_t + top_clear
    z_top = z_ceil + max(2.6, wall + 0.6)

    comps: list[dict[str, Any]] = []
    for c in dut_ir.components:
        if c.bbox_mm is None:
            continue
        comps.append(
            {
                "designator": c.designator or c.footprint,
                "side": c.side,
                "height_mm": round(float(c.height_mm), 3),
                "bbox_mm": [round(float(v), 3) for v in c.bbox_mm],
            }
        )

    return {
        "project_name": dut_ir.project_name,
        "width_mm": round(float(feat.width_mm), 3),
        "height_mm": round(float(feat.height_mm), 3),
        "thickness_mm": round(pcb_t, 3),
        "bbox_mm": [round(float(v), 3) for v in (d_min_x, d_min_y, d_max_x, d_max_y)],
        "cx": round(float(feat.cx), 3),
        "cy": round(float(feat.cy), 3),
        "outline_points_mm": [[round(float(x), 3), round(float(y), 3)] for x, y in dut_ir.outline.points_mm],
        "max_top_h_mm": round(float(feat.max_top_h_mm), 3),
        "max_bot_h_mm": round(float(feat.max_bot_h_mm), 3),
        "wall_mm": round(wall, 3),
        "clearance_mm": round(float(clearance_mm), 3),
        "recommended_z_bot": round(z_bot, 3),
        "recommended_z_split": round(z_split, 3),
        "recommended_z_ceil": round(z_ceil, 3),
        "recommended_z_top": round(z_top, 3),
        "mounting_holes": [
            {"x_mm": round(float(h.x_mm), 3), "y_mm": round(float(h.y_mm), 3), "diameter_mm": round(float(h.diameter_mm), 3)}
            for h in dut_ir.mounting_holes
        ],
        "components": comps[:80],
        "ports": [
            {"designator": p.designator, "edge": p.edge, "aligned": p.aligned}
            for p in feat.ports
        ],
        "leds": [
            {"designator": l.designator, "x_mm": round(float(l.x_mm), 3), "y_mm": round(float(l.y_mm), 3), "radius_mm": round(float(l.radius_mm), 3)}
            for l in feat.leds
        ],
    }


def _sanitized_env(sandbox_tmp_dir: Path | None = None) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in _SAFE_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if sandbox_tmp_dir is not None:
        sandbox_tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_str = str(sandbox_tmp_dir.resolve())
        env["TEMP"] = tmp_str
        env["TMP"] = tmp_str
        env["HOME"] = tmp_str
        env["USERPROFILE"] = tmp_str
    src_root = str(Path(__file__).resolve().parents[2])
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_root}{os.pathsep}{existing_pp}" if existing_pp else src_root
    return env


def _compute_mesh_intersections(
    dut_ir: DutIR,
    shell_entries: list[tuple[str, str | Path]],
    clash_stl_path: Path,
    tol_mm3: float = 1e-3,
) -> tuple[float, list[ClashRecord], str | None]:
    """用 manifold3d 引擎计算真实 PCB 与全器件干涉体积，并导出红区交集 STL。"""
    targets: list[tuple[str, str, float, trimesh.Trimesh]] = []
    pcb_t = float(dut_ir.outline.thickness_mm)
    pcb_mesh = _build_dut_pcb_mesh(dut_ir)
    targets.append(("DUT_PCB", "top", pcb_t, pcb_mesh))

    for comp in dut_ir.components:
        if comp.bbox_mm is None or comp.height_mm <= 0:
            continue
        ref = comp.designator or comp.footprint
        top_z = (pcb_t + comp.height_mm) if comp.side == "top" else float(comp.height_mm)
        targets.append((ref, comp.side, float(top_z), _build_component_mesh(comp.bbox_mm, comp.side, pcb_t, comp.height_mm)))

    clash_meshes: list[trimesh.Trimesh] = []
    records: list[ClashRecord] = []
    total_vol = 0.0

    for part_name, stl_p in shell_entries:
        p = Path(stl_p)
        if not p.exists():
            continue
        sm = trimesh.load(str(p), force="mesh")
        if not isinstance(sm, trimesh.Trimesh) or sm.is_empty:
            continue
        sb0, sb1 = sm.bounds
        for ref, side, target_top_z, tm in targets:
            tb0, tb1 = tm.bounds
            if (
                sb1[0] < tb0[0] or tb1[0] < sb0[0]
                or sb1[1] < tb0[1] or tb1[1] < sb0[1]
                or sb1[2] < tb0[2] or tb1[2] < sb0[2]
            ):
                continue
            try:
                inter = trimesh.boolean.intersection([sm, tm], engine="manifold")
            except Exception:
                continue
            if inter is None or inter.is_empty:
                continue
            vol = max(0.0, float(inter.volume))
            if vol <= tol_mm3:
                continue
            total_vol += vol
            clash_meshes.append(inter)
            iz0, iz1 = float(inter.bounds[0][2]), float(inter.bounds[1][2])
            overlap_z = max(0.2, iz1 - iz0)
            min_raise = round(overlap_z + 0.8, 2)
            records.append(
                ClashRecord(
                    part=part_name,
                    target_designator=ref,
                    volume_mm3=round(vol, 4),
                    target_top_z_mm=round(target_top_z, 3),
                    cavity_ceiling_z_mm=round(iz0, 3),
                    min_raise_mm=min_raise,
                    suggestion=(
                        f"请将 {part_name} 内腔在 {ref} ({side}) 处至少抬高/避让 {min_raise:.2f} mm"
                        if side == "top"
                        else f"请将 {part_name} 底面在 {ref} ({side}) 处至少加深/下移 {min_raise:.2f} mm"
                    ),
                )
            )

    overlay_written: str | None = None
    if clash_meshes:
        merged = trimesh.util.concatenate(clash_meshes) if len(clash_meshes) > 1 else clash_meshes[0]
        clash_stl_path.parent.mkdir(parents=True, exist_ok=True)
        merged.export(str(clash_stl_path))
        overlay_written = str(clash_stl_path)

    records.sort(key=lambda r: r.volume_mm3, reverse=True)
    return round(total_vol, 4), records, overlay_written


def _render_sandbox_multiview_png(
    dut_ir: DutIR,
    shell_entries: list[tuple[str, str, str]],
    clash_stl: str | None,
    out_png: Path,
    title: str,
) -> str:
    """无 GPU 依赖的 2x2 多视角回退渲染（突出显示干涉红区）。"""
    w, h = 1200, 900
    img = Image.new("RGB", (w, h), (243, 245, 248))
    draw = ImageDraw.Draw(img)
    draw.line([(w // 2, 0), (w // 2, h)], fill=(203, 213, 225), width=2)
    draw.line([(0, h // 2), (w, h // 2)], fill=(203, 213, 225), width=2)

    loaded: list[tuple[str, str, trimesh.Trimesh]] = []
    for label, color, path in shell_entries:
        p = Path(path)
        if p.exists():
            m = trimesh.load(str(p), force="mesh")
            if isinstance(m, trimesh.Trimesh) and not m.is_empty:
                loaded.append((label, color, m))
    pcb = _build_dut_pcb_mesh(dut_ir)
    loaded.append(("PCB", "#10b981", pcb))
    if clash_stl and Path(clash_stl).exists():
        cm = trimesh.load(str(clash_stl), force="mesh")
        if isinstance(cm, trimesh.Trimesh) and not cm.is_empty:
            loaded.append(("CLASH", "#ef4444", cm))

    all_pts = np.vstack([m.vertices for _, _, m in loaded]) if loaded else np.zeros((1, 3))
    center = (all_pts.min(axis=0) + all_pts.max(axis=0)) * 0.5
    span = np.maximum(10.0, all_pts.max(axis=0) - all_pts.min(axis=0))
    scale = min(420.0 / float(span[0]), 320.0 / float(max(span[1], span[2])))

    def draw_proj(box_xy: tuple[int, int], heading: str, proj: Callable[[np.ndarray], tuple[float, float]]) -> None:
        ox, oy = box_xy
        draw.text((ox - 275, oy - 206), heading, fill=(15, 23, 42))
        for label, hex_col, mesh in loaded:
            if len(mesh.faces) == 0:
                continue
            step = max(1, len(mesh.faces) // 320)
            rgb = tuple(int(hex_col.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
            for f in mesh.faces[::step]:
                pts = []
                for idx in f:
                    v = mesh.vertices[idx] - center
                    px, py = proj(v)
                    pts.append((ox + px * scale, oy - py * scale))
                draw.polygon(pts, fill=rgb if label == "CLASH" else None, outline=rgb)

    draw_proj((w // 4, h // 4 + 10), f"{title} · Iso", lambda v: ((v[0] - v[1]) * 0.78, (v[0] + v[1]) * 0.36 + v[2] * 0.88))
    draw_proj((3 * w // 4, h // 4 + 10), "Top (X-Y)", lambda v: (float(v[0]), float(v[1])))
    draw_proj((w // 4, 3 * h // 4 + 10), "Front (X-Z)", lambda v: (float(v[0]), float(v[2])))
    draw_proj((3 * w // 4, 3 * h // 4 + 10), "Side (Y-Z)", lambda v: (float(v[1]), float(v[2])))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_png))
    return str(out_png)


def _compute_code_diff(prev_code: str, cur_code: str, prev_idx: int, cur_idx: int) -> tuple[str, list[DiffLine]]:
    lines = list(
        difflib.unified_diff(
            prev_code.splitlines(),
            cur_code.splitlines(),
            fromfile=f"attempt_{prev_idx}.py",
            tofile=f"attempt_{cur_idx}.py",
            lineterm="",
            n=2,
        )
    )
    diff_lines: list[DiffLine] = []
    for ln in lines[2:] if len(lines) >= 2 else lines:
        if ln.startswith("@@"):
            diff_lines.append(DiffLine(kind="hunk", text=ln))
        elif ln.startswith("+") and not ln.startswith("+++"):
            diff_lines.append(DiffLine(kind="add", text=ln))
        elif ln.startswith("-") and not ln.startswith("---"):
            diff_lines.append(DiffLine(kind="del", text=ln))
        else:
            diff_lines.append(DiffLine(kind="ctx", text=ln))
    return "\n".join(lines), diff_lines


def run_sandbox_script(
    dut_ir: DutIR,
    code: str,
    out_dir: str | Path,
    *,
    attempt_index: int = 1,
    source: str = "rules",
    graft_outer: bool = False,
    timeout_sec: float = 30.0,
    form_params: FormShellParams | None = None,
    cancel_event: Any = None,
    process_reg: Any = None,
    process_unreg: Any = None,
) -> SandboxAttemptResult:
    """在双层受限沙箱中执行单份 build123d 代码并完成 B-Rep/水密/真实 PCB 干涉检查。"""
    t0 = time.perf_counter()
    attempt_dir = Path(out_dir)
    attempt_dir.mkdir(parents=True, exist_ok=True)

    violations = validate_sandbox_ast(code)
    if violations:
        return SandboxAttemptResult(
            attempt_index=attempt_index,
            ok=False,
            stage_failed="ast_security",
            source=source,
            code=code,
            diagnostics=violations,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
        )

    fp = form_params or FormShellParams()
    dut_ctx = build_dut_context(dut_ir, wall_mm=fp.wall_thickness_mm, clearance_mm=fp.clearance_mm)
    spec_path = attempt_dir / "sandbox_spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "code": code,
                "dut_context": dut_ctx,
                "out_dir": str(attempt_dir.resolve()),
                "graft_outer": graft_outer,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cmd = [sys.executable, "-m", "jigcraft.cad.sandbox_worker", str(spec_path)]
    rc, stdout_s, stderr_s, status = _run_worker_popen(
        cmd,
        cwd=str(attempt_dir),
        env=_sanitized_env(attempt_dir / "_sandbox_tmp"),
        timeout_sec=timeout_sec,
        cancel_event=cancel_event,
        process_reg=process_reg,
        process_unreg=process_unreg,
    )
    if status == "cancelled":
        from jigcraft.job_manager import JobCancelledError

        raise JobCancelledError("任务已中止")
    if status == "timeout":
        return SandboxAttemptResult(
            attempt_index=attempt_index,
            ok=False,
            stage_failed="timeout",
            source=source,
            code=code,
            diagnostics=[f"沙箱执行超时（>{timeout_sec:.1f}s），已强制终止子进程"],
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
        )

    res_json_path = attempt_dir / "worker_result.json"
    if not res_json_path.exists():
        err_tail = ((stderr_s or "") + "\n" + (stdout_s or "")).strip()[-600:]
        return SandboxAttemptResult(
            attempt_index=attempt_index,
            ok=False,
            stage_failed="runtime",
            source=source,
            code=code,
            diagnostics=[f"沙箱进程异常退出 (exit={rc}): {err_tail or '无输出'}"],
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
        )

    wres = json.loads(res_json_path.read_text(encoding="utf-8"))
    files = dict(wres.get("files") or {})
    output_mode = str(wres.get("output_mode") or "none")
    volumes = dict(wres.get("volumes_mm3") or {})
    total_vol = round(sum(float(v) for v in volumes.values()), 2)
    brep_checks = wres.get("brep_checks") or []
    brep_valid = bool(brep_checks) and all(bool(c.get("valid")) for c in brep_checks)

    if not wres.get("ok"):
        diag = [str(wres.get("error") or "沙箱执行失败")]
        if wres.get("traceback"):
            diag.append(str(wres["traceback"]).strip().splitlines()[-1])
        return SandboxAttemptResult(
            attempt_index=attempt_index,
            ok=False,
            stage_failed=str(wres.get("stage_failed") or "runtime"),
            output_mode=output_mode,
            source=source,
            code=code,
            brep_valid=brep_valid,
            total_volume_mm3=total_vol,
            extents_mm=wres.get("extents_mm"),
            diagnostics=diag,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            files=files,
        )

    # --- 进阶功能 1：外廓嫁接模式 ---
    if output_mode == "outer_graft":
        outer_step = files.get("outer_solid_step")
        outer_stl = files.get("outer_solid_stl")
        if not outer_step or not Path(outer_step).exists():
            return SandboxAttemptResult(
                attempt_index=attempt_index,
                ok=False,
                stage_failed="brep",
                output_mode=output_mode,
                source=source,
                code=code,
                diagnostics=["未找到 outer_solid.step 产物"],
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
            )
        import build123d as bd

        outer_part = bd.import_step(outer_step)
        ob = outer_part.bounding_box()
        d_min_x, d_min_y, d_max_x, d_max_y = dut_ctx["bbox_mm"]
        wall = float(dut_ctx["wall_mm"])
        rec_z_bot = float(dut_ctx["recommended_z_bot"])
        rec_z_top = float(dut_ctx["recommended_z_top"])
        need_xy = max(
            0.0,
            float(ob.min.X) - (d_min_x - wall * 0.6),
            (d_max_x + wall * 0.6) - float(ob.max.X),
            float(ob.min.Y) - (d_min_y - wall * 0.6),
            (d_max_y + wall * 0.6) - float(ob.max.Y),
        )
        need_top = max(0.0, (rec_z_top - 0.6) - float(ob.max.Z))
        need_bot = max(0.0, float(ob.min.Z) - (rec_z_bot + 0.6))

        if need_xy > 0.05 or need_top > 0.05 or need_bot > 0.05:
            diags = []
            if need_xy > 0.05:
                diags.append(f"outer_solid 水平包络不足，需向外扩至少 {need_xy:.2f} mm")
            if need_top > 0.05:
                diags.append(f"outer_solid 顶面高度不足，需至少抬高 {need_top:.2f} mm（目标 Z>={rec_z_top:.2f}）")
            if need_bot > 0.05:
                diags.append(f"outer_solid 底面深度不足，需至少下延 {need_bot:.2f} mm（目标 Z<={rec_z_bot:.2f}）")
            # 同时导出红区：PCB 器件突出外廓的体积
            clash_vol = 0.0
            clash_records: list[ClashRecord] = []
            clash_stl_path: str | None = None
            if outer_stl and Path(outer_stl).exists():
                om = trimesh.load(outer_stl, force="mesh")
                pcb_t = float(dut_ir.outline.thickness_mm)
                overflow_meshes: list[trimesh.Trimesh] = []
                for comp in dut_ir.components:
                    if comp.bbox_mm is None or comp.height_mm <= 0:
                        continue
                    tm = _build_component_mesh(comp.bbox_mm, comp.side, pcb_t, comp.height_mm)
                    try:
                        diff_m = trimesh.boolean.difference([tm, om], engine="manifold")
                        if diff_m is not None and not diff_m.is_empty and float(diff_m.volume) > 0.01:
                            ov = float(diff_m.volume)
                            clash_vol += ov
                            overflow_meshes.append(diff_m)
                            clash_records.append(
                                ClashRecord(
                                    part="outer_solid",
                                    target_designator=comp.designator or comp.footprint,
                                    volume_mm3=round(ov, 4),
                                    target_top_z_mm=round(float(tm.bounds[1][2]), 3),
                                    cavity_ceiling_z_mm=round(float(ob.max.Z), 3),
                                    min_raise_mm=round(need_top + 0.6, 2),
                                    suggestion=f"外廓未包住 {comp.designator or comp.footprint}，请抬高外廓至少 {need_top + 0.6:.2f} mm",
                                )
                            )
                    except Exception:
                        continue
                if overflow_meshes:
                    merged_ov = trimesh.util.concatenate(overflow_meshes) if len(overflow_meshes) > 1 else overflow_meshes[0]
                    cp = attempt_dir / "clash_overlay.stl"
                    merged_ov.export(str(cp))
                    clash_stl_path = str(cp)
            preview_p = _render_sandbox_multiview_png(
                dut_ir,
                [("Outer", "#38bdf8", outer_stl)] if outer_stl else [],
                clash_stl_path,
                attempt_dir / "attempt_preview.png",
                f"Attempt {attempt_index} Outer Graft",
            )
            return SandboxAttemptResult(
                attempt_index=attempt_index,
                ok=False,
                stage_failed="interference",
                output_mode=output_mode,
                source=source,
                code=code,
                brep_valid=brep_valid,
                watertight=True,
                single_body=True,
                interference_mm3=round(clash_vol, 4),
                total_volume_mm3=total_vol,
                clashes=clash_records,
                diagnostics=diags,
                extents_mm=wres.get("extents_mm"),
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                need_expand_xy_mm=round(need_xy, 2),
                need_raise_top_mm=round(need_top, 2),
                need_lower_bot_mm=round(need_bot, 2),
                outer_solid_stl=outer_stl,
                clash_overlay_stl=clash_stl_path,
                preview_png=preview_p,
                files=files,
            )

        graft_dir = attempt_dir / "grafted"
        fr = generate_form_enclosure(dut_ir, graft_dir, fp, custom_outer_solid=outer_part)
        bm = trimesh.load(fr.bottom_shell_stl, force="mesh")
        tm = trimesh.load(fr.top_shell_stl, force="mesh")
        files.update(
            {
                "bottom_shell_stl": fr.bottom_shell_stl,
                "top_shell_stl": fr.top_shell_stl,
                "assembly_step": fr.assembly_step or "",
                "preview_png": fr.preview_png or "",
            }
        )
        return SandboxAttemptResult(
            attempt_index=attempt_index,
            ok=bool(fr.ok),
            stage_failed=None if fr.ok else "interference",
            output_mode=output_mode,
            source=source,
            code=code,
            brep_valid=brep_valid,
            watertight=bool(bm.is_watertight and tm.is_watertight),
            single_body=True,
            interference_mm3=round(float(fr.total_interference_volume_mm3), 4),
            total_volume_mm3=round(float(abs(bm.volume) + abs(tm.volume)), 2),
            clashes=list(fr.clashes),
            diagnostics=list(fr.warnings),
            extents_mm=list(fr.outer_extents_mm),
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            bottom_shell_stl=fr.bottom_shell_stl,
            top_shell_stl=fr.top_shell_stl,
            outer_solid_stl=outer_stl,
            assembly_step=fr.assembly_step,
            preview_png=fr.preview_png,
            draft_heatmap_png=fr.draft_heatmap_png,
            draft_report=fr.draft_report,
            mold_bottom_stl=fr.mold.mold_bottom_stl if fr.mold else None,
            mold_top_stl=fr.mold.mold_top_stl if fr.mold else None,
            files=files,
        )

    # --- 直接输出模式：split_shell / single_solid ---
    shell_entries: list[tuple[str, str]] = []
    preview_entries: list[tuple[str, str, str]] = []
    if output_mode == "split_shell":
        if files.get("bottom_shell_stl"):
            shell_entries.append(("bottom_shell", files["bottom_shell_stl"]))
            preview_entries.append(("Bottom", "#38bdf8", files["bottom_shell_stl"]))
        if files.get("top_shell_stl"):
            shell_entries.append(("top_shell", files["top_shell_stl"]))
            preview_entries.append(("Top", "#f59e0b", files["top_shell_stl"]))
    elif files.get("result_stl"):
        shell_entries.append(("result", files["result_stl"]))
        preview_entries.append(("Result", "#38bdf8", files["result_stl"]))

    topo_ok = True
    watertight_all = True
    single_all = True
    diags: list[str] = []
    for name, stl_p in shell_entries:
        mesh = trimesh.load(stl_p, force="mesh")
        chk = _check_topology(name, mesh)
        wt = bool(mesh.is_watertight)
        bodies = int((chk.value or {}).get("bodies", 1))
        watertight_all = watertight_all and wt
        single_all = single_all and (bodies == 1)
        if not chk.passed:
            topo_ok = False
            diags.append(chk.detail)

    clash_vol, clash_records, clash_stl_path = _compute_mesh_intersections(
        dut_ir,
        shell_entries,
        attempt_dir / "clash_overlay.stl",
    )
    if clash_records:
        for r in clash_records[:6]:
            diags.append(f"干涉 {r.part} × {r.target_designator}: {r.volume_mm3:.2f} mm³（{r.suggestion}）")
        files["clash_overlay_stl"] = str(clash_stl_path)

    preview_p = _render_sandbox_multiview_png(
        dut_ir,
        preview_entries,
        clash_stl_path,
        attempt_dir / "attempt_preview.png",
        f"Attempt {attempt_index} ({output_mode})",
    )
    files["preview_png"] = preview_p

    ok = brep_valid and topo_ok and clash_vol == 0.0
    stage_failed = None if ok else ("topology" if not topo_ok else "interference")
    return SandboxAttemptResult(
        attempt_index=attempt_index,
        ok=ok,
        stage_failed=stage_failed,
        output_mode=output_mode,
        source=source,
        code=code,
        brep_valid=brep_valid,
        watertight=watertight_all,
        single_body=single_all,
        interference_mm3=clash_vol,
        total_volume_mm3=total_vol,
        clashes=clash_records,
        diagnostics=diags,
        extents_mm=wres.get("extents_mm"),
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        bottom_shell_stl=files.get("bottom_shell_stl"),
        top_shell_stl=files.get("top_shell_stl"),
        result_stl=files.get("result_stl"),
        clash_overlay_stl=clash_stl_path,
        assembly_step=files.get("assembly_step") or files.get("result_step"),
        preview_png=preview_p,
        files=files,
    )


def generate_deterministic_build123d_code(
    dut_ir: DutIR,
    prompt: str,
    *,
    graft_outer: bool = False,
    simulate_clash: bool = False,
    wall_mm: float = 2.2,
    clearance_mm: float = 0.6,
) -> str:
    """离线确定性生成可读、可编辑的 build123d 外壳源码（支持演示干涉自愈）。"""
    parsed = parse_prompt_to_recipe(prompt)
    rec = parsed.recipe
    ctx = build_dut_context(dut_ir, wall_mm=wall_mm, clearance_mm=clearance_mm)
    real_top_clear = max(2.6, float(ctx["max_top_h_mm"]) + float(clearance_mm))
    init_top_clear = round(min(0.8, max(0.3, float(ctx["max_top_h_mm"]) * 0.25)), 2) if simulate_clash else round(real_top_clear, 2)
    extra_margin = round(float(rec.extra_margin_mm) + (0.0 if not simulate_clash or not graft_outer else -2.5), 2)
    if graft_outer and simulate_clash:
        extra_margin = 0.0
    shape = rec.body_shape
    ornament = rec.ornament
    radius = round(float(rec.corner_radius_mm), 2)
    has_cutout = bool(rec.top_cutouts)
    co_w = round(float(rec.top_cutouts[0].width_mm), 2) if has_cutout else 18.0
    co_h = round(float(rec.top_cutouts[0].height_mm), 2) if has_cutout else 12.0

    lines = [
        '"""Auto-generated build123d enclosure script (editable in JigCraft sandbox)."""',
        f"# Prompt: {(prompt or 'default rounded enclosure').strip().replace(chr(10), ' ')[:80]}",
        f"# Shape={shape}  Ornament={ornament}  GraftOuter={graft_outer}",
        "",
        f"WALL_MM = {max(1.8, float(wall_mm)):.2f}",
        f"CLEARANCE_MM = {float(clearance_mm):.2f}",
        f"TOP_CLEAR_MM = {init_top_clear:.2f}",
        f"EXTRA_MARGIN_MM = {max(0.0, extra_margin):.2f}",
        f"CORNER_R_MM = {radius:.2f}",
        "",
        "cx = dut.cx",
        "cy = dut.cy",
        "pcb_w = dut.width_mm",
        "pcb_h = dut.height_mm",
        "pcb_t = dut.thickness_mm",
        "bot_clear = max(1.2, dut.max_bot_h_mm + CLEARANCE_MM)",
        "margin = max(6.8, WALL_MM + 4.4) + EXTRA_MARGIN_MM",
        "body_w = pcb_w + 2.0 * margin",
        "body_h = pcb_h + 2.0 * margin",
        "z_bot = -(bot_clear + max(2.0, WALL_MM))",
        "z_split = pcb_t",
        "z_ceil = pcb_t + TOP_CLEAR_MM",
        "z_top = z_ceil + max(2.4, WALL_MM + 0.4)",
        "",
        "def make_body_profile(w, h, z0, z1):",
        "    with BuildPart(mode=Mode.PRIVATE) as bp:",
        "        with BuildSketch(Plane.XY.offset(z0)):",
        "            with Locations((cx, cy)):",
    ]
    if shape == "octagon":
        lines += [
            "                r = max(w, h) * 0.54",
            "                RegularPolygon(radius=r, side_count=8)",
        ]
    elif shape == "circle":
        lines += [
            "                r = math.hypot(w, h) * 0.52",
            "                Circle(radius=r)",
        ]
    elif shape == "capsule":
        lines += [
            "                SlotOverall(w + h * 0.25, h)",
        ]
    else:
        lines += [
            "                RectangleRounded(w, h, min(CORNER_R_MM, min(w, h) * 0.35))",
        ]
    lines += [
        "        extrude(amount=max(1.0, z1 - z0))",
        "    return bp.part",
        "",
        "outer_body = make_body_profile(body_w, body_h, z_bot, z_top)",
    ]
    if ornament == "cat_ears":
        lines += [
            "for sx in (-1.0, 1.0):",
            "    with BuildPart(mode=Mode.PRIVATE) as ear_bp:",
            "        with BuildSketch(Plane.XY.offset(z_split)):",
            "            with Locations((cx + sx * body_w * 0.28, cy + body_h * 0.5 - 1.5)):",
            "                RectangleRounded(11.0, 9.5, 2.2)",
            "        extrude(amount=max(2.0, z_top - z_split - 0.4))",
            "    outer_body = outer_body + ear_bp.part",
        ]
    elif ornament == "robot_ears":
        lines += [
            "for sx in (-1.0, 1.0):",
            "    with BuildPart(mode=Mode.PRIVATE) as ear_bp:",
            "        with Locations((cx + sx * (body_w * 0.5 + 1.8), cy, z_bot + 1.5)):",
            "            Cylinder(radius=4.0, height=max(3.0, z_top - z_bot - 3.0), align=(Align.CENTER, Align.CENTER, Align.MIN))",
            "    outer_body = outer_body + ear_bp.part",
        ]

    if graft_outer:
        lines += [
            "",
            "# 外廓嫁接模式：仅输出 outer_solid，后续由 JigCraft 自动执行分壳、掏腔、开孔与紧固",
            "outer_solid = outer_body",
        ]
    else:
        lines += [
            "",
            "span = max(body_w, body_h) + 40.0",
            "with BuildPart(mode=Mode.PRIVATE) as bot_cut:",
            "    with Locations((cx, cy, z_bot - 5.0)):",
            "        Box(span, span, (z_split - z_bot) + 5.0, align=(Align.CENTER, Align.CENTER, Align.MIN))",
            "with BuildPart(mode=Mode.PRIVATE) as top_cut:",
            "    with Locations((cx, cy, z_split)):",
            "        Box(span, span, (z_top - z_split) + 12.0, align=(Align.CENTER, Align.CENTER, Align.MIN))",
            "",
            "bottom_shell = outer_body & bot_cut.part",
            "top_shell = outer_body & top_cut.part",
            "",
            "# PCB 与器件内腔掏空",
            "cav_w = pcb_w + 1.2",
            "cav_h = pcb_h + 1.2",
            "with BuildPart(mode=Mode.PRIVATE) as pcb_cav:",
            "    with Locations((cx, cy, -0.05)):",
            "        Box(cav_w, cav_h, pcb_t + 0.15, align=(Align.CENTER, Align.CENTER, Align.MIN))",
            "with BuildPart(mode=Mode.PRIVATE) as top_cav:",
            "    with Locations((cx, cy, z_split - 0.1)):",
            "        Box(cav_w, cav_h, max(0.5, z_ceil - z_split + 0.1), align=(Align.CENTER, Align.CENTER, Align.MIN))",
            "with BuildPart(mode=Mode.PRIVATE) as bot_cav:",
            "    with Locations((cx, cy, -bot_clear)):",
            "        Box(max(6.0, pcb_w - 4.0), max(6.0, pcb_h - 4.0), bot_clear + 0.1, align=(Align.CENTER, Align.CENTER, Align.MIN))",
            "",
            "bottom_shell = bottom_shell - pcb_cav.part - bot_cav.part",
            "top_shell = top_shell - top_cav.part",
        ]
        if has_cutout:
            lines += [
                "",
                "# 顶部自定义视窗",
                "with BuildPart(mode=Mode.PRIVATE) as win_cut:",
                "    with BuildSketch(Plane.XY.offset(z_ceil - 0.3)):",
                "        with Locations((cx, cy)):",
                f"            RectangleRounded({co_w:.2f}, {co_h:.2f}, 0.9)",
                "    extrude(amount=max(2.0, z_top - z_ceil + 4.0))",
                "top_shell = top_shell - win_cut.part",
            ]
    return "\n".join(lines) + "\n"


def repair_code_deterministically(
    prev_code: str,
    prev_attempt: SandboxAttemptResult,
    dut_ir: DutIR,
    *,
    clearance_mm: float = 0.6,
) -> str:
    """根据沙箱干涉/包络不足诊断自动修补参数化 build123d 脚本。"""
    ctx = build_dut_context(dut_ir, clearance_mm=clearance_mm)
    target_top_clear = max(2.6, float(ctx["max_top_h_mm"]) + float(clearance_mm) + 0.4)
    if prev_attempt.clashes:
        max_raise = max(float(c.min_raise_mm) for c in prev_attempt.clashes)
        m_cur = re.search(r"TOP_CLEAR_MM\s*=\s*([0-9.]+)", prev_code)
        cur_val = float(m_cur.group(1)) if m_cur else 0.6
        target_top_clear = max(target_top_clear, cur_val + max_raise)
    elif prev_attempt.need_raise_top_mm > 0.05:
        m_cur = re.search(r"TOP_CLEAR_MM\s*=\s*([0-9.]+)", prev_code)
        cur_val = float(m_cur.group(1)) if m_cur else 0.6
        target_top_clear = max(target_top_clear, cur_val + prev_attempt.need_raise_top_mm + 0.8)

    updated = prev_code
    if re.search(r"TOP_CLEAR_MM\s*=\s*[0-9.]+", updated):
        updated = re.sub(
            r"TOP_CLEAR_MM\s*=\s*[0-9.]+(?:[ \t]*#.*)?",
            f"TOP_CLEAR_MM = {target_top_clear:.2f}  # auto-healed (+clearance)",
            updated,
            count=1,
        )
    if prev_attempt.need_expand_xy_mm > 0.05 and re.search(r"EXTRA_MARGIN_MM\s*=\s*[0-9.]+", updated):
        m_em = re.search(r"EXTRA_MARGIN_MM\s*=\s*([0-9.]+)", updated)
        cur_em = float(m_em.group(1)) if m_em else 0.0
        new_em = cur_em + prev_attempt.need_expand_xy_mm + 1.0
        updated = re.sub(
            r"EXTRA_MARGIN_MM\s*=\s*[0-9.]+(?:[ \t]*#.*)?",
            f"EXTRA_MARGIN_MM = {new_em:.2f}  # auto-healed (+margin)",
            updated,
            count=1,
        )
    return updated


def _extract_python_code(text: str) -> str:
    m = _CODE_FENCE_RE.search(text or "")
    if m:
        return m.group(1).strip() + "\n"
    return (text or "").strip() + "\n"


def _run_worker_popen(
    cmd: list[str],
    cwd: str,
    env: dict[str, str],
    timeout_sec: float,
    cancel_event: Any = None,
    process_reg: Any = None,
    process_unreg: Any = None,
) -> tuple[int, str, str, str]:
    """用 Popen + 100ms 轮询启动沙箱子进程，支持秒级取消与硬超时终止。"""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if process_reg is not None:
        process_reg(proc)
    deadline = time.monotonic() + max(1.0, float(timeout_sec))
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return (-9, "", "", "cancelled")
            if time.monotonic() >= deadline:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return (-1, "", "", "timeout")
            time.sleep(0.1)
        out, err = proc.communicate(timeout=2.0)
        return (int(proc.returncode or 0), out or "", err or "", "ok")
    finally:
        if process_unreg is not None:
            process_unreg(proc)


def _try_llm_generate_or_repair(
    prompt: str,
    dut_ctx: dict[str, Any],
    history: list[SandboxAttemptResult],
    graft_outer: bool,
    *,
    enable_vision_reflection: bool = False,
) -> tuple[str | None, str | None]:
    """调用 OpenAI 兼容 LLM（可选多模态视觉反思；不支持图片时自动降级为纯文本）。"""
    import base64

    api_key = os.environ.get("JIGCRAFT_LLM_API_KEY", "").strip()
    base_url = os.environ.get("JIGCRAFT_LLM_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("JIGCRAFT_LLM_MODEL", "gpt-4o-mini").strip()
    if not api_key or not base_url:
        return None, None

    contract = (
        "Assign final solid to `outer_solid` only (JigCraft will split, hollow, cut ports, and add fasteners)."
        if graft_outer
        else "Assign final solids to `bottom_shell` and `top_shell` (both hollowed around PCB & components)."
    )
    sys_prompt = (
        "You are a senior mechanical CAD engineer writing safe Python `build123d` code.\n"
        "Rules:\n"
        "- Allowed imports: `build123d`, `math`, and `primitives` (preferred high-level helpers!).\n"
        "- `primitives` helpers: `rounded_shell_body(w,h,z_bot,z_top,radius,draft_deg,cx,cy)`, "
        "`lofted_ergonomic_body(w,h,z_bot,z_top,waist_scale,top_scale,radius,cx,cy)`, "
        "`sloped_console_body(w,h,z_bot,z_top,slope_deg,radius,cx,cy)`, "
        "`ribbed_side_grip(body,w,h,z_bot,z_top,rib_count,rib_depth,cx,cy)`, "
        "`chamfered_bezel(cx,cy,w,h,z_top,depth,chamfer_mm)`, "
        "`mounting_ear_flange(w,h,z_bot,ear_w,ear_h,hole_dia,thick,cx,cy)`.\n"
        "- NO os/sys/open/exec/eval/dunder attributes.\n"
        "- Always use `mode=Mode.PRIVATE` on nested helper `with BuildPart(mode=Mode.PRIVATE):` blocks.\n"
        "- Read-only PCB context is pre-injected as `dut`.\n"
        f"- Output contract: {contract}\n"
        "- Return ONLY valid Python code inside a ```python fenced block."
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": f"Design request: {prompt}\nPCB context: {json.dumps(dut_ctx, ensure_ascii=False)}"},
    ]
    used_vision = False
    if history:
        last = history[-1]
        messages.append({"role": "assistant", "content": f"```python\n{last.code}\n```"})
        text_feedback = (
            f"Previous attempt failed at stage `{last.stage_failed}`.\n"
            f"Interference: {last.interference_mm3} mm^3\n"
            f"Diagnostics: {json.dumps(last.diagnostics, ensure_ascii=False)}\n"
            "Fix the root cause and refine proportions/aesthetics. Return updated Python code only."
        )
        if enable_vision_reflection and last.preview_png and Path(last.preview_png).exists():
            b64_img = base64.b64encode(Path(last.preview_png).read_bytes()).decode("ascii")
            used_vision = True
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": text_feedback},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
                    ],
                }
            )
        else:
            messages.append({"role": "user", "content": text_feedback})

    def _call_llm(msgs: list[dict[str, Any]]) -> str | None:
        payload = {"model": model, "temperature": 0.1, "messages": msgs}
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        )
        raw_bytes, _ = safe_urlopen(req, timeout=25.0, max_bytes=MAX_JSON_RESPONSE_BYTES, allow_private=True)
        raw = json.loads(raw_bytes.decode("utf-8"))
        content = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        code = _extract_python_code(content)
        return code if code.strip() else None

    note: str | None = None
    try:
        return _call_llm(messages), ("vision_reflection" if used_vision else None)
    except Exception as exc:
        if used_vision:
            note = f"vision reflection downgraded to text-only: {exc}"
            text_msgs = []
            for m in messages:
                if isinstance(m.get("content"), list):
                    txt = next((c["text"] for c in m["content"] if c.get("type") == "text"), "")
                    text_msgs.append({"role": m["role"], "content": txt})
                else:
                    text_msgs.append(m)
            return _call_llm(text_msgs), note
        raise


def run_self_healing_codegen(
    dut_ir: DutIR,
    output_dir: str | Path,
    *,
    prompt: str = "圆角工业盒，带顶部视窗",
    initial_code: str | None = None,
    preset: str | None = None,
    enable_vision_reflection: bool = False,
    graft_outer: bool = False,
    max_attempts: int = 3,
    timeout_sec: float = 30.0,
    simulate_clash: bool = False,
    form_params: FormShellParams | None = None,
    code_generator: Callable[[int, str, dict[str, Any], list[SandboxAttemptResult]], str] | None = None,
    cancel_event: Any = None,
    progress_cb: Any = None,
    process_reg: Any = None,
    process_unreg: Any = None,
) -> CodegenLoopResult:
    """运行多轮 LLM/积木预设/规则 → build123d 沙箱 → B-Rep/干涉检测 → 自动修复闭环。"""
    from jigcraft.cad.primitives_lib import KEYLESS_CODEGEN_PRESETS, match_preset_for_prompt

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = form_params or FormShellParams()
    dut_ctx = build_dut_context(dut_ir, wall_mm=fp.wall_thickness_mm, clearance_mm=fp.clearance_mm)
    limit = max(1, min(5, int(max_attempts)))

    attempts: list[SandboxAttemptResult] = []
    source_used = "manual" if initial_code is not None else "rules"
    effective_preset = preset if preset in KEYLESS_CODEGEN_PRESETS else None
    effective_graft = bool(graft_outer or effective_preset is not None)

    for idx in range(1, limit + 1):
        if cancel_event is not None and cancel_event.is_set():
            from jigcraft.job_manager import JobCancelledError

            raise JobCancelledError("任务已中止")
        if progress_cb is not None:
            progress_cb(
                f"attempt_{idx}_gen",
                min(90, int((idx - 1) / limit * 80) + 10),
                f"第 {idx}/{limit} 轮：正在生成 build123d 代码…",
            )
        vision_note: str | None = None
        if code_generator is not None:
            code = code_generator(idx, prompt, dut_ctx, attempts)
            source_used = "custom_generator"
        elif idx == 1 and initial_code is not None:
            code = initial_code
            source_used = "manual"
        elif idx == 1 and effective_preset is not None:
            code = KEYLESS_CODEGEN_PRESETS[effective_preset]["code"]
            source_used = f"preset:{effective_preset}"
        else:
            llm_code: str | None = None
            if os.environ.get("JIGCRAFT_LLM_API_KEY", "").strip() and os.environ.get("JIGCRAFT_LLM_BASE_URL", "").strip() and not simulate_clash:
                try:
                    llm_code, vision_note = _try_llm_generate_or_repair(
                        prompt,
                        dut_ctx,
                        attempts,
                        effective_graft,
                        enable_vision_reflection=enable_vision_reflection,
                    )
                except Exception:
                    llm_code = None
            if llm_code is not None:
                code = llm_code
                source_used = "llm"
            elif idx == 1:
                auto_p = match_preset_for_prompt(prompt) if (effective_graft and not simulate_clash) else None
                if auto_p and auto_p in KEYLESS_CODEGEN_PRESETS:
                    code = KEYLESS_CODEGEN_PRESETS[auto_p]["code"]
                    source_used = f"preset:{auto_p}"
                else:
                    code = generate_deterministic_build123d_code(
                        dut_ir,
                        prompt,
                        graft_outer=effective_graft,
                        simulate_clash=simulate_clash,
                        wall_mm=fp.wall_thickness_mm,
                        clearance_mm=fp.clearance_mm,
                    )
                    source_used = "rules"
            else:
                code = repair_code_deterministically(
                    attempts[-1].code,
                    attempts[-1],
                    dut_ir,
                    clearance_mm=fp.clearance_mm,
                )
                source_used = "rules_heal" if initial_code is None else "manual_heal"

        if progress_cb is not None:
            progress_cb(
                f"attempt_{idx}_exec",
                min(92, int((idx - 1) / limit * 80) + 30),
                f"第 {idx}/{limit} 轮：正在沙箱执行与干涉核验…",
            )
        attempt_dir = out_dir / f"attempt_{idx}"
        res = run_sandbox_script(
            dut_ir,
            code,
            attempt_dir,
            attempt_index=idx,
            source=source_used,
            graft_outer=effective_graft,
            timeout_sec=timeout_sec,
            form_params=fp,
            cancel_event=cancel_event,
            process_reg=process_reg,
            process_unreg=process_unreg,
        )
        if vision_note:
            res.diagnostics.append(vision_note)
        if attempts:
            prev = attempts[-1]
            unified, diff_lines = _compute_code_diff(prev.code, res.code, prev.attempt_index, res.attempt_index)
            res.code_diff_unified = unified
            res.code_diff_lines = diff_lines
            res.interference_delta_mm3 = round(res.interference_mm3 - prev.interference_mm3, 4)
            res.volume_delta_mm3 = round(res.total_volume_mm3 - prev.total_volume_mm3, 2)

        attempts.append(res)
        if res.ok:
            break
        # 静态安全违规与超时在手动提交模式下不自动重试
        if initial_code is not None and res.stage_failed in ("ast_security", "timeout"):
            break

    final = attempts[-1]
    script_path = out_dir / "generated_script.py"
    script_path.write_text(final.code, encoding="utf-8")

    # 同步最终通过轮次的核心产物到输出根目录，方便 CLI / 面板下载
    for key, dst_name in (
        ("assembly_step", "assembly.step"),
        ("bottom_shell_stl", "bottom_shell.stl"),
        ("top_shell_stl", "top_shell.stl"),
        ("result_stl", "result.stl"),
        ("preview_png", "preview.png"),
        ("clash_overlay_stl", "clash_overlay.stl"),
    ):
        src_val = getattr(final, key, None)
        if src_val and Path(src_val).exists():
            dst = out_dir / dst_name
            try:
                if Path(src_val).resolve() != dst.resolve():
                    shutil.copy2(src_val, dst)
            except Exception:
                pass

    summary = CodegenLoopResult(
        ok=final.ok,
        project_name=dut_ir.project_name,
        prompt=prompt,
        source=final.source,
        graft_outer=graft_outer,
        final_attempt_index=final.attempt_index,
        final_code=final.code,
        output_dir=str(out_dir.resolve()),
        script_path=str(script_path),
        attempts=attempts,
        summary_json=str(out_dir / "codegen_result.json"),
    )
    (out_dir / "codegen_result.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")
    return summary
