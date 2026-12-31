"""同步与异步任务共用的核心 CAD/DFT/AI 执行器。"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from jigcraft.ai.mesh_providers import MeshGenerationRequest, run_ai_prompt_to_enclosure
from jigcraft.bridge.assets import _collect_artifact_files, _file_to_b64, _safe_stem
from jigcraft.bridge.http_security import _HttpError
from jigcraft.bridge.viewer_store import _register_viewer_bundle, _resolve_snapshot_obj3d
from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.code_sandbox import run_self_healing_codegen
from jigcraft.cad.custom_recipe import CustomShellRecipe
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle

_ALLOWED_MESH_EXTS = {".glb", ".gltf", ".stl", ".obj", ".3mf"}
_ALLOWED_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
from jigcraft.ir.models import DutIR
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg

def _exec_plan_jig(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
) -> dict[str, Any]:
    raw_nets = data.get("nets")
    if isinstance(raw_nets, str):
        net_list = [n.strip() for n in raw_nets.split(",") if n.strip()] or None
    elif isinstance(raw_nets, list):
        net_list = [str(n).strip() for n in raw_nets if str(n).strip()] or None
    else:
        net_list = None
    probe_type = str(data.get("probe_type", "P75")).upper()
    if probe_type not in {"P100", "P75", "P50"}:
        probe_type = "P75"
    allow_vias = bool(data.get("allow_vias", False))
    allow_downgrade = bool(data.get("allow_downgrade", True))
    gen_3d = bool(data.get("generate_3d", False))
    enclosure_mode = bool(data.get("enclosure_mode", False))
    build_report = bool(data.get("build_report", True))
    margin_mm = float(data.get("margin_mm", 8.0))

    if progress_cb:
        progress_cb("plan_probes", 25, "正在规划探针阵列与镜像 SVG…")
    probe_plan = plan_probes(
        dut,
        target_nets=net_list,
        probe_type=probe_type,  # type: ignore[arg-type]
        allow_vias=allow_vias,
        allow_downgrade=allow_downgrade,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "dut_ir.json").write_text(dut.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "probe_plan.json").write_text(probe_plan.model_dump_json(indent=2), encoding="utf-8")
    svg_path = out_dir / "overlay_verify.svg"
    render_overlay_svg(dut, probe_plan, svg_path)

    cad_res = None
    intf_res = None
    preview_png_path: Path | None = None
    interference_mm3: float | None = None
    viewer_bundle: dict[str, Any] | None = None
    if gen_3d:
        if progress_cb:
            progress_cb("build_jig", 55, "正在生成 3D 针床与干涉核验…")
        cad_dir = out_dir / "cad_out"
        params = JigParams(margin_mm=margin_mm, enclosure_mode=enclosure_mode)
        cad_res = export_cad_outputs(dut, probe_plan, cad_dir, params)
        preview_png_path = cad_dir / "preview_views.png"
        intf_res = check_interference(
            dut,
            probe_plan,
            cad_res,
            params=params,
            render_png_path=preview_png_path,
        )
        export_solidworks_bundle(dut, probe_plan, cad_res, cad_dir, params)
        (cad_dir / "cad_build.json").write_text(cad_res.model_dump_json(indent=2), encoding="utf-8")
        (cad_dir / "interference_report.json").write_text(
            intf_res.model_dump_json(indent=2), encoding="utf-8"
        )
        interference_mm3 = float(intf_res.total_interference_volume_mm3)
        obj_text, obj_zip_b64 = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
        viewer_bundle = _register_viewer_bundle(
            dut,
            cad_dir,
            [
                ("bottom", "下托盘/底壳", "#38bdf8", -1.0, cad_res.tray_stl),
                ("top", "上压盖/上壳", "#f59e0b", 1.0, cad_res.lid_stl),
            ],
            obj_text=obj_text,
            obj_zip_b64=obj_zip_b64,
        )

    if build_report:
        if progress_cb:
            progress_cb("report", 85, "正在输出测试脚本与 HTML 报告…")
        pinout = export_pinout_json(probe_plan, out_dir / "pinout.json")
        generate_test_script(dut, probe_plan, out_dir / "test_runner.py")
        generate_html_report(
            dut,
            probe_plan,
            out_dir / "report.html",
            cad_result=cad_res,
            interference_report=intf_res,
            overlay_svg_path=svg_path,
            preview_png_path=preview_png_path,
            pinout_data=pinout,
        )
    if progress_cb:
        progress_cb("done", 100, "单板针床规划完成")
    return {
        "ok": bool(probe_plan.ok and (intf_res.ok if intf_res is not None else True)),
        "kind": "plan_jig",
        "project_name": dut.project_name,
        "board": board,
        "output_dir": str(out_dir.resolve()),
        "probe_count": len(probe_plan.probes),
        "target_net_count": len(probe_plan.target_nets),
        "coverage_ratio": round(float(probe_plan.coverage_ratio), 4),
        "alignment_strategy": probe_plan.alignment_strategy,
        "issues": [iss.model_dump() for iss in probe_plan.issues],
        "overlay_svg_b64": _file_to_b64(svg_path),
        "preview_png": str(preview_png_path.resolve()) if preview_png_path and preview_png_path.exists() else None,
        "preview_png_b64": _file_to_b64(preview_png_path),
        "interference_mm3": interference_mm3,
        "viewer_bundle": viewer_bundle,
        "files": _collect_artifact_files(out_dir),
    }


def _exec_gen_form(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
    cancel_ev: Any = None,
) -> dict[str, Any]:
    custom_recipe_obj = None
    raw_recipe = data.get("custom_recipe")
    if isinstance(raw_recipe, dict):
        try:
            custom_recipe_obj = CustomShellRecipe.model_validate(raw_recipe)
        except Exception as exc:
            raise _HttpError(400, f"invalid custom_recipe: {exc}") from exc
    try:
        params = FormShellParams(
            style=str(data.get("style", "robot")).lower(),  # type: ignore[arg-type]
            custom_recipe=custom_recipe_obj,
            wall_thickness_mm=float(data.get("wall_thickness_mm", 2.2)),
            clearance_mm=float(data.get("clearance_mm", 0.6)),
            led_windows=bool(data.get("led_windows", True)),
            generate_mold=bool(data.get("mold", False)),
            mold_target=str(data.get("mold_target", "outer")).lower(),  # type: ignore[arg-type]
            mold_mode=str(data.get("mold_mode", "solid")).lower(),  # type: ignore[arg-type]
            mold_type=str(data.get("mold_type", "silicone")).lower(),  # type: ignore[arg-type]
            allow_misaligned_ports=bool(data.get("allow_misaligned_ports", False)),
            optimize_print_orientation=bool(data.get("optimize_print_orientation", True)),
            fastener_type=str(data.get("fastener_type", "pin")).lower(),  # type: ignore[arg-type]
            vent_grille=bool(data.get("vent_grille", False)),
            auto_parting_z=bool(data.get("auto_parting_z", False)),
            draft_analysis=bool(data.get("draft_analysis", True)),
            render_preview_png=bool(data.get("render_preview_png", True)),
            render_exploded_png=bool(data.get("render_exploded_png", True)),
            export_hybrid_step=bool(data.get("export_hybrid_step", False)),
            vent_grille_pro=bool(data.get("vent_grille_pro", False)),
            vent_pattern=str(data.get("vent_pattern", "louver")).lower(),  # type: ignore[arg-type]
            led_light_tubes=bool(data.get("led_light_tubes", False)),
            top_engrave_text=str(data.get("top_engrave_text") or ""),
            battery_door=bool(data.get("battery_door", False)),
            oring_seal_groove=bool(data.get("oring_seal_groove", False)),
            oring_cs_mm=float(data.get("oring_cs_mm", 1.5)),
            oring_compression_pct=float(data.get("oring_compression_pct", 20.0)),
            print_profile=str(data.get("print_profile", "custom")).lower(),  # type: ignore[arg-type]
            plug_overmold_recess=bool(data.get("plug_overmold_recess", True)),
            header_top_cutouts=bool(data.get("header_top_cutouts", True)),
            header_cutout_margin_mm=float(data.get("header_cutout_margin_mm", 0.9)),
            acrylic_faceplate=bool(data.get("acrylic_faceplate", False)),
            faceplate_thickness_mm=float(data.get("faceplate_thickness_mm", 2.0)),
            faceplate_tolerance_mm=float(data.get("faceplate_tolerance_mm", 0.25)),
            cable_tie_anchors=bool(data.get("cable_tie_anchors", False)),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _HttpError(400, f"invalid parameters: {exc}") from exc

    res = generate_form_enclosure(
        dut, out_dir, params, progress_cb=progress_cb, cancel_event=cancel_ev
    )
    form_specs: list[tuple[str, str, str, float, str | Path | None]] = [
        ("bottom", "下壳", "#38bdf8", -1.0, res.bottom_shell_stl),
        ("top", "上壳", "#f59e0b", 1.0, res.top_shell_stl),
    ]
    if res.mold is not None:
        form_specs.append(("mold_bottom", "下模具", "#64748b", -1.6, res.mold.mold_bottom_stl))
        form_specs.append(("mold_top", "上模具", "#94a3b8", 1.6, res.mold.mold_top_stl))
    obj_text, obj_zip_b64 = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
    viewer_bundle = _register_viewer_bundle(
        dut,
        out_dir,
        form_specs,
        obj_text=obj_text,
        obj_zip_b64=obj_zip_b64,
    )
    return {
        "ok": res.ok,
        "kind": "gen_form",
        "project_name": dut.project_name,
        "style_or_mesh": res.style_or_mesh,
        "board": board,
        "output_dir": str(out_dir.resolve()),
        "preview_png": res.preview_png,
        "preview_png_b64": _file_to_b64(res.preview_png),
        "draft_heatmap_png": res.draft_heatmap_png,
        "draft_heatmap_b64": _file_to_b64(res.draft_heatmap_png),
        "draft_report": res.draft_report,
        "assembly_step": res.assembly_step,
        "interference_mm3": res.total_interference_volume_mm3,
        "warnings": res.warnings,
        "dfam_orientations": res.dfam_orientations,
        "exploded_view_png": res.exploded_view_png,
        "mechanical_bom_md": res.mechanical_bom_md,
        "mechanical_bom_csv": res.mechanical_bom_csv,
        "feature_meta": res.feature_meta,
        "boolean_engine": res.boolean_engine,
        "print_plate_3mf": res.print_plate_3mf,
        "print_profile_meta": res.print_profile_meta,
        "overmold_ports": res.overmold_ports,
        "header_cutouts": res.header_cutouts,
        "faceplate_dxf": res.faceplate_dxf,
        "faceplate_svg": res.faceplate_svg,
        "faceplate_meta": res.faceplate_meta,
        "viewer_bundle": viewer_bundle,
        "files": _collect_artifact_files(out_dir),
    }


def _exec_ai_shell(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
    cancel_ev: Any = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    provider = str(data.get("provider", "replay")).lower()
    mesh_path_raw = data.get("mesh_path")
    mesh_path_final: str | None = None
    image_path_final: str | None = None

    mesh_b64 = data.get("mesh_file_b64")
    if not mesh_b64 and mesh_path_raw:
        raise _HttpError(
            400,
            "server-side mesh_path is disabled on bridge API; upload mesh via mesh_file_b64",
        )
    if provider == "file" and not mesh_b64:
        raise _HttpError(400, "provider='file' requires mesh_file_b64 upload")
    if mesh_b64:
        raw_name = str(data.get("mesh_filename") or "uploaded.glb")
        suffix = Path(raw_name).suffix.lower()
        if suffix not in _ALLOWED_MESH_EXTS:
            raise _HttpError(400, f"unsupported mesh extension: {suffix}")
        try:
            raw_bytes = base64.b64decode(str(mesh_b64), validate=False)
        except Exception as exc:
            raise _HttpError(400, f"invalid mesh base64: {exc}") from exc
        if len(raw_bytes) > _MAX_UPLOAD_BYTES:
            raise _HttpError(413, "mesh file exceeds 30MB limit")
        safe_name = f"upload_{_safe_stem(Path(raw_name).stem)}{suffix}"
        upload_path = out_dir / safe_name
        upload_path.write_bytes(raw_bytes)
        mesh_path_final = str(upload_path.resolve())
        provider = "file"

    img_b64 = data.get("image_b64")
    if img_b64:
        raw_img_name = str(data.get("image_filename") or "concept.png")
        img_suffix = Path(raw_img_name).suffix.lower()
        if img_suffix in _ALLOWED_IMG_EXTS:
            try:
                img_bytes = base64.b64decode(str(img_b64), validate=False)
                if len(img_bytes) <= _MAX_UPLOAD_BYTES:
                    img_path = out_dir / f"concept_{_safe_stem(Path(raw_img_name).stem)}{img_suffix}"
                    img_path.write_bytes(img_bytes)
                    image_path_final = str(img_path.resolve())
            except Exception:
                pass

    try:
        raw_scale = data.get("scale")
        scale_val = float(raw_scale) if raw_scale not in (None, "", 0, "0") else None
        endpoint_raw = data.get("endpoint_url")
        req = MeshGenerationRequest(
            provider=provider,  # type: ignore[arg-type]
            prompt=str(data.get("prompt") or "极简圆润桌面小机器人外壳，带双耳装饰与正面凹槽"),
            image_path=image_path_final,
            mesh_path=mesh_path_final,
            endpoint_url=str(endpoint_raw).strip() if endpoint_raw else None,
            allow_private_endpoint=(os.environ.get("JIGCRAFT_ALLOW_PRIVATE_ENDPOINTS", "").strip() == "1"),
            up_axis="z" if str(data.get("up_axis", "y")).lower() == "z" else "y",
            export_step=bool(data.get("export_step", False)),
        )
        params = FormShellParams(
            auto_repair_mesh=bool(data.get("auto_repair_mesh", True)),
            wall_thickness_mm=float(data.get("wall_thickness_mm", 2.2)),
            clearance_mm=float(data.get("clearance_mm", 0.6)),
            scale=scale_val,
            mesh_rotate_z_deg=float(data.get("rotate_z_deg", 0.0)),
            generate_mold=bool(data.get("mold", False)),
            mold_target=str(data.get("mold_target", "outer")).lower(),  # type: ignore[arg-type]
            mold_mode=str(data.get("mold_mode", "solid")).lower(),  # type: ignore[arg-type]
            mold_type=str(data.get("mold_type", "silicone")).lower(),  # type: ignore[arg-type]
            fastener_type=str(data.get("fastener_type", "pin")).lower(),  # type: ignore[arg-type]
            vent_grille=bool(data.get("vent_grille", False)),
            auto_parting_z=bool(data.get("auto_parting_z", True)),
            draft_analysis=bool(data.get("draft_analysis", True)),
            render_preview_png=bool(data.get("render_preview_png", True)),
            render_exploded_png=bool(data.get("render_exploded_png", True)),
            export_hybrid_step=bool(data.get("export_hybrid_step", False)),
            allow_misaligned_ports=bool(data.get("allow_misaligned_ports", False)),
            optimize_print_orientation=bool(data.get("optimize_print_orientation", True)),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _HttpError(400, f"invalid parameters: {exc}") from exc

    res = run_ai_prompt_to_enclosure(
        dut, out_dir, req, params, progress_cb=progress_cb, cancel_event=cancel_ev
    )
    mg = res.mesh_generation
    fr = res.form_result
    ai_specs: list[tuple[str, str, str, float, str | Path | None]] = [
        ("bottom", "下壳", "#38bdf8", -1.0, fr.bottom_shell_stl),
        ("top", "上壳", "#f59e0b", 1.0, fr.top_shell_stl),
    ]
    if fr.mold is not None:
        ai_specs.append(("mold_bottom", "下模具", "#64748b", -1.6, fr.mold.mold_bottom_stl))
        ai_specs.append(("mold_top", "上模具", "#94a3b8", 1.6, fr.mold.mold_top_stl))
    obj_text, obj_zip_b64 = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
    viewer_bundle = _register_viewer_bundle(
        dut,
        out_dir,
        ai_specs,
        obj_text=obj_text,
        obj_zip_b64=obj_zip_b64,
    )
    return {
        "ok": fr.ok,
        "kind": "ai_shell",
        "project_name": dut.project_name,
        "board": board,
        "provider": mg.provider,
        "raw_watertight": mg.watertight_raw,
        "faces_raw": mg.faces_raw,
        "vertices_raw": mg.vertices_raw,
        "interference_mm3": fr.total_interference_volume_mm3,
        "boolean_engine": fr.boolean_engine,
        "preview_png": fr.preview_png,
        "preview_png_b64": _file_to_b64(fr.preview_png),
        "exploded_view_png": fr.exploded_view_png,
        "mechanical_bom_csv": fr.mechanical_bom_csv,
        "mechanical_bom_md": fr.mechanical_bom_md,
        "draft_heatmap_b64": _file_to_b64(fr.draft_heatmap_png),
        "draft_report": fr.draft_report,
        "assembly_step": fr.assembly_step,
        "output_dir": str(out_dir.resolve()),
        "warnings": fr.warnings,
        "viewer_bundle": viewer_bundle,
        "files": _collect_artifact_files(out_dir),
    }


def _exec_ai_codegen(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
    cancel_ev: Any = None,
    process_reg: Any = None,
    process_unreg: Any = None,
    initial_code_override: str | None = None,
) -> dict[str, Any]:
    mode = str(data.get("mode", "prompt")).lower()
    prompt = str(data.get("prompt") or "圆角工业盒，带顶部视窗")
    raw_code = data.get("code")
    initial_code = (
        initial_code_override
        if initial_code_override is not None
        else (str(raw_code) if mode == "code" and raw_code is not None else None)
    )
    graft_outer = bool(data.get("graft_outer", False))
    try:
        max_attempts = max(1, min(5, int(data.get("max_attempts", 3) or 3)))
        timeout_sec = max(5.0, min(60.0, float(data.get("timeout_sec", 30.0) or 30.0)))
        simulate_clash = bool(data.get("simulate_clash", False))
        fp = FormShellParams(
            wall_thickness_mm=float(data.get("wall_thickness_mm", 2.2)),
            clearance_mm=float(data.get("clearance_mm", 0.6)),
            fastener_type=str(data.get("fastener_type", "pin")).lower(),  # type: ignore[arg-type]
            vent_grille=bool(data.get("vent_grille", False)),
            vent_grille_pro=bool(data.get("vent_grille_pro", False)),
            led_windows=bool(data.get("led_windows", True)),
            led_light_tubes=bool(data.get("led_light_tubes", False)),
            battery_door=bool(data.get("battery_door", False)),
            oring_seal_groove=bool(data.get("oring_seal_groove", False)),
            generate_mold=bool(data.get("mold", False)),
            mold_mode=str(data.get("mold_mode", "solid")).lower(),  # type: ignore[arg-type]
            mold_type=str(data.get("mold_type", "silicone")).lower(),  # type: ignore[arg-type]
            optimize_print_orientation=bool(data.get("optimize_print_orientation", True)),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _HttpError(400, f"invalid parameters: {exc}") from exc

    loop_res = run_self_healing_codegen(
        dut,
        out_dir,
        prompt=prompt,
        initial_code=initial_code,
        preset=(str(data.get("preset") or "").strip() or None),
        enable_vision_reflection=bool(data.get("enable_vision_reflection", False)),
        graft_outer=graft_outer,
        max_attempts=max_attempts,
        timeout_sec=timeout_sec,
        simulate_clash=simulate_clash,
        form_params=fp,
        cancel_event=cancel_ev,
        progress_cb=progress_cb,
        process_reg=process_reg,
        process_unreg=process_unreg,
    )

    obj_text_cg, obj_zip_cg = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
    attempt_payloads: list[dict[str, Any]] = []
    for att in loop_res.attempts:
        specs: list[tuple[Any, ...]] = []
        if att.bottom_shell_stl:
            specs.append(("bottom", "下壳", "#38bdf8", -1.0, att.bottom_shell_stl))
        if att.top_shell_stl:
            specs.append(("top", "上壳", "#f59e0b", 1.0, att.top_shell_stl))
        if not specs and att.result_stl:
            specs.append(("result", "实体", "#38bdf8", 0.0, att.result_stl))
        if not specs and att.outer_solid_stl:
            specs.append(("outer", "外廓", "#38bdf8", 0.0, att.outer_solid_stl, 0.72, False))
        if att.mold_bottom_stl:
            specs.append(("mold_bottom", "下模具", "#64748b", -1.6, att.mold_bottom_stl))
        if att.mold_top_stl:
            specs.append(("mold_top", "上模具", "#94a3b8", 1.6, att.mold_top_stl, 0.72, False))
        if att.clash_overlay_stl:
            specs.append(("clash", "干涉红区", "#ef4444", 0.0, att.clash_overlay_stl, 0.78, True))

        att_dir = out_dir / f"attempt_{att.attempt_index}"
        att_bundle = (
            _register_viewer_bundle(
                dut,
                att_dir if att_dir.exists() else out_dir,
                specs,
                obj_text=obj_text_cg,
                obj_zip_b64=obj_zip_cg,
            )
            if specs
            else None
        )
        attempt_payloads.append(
            {
                "attempt_index": att.attempt_index,
                "ok": att.ok,
                "stage_failed": att.stage_failed,
                "output_mode": att.output_mode,
                "source": att.source,
                "brep_valid": att.brep_valid,
                "watertight": att.watertight,
                "single_body": att.single_body,
                "interference_mm3": att.interference_mm3,
                "total_volume_mm3": att.total_volume_mm3,
                "interference_delta_mm3": att.interference_delta_mm3,
                "volume_delta_mm3": att.volume_delta_mm3,
                "elapsed_ms": att.elapsed_ms,
                "extents_mm": att.extents_mm,
                "has_clash_overlay": bool(att.clash_overlay_stl),
                "clashes": [c.model_dump() for c in att.clashes],
                "diagnostics": att.diagnostics,
                "code": att.code,
                "code_diff_unified": att.code_diff_unified,
                "code_diff_lines": [d.model_dump() for d in att.code_diff_lines],
                "preview_png": att.preview_png,
                "preview_png_b64": _file_to_b64(att.preview_png),
                "draft_heatmap_b64": _file_to_b64(att.draft_heatmap_png),
                "viewer_bundle": att_bundle,
            }
        )

    final_payload = attempt_payloads[-1] if attempt_payloads else {}
    return {
        "ok": loop_res.ok,
        "kind": "ai_codegen",
        "project_name": dut.project_name,
        "board": board,
        "source": loop_res.source,
        "graft_outer": loop_res.graft_outer,
        "final_attempt_index": loop_res.final_attempt_index,
        "final_code": loop_res.final_code,
        "attempts": attempt_payloads,
        "preview_png": final_payload.get("preview_png"),
        "preview_png_b64": final_payload.get("preview_png_b64", ""),
        "draft_heatmap_b64": final_payload.get("draft_heatmap_b64", ""),
        "viewer_bundle": final_payload.get("viewer_bundle"),
        "output_dir": str(out_dir.resolve()),
        "files": _collect_artifact_files(out_dir),
    }

