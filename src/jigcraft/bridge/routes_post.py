"""桥接服务 POST 路由处理器（按领域拆分）。"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from jigcraft.bridge.assets import (
    _collect_artifact_files,
    _dut_telemetry,
    _file_to_b64,
    _safe_stem,
    _snapshot_to_dut,
)
from jigcraft.bridge.executors import (
    _exec_ai_codegen,
    _exec_ai_shell,
    _exec_gen_form,
    _exec_plan_jig,
)
from jigcraft.bridge.http_security import _HttpError, _MAX_DXF_BYTES
from jigcraft.bridge.viewer_store import (
    _register_multiboard_viewer_bundle,
    _register_viewer_bundle,
    _resolve_snapshot_obj3d,
)
from jigcraft.cad.builder_b123d import JigParams
from jigcraft.cad.custom_recipe import parse_prompt_to_recipe
from jigcraft.cad.wish_studio import (
    QUICK_CAPSULES,
    WishDesignState,
    apply_wish_patch,
    build_grill_questions,
    build_print_guide,
    compile_wish_to_form_params,
    create_initial_state,
    list_style_gallery,
)
from jigcraft.cad.multiboard import (
    MultiBoardShellParams,
    check_stackup_clearance,
    generate_multiboard_enclosure,
)
from jigcraft.eda.carrier_pcb import export_carrier_fab_pack, prepare_carrier_pcb_args
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.dxf_sync import prepare_dxf_clone_args, sync_dxf_to_lceda
from jigcraft.eda.extractor import apply_component_overrides
from jigcraft.eda.height_catalog import (
    apply_height_catalog,
    delete_catalog_entry,
    get_height_catalog_path,
    load_height_catalog,
    upsert_catalog_entries,
)
from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.eda.native_shell import export_native_shell_epcb2
from jigcraft.ir.models import ComponentOverride, DutIR
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.panel_dft import build_panel_dft_bundle
from jigcraft.solver.svg_overlay import render_overlay_svg


def _handle_jobs_and_utils_post(handler: Any, data: dict[str, Any]) -> bool:
    if handler.path.startswith("/api/jobs/") and handler.path.endswith("/cancel"):
        job_id = handler.path[len("/api/jobs/") : -len("/cancel")].strip("/")
        jm = handler._get_job_manager()
        cancelled = jm.cancel(job_id)
        if cancelled is None:
            handler._send_json(404, {"ok": False, "error": "job not found"})
            return True
        handler._send_json(200, {"ok": True, "job": cancelled})
        return True
    if handler.path == "/api/open-dir":
        raw_path = str((data or {}).get("path") or "").strip() if isinstance(data, dict) else ""
        if not raw_path:
            handler._send_json(400, {"ok": False, "error": "missing path"})
            return True
        root = handler._base_out_root().resolve()
        target = Path(raw_path).resolve()
        if target != root and root not in target.parents:
            handler._send_json(403, {"ok": False, "error": "path outside bridge output directory"})
            return True
        if not target.exists():
            handler._send_json(404, {"ok": False, "error": "path not found"})
            return True
        if target.is_file():
            target = target.parent
        if os.environ.get("JIGCRAFT_DISABLE_OS_OPEN", "").strip() == "1":
            handler._send_json(200, {"ok": True, "opened": str(target), "dry_run": True})
            return True
        try:
            if sys.platform == "win32":
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"open-dir failed: {exc}"})
            return True
        handler._send_json(200, {"ok": True, "opened": str(target)})
        return True
    if handler.path == "/api/jobs":
        if not isinstance(data, dict):
            handler._send_json(400, {"ok": False, "error": "job payload must be an object"})
            return True
        kind = str(data.get("kind") or "").strip().lower()
        if kind not in {"ai_codegen", "ai_shell", "gen_form", "plan_jig", "multiboard_shell"}:
            handler._send_json(400, {"ok": False, "error": f"unsupported job kind: {kind}"})
            return True
        if kind == "multiboard_shell":
            try:
                assembly_job = handler._parse_assembly_payload(data)
            except Exception as exc:
                handler._send_json(422, {"ok": False, "error": f"multiboard payload invalid: {exc}"})
                return True
            jm = handler._get_job_manager()
            stem_mb = _safe_stem(assembly_job.assembly_name)
            out_dir_mb_job = handler._base_out_root() / stem_mb / "job_multiboard_shell"
            job_data_mb = dict(data)

            def _mb_worker(
                _jid: str,
                cancel_ev: threading.Event,
                progress_cb: Any,
                _reg: Any,
                _unreg: Any,
            ) -> dict[str, Any]:
                progress_cb("align", 25, "对齐多板坐标并检测板间净空")
                if cancel_ev.is_set():
                    raise RuntimeError("cancelled")
                mp_j = MultiBoardShellParams(
                    style=str(job_data_mb.get("style", "box_rounded")).lower(),  # type: ignore[arg-type]
                    wall_thickness_mm=float(job_data_mb.get("wall_thickness_mm", 2.2)),
                    clearance_mm=float(job_data_mb.get("clearance_mm", 0.8)),
                    fastener_type=str(job_data_mb.get("fastener_type", "m2_insert")).lower(),  # type: ignore[arg-type]
                    led_windows=bool(job_data_mb.get("led_windows", True)),
                    semantic_cutouts=bool(job_data_mb.get("semantic_cutouts", True)),
                    vent_grille_pro=bool(job_data_mb.get("vent_grille_pro", False)),
                    top_engrave_text=str(job_data_mb.get("top_engrave_text") or ""),
                    safety_margin_mm=float(job_data_mb.get("safety_margin_mm", 1.0)),
                    auto_fix_standoff=bool(job_data_mb.get("auto_fix_standoff", False)),
                    render_static_pngs=bool(job_data_mb.get("render_static_pngs", True)),
                    print_profile=str(job_data_mb.get("print_profile", "custom")).lower(),  # type: ignore[arg-type]
                )
                progress_cb("build", 60, "构建水密多板外壳、爆炸图与铜柱 BOM")
                mb_obj_map_j = handler._extract_assembly_obj3d_map(job_data_mb, assembly_job)
                res_j = generate_multiboard_enclosure(
                    assembly_job, out_dir_mb_job, mp_j, board_obj3d_map=mb_obj_map_j
                )
                vb_j = _register_multiboard_viewer_bundle(res_j, assembly=assembly_job)
                progress_cb("done", 100, "完成多板装配校核")
                return {
                    "ok": res_j.ok,
                    "kind": "multiboard_shell",
                    "project_name": assembly_job.assembly_name,
                    "output_dir": str(out_dir_mb_job.resolve()),
                    "result": res_j.model_dump(),
                    "preview_png": res_j.preview_png,
                    "preview_png_b64": _file_to_b64(res_j.preview_png),
                    "exploded_view_png": res_j.exploded_view_png,
                    "exploded_view_png_b64": _file_to_b64(res_j.exploded_view_png),
                    "mechanical_bom_rows": res_j.mechanical_bom_rows,
                    "viewer_bundle": vb_j,
                    "files": _collect_artifact_files(out_dir_mb_job),
                }

            rec = jm.submit(
                kind="multiboard_shell",
                project_name=assembly_job.assembly_name,
                prompt=f"{assembly_job.assembly_name} ({len(assembly_job.boards)} boards)",
                worker_fn=_mb_worker,
            )
            handler._send_json(202, {"ok": True, "job": rec})
            return True
        snap = data.get("snapshot")
        if not isinstance(snap, dict):
            handler._send_json(400, {"ok": False, "error": "snapshot payload must be a JSON object"})
            return True
        try:
            dut_job = _snapshot_to_dut(snap)
            persisted_ov = handler._load_overrides(dut_job.project_uuid or dut_job.project_name)
            inline_ov = data.get("component_overrides") if isinstance(data.get("component_overrides"), list) else []
            apply_component_overrides(dut_job, persisted_ov + inline_ov)
        except Exception as exc:
            handler._send_json(422, {"ok": False, "error": f"snapshot extraction failed: {exc}"})
            return True
        jm = handler._get_job_manager()
        prompt_str = str(data.get("prompt") or "")
        resume_job_id = str(data.get("resume_from_job_id") or "").strip()
        resume_attempt = data.get("resume_attempt_index")
        initial_code_override: str | None = None
        if resume_job_id and resume_attempt is not None:
            initial_code_override = jm.get_attempt_code(resume_job_id, int(resume_attempt))
        out_dir_job = handler._resolve_out_dir(data, dut_job, f"job_{kind}")
        job_data = dict(data)

        board_job = _dut_telemetry(dut_job)

        def _worker(
            _jid: str,
            cancel_ev: threading.Event,
            progress_cb: Any,
            reg_proc: Any,
            unreg_proc: Any,
        ) -> dict[str, Any]:
            if kind == "gen_form":
                return _exec_gen_form(
                    dut_job, board_job, job_data, out_dir_job,
                    progress_cb=progress_cb, cancel_ev=cancel_ev,
                )
            if kind == "ai_codegen":
                return _exec_ai_codegen(
                    dut_job, board_job, job_data, out_dir_job,
                    progress_cb=progress_cb, cancel_ev=cancel_ev,
                    process_reg=reg_proc, process_unreg=unreg_proc,
                    initial_code_override=initial_code_override,
                )
            if kind == "ai_shell":
                return _exec_ai_shell(
                    dut_job, board_job, job_data, out_dir_job,
                    progress_cb=progress_cb, cancel_ev=cancel_ev,
                )
            return _exec_plan_jig(
                dut_job, board_job, job_data, out_dir_job, progress_cb=progress_cb,
            )

        rec = jm.submit(kind, _worker, project_name=dut_job.project_name, prompt=prompt_str)  # type: ignore[arg-type]
        handler._send_json(
            202,
            {
                "ok": True,
                "job_id": rec["job_id"],
                "status": rec["status"],
                "status_url": f"/api/jobs/{rec['job_id']}",
                "events_url": f"/api/jobs/{rec['job_id']}/events",
            },
        )
        return True
    return False


def _handle_audit_no_snapshot_post(handler: Any, data: dict[str, Any]) -> bool:
    if handler.path == "/api/component-overrides":
        project_key = str((data or {}).get("project") or (data or {}).get("project_name") or "").strip()
        if not project_key:
            handler._send_json(400, {"ok": False, "error": "missing project key"})
            return True
        raw_ovs = (data or {}).get("overrides") or []
        if not isinstance(raw_ovs, list):
            handler._send_json(400, {"ok": False, "error": "overrides must be a list"})
            return True
        saved = handler._save_overrides(project_key, raw_ovs)
        save_to_catalog = bool((data or {}).get("save_to_catalog", True))
        catalog_updated = 0
        if save_to_catalog and saved:
            cat_res = upsert_catalog_entries(saved)
            catalog_updated = int(cat_res.get("updated_keys", 0))
        handler._send_json(
            200,
            {
                "ok": True,
                "project": project_key,
                "overrides": saved,
                "catalog_updated": catalog_updated,
            },
        )
        return True

    if handler.path == "/api/height-catalog":
        action = str((data or {}).get("action") or "upsert").strip().lower()
        if action == "delete":
            key_type = str((data or {}).get("key_type") or "footprint").strip().lower()
            if key_type not in {"supplier_id", "footprint"}:
                handler._send_json(400, {"ok": False, "error": "key_type must be supplier_id or footprint"})
                return True
            key = str((data or {}).get("key") or "").strip()
            if not key:
                handler._send_json(400, {"ok": False, "error": "missing key"})
                return True
            deleted = delete_catalog_entry(key_type, key)  # type: ignore[arg-type]
            cat = load_height_catalog()
            handler._send_json(200, {"ok": True, "deleted": deleted, "path": str(get_height_catalog_path()), **cat})
            return True
        raw_entries = (data or {}).get("entries")
        if raw_entries is None and isinstance(data, dict) and ("supplier_id" in data or "footprint" in data):
            raw_entries = [data]
        if not isinstance(raw_entries, list):
            handler._send_json(400, {"ok": False, "error": "entries must be a list"})
            return True
        cat_res = upsert_catalog_entries(raw_entries)
        handler._send_json(200, {"ok": True, **cat_res})
        return True
    return False


def _handle_multiboard_post(handler: Any, data: dict[str, Any]) -> bool:
    if handler.path == "/api/multiboard/check":
        assembly = handler._parse_assembly_payload(data)
        margin = float((data or {}).get("safety_margin_mm", 1.0))
        report = check_stackup_clearance(assembly, safety_margin_mm=margin)
        handler._send_json(200, {"ok": report.ok, "report": report.model_dump()})
        return True

    if handler.path == "/api/multiboard/generate":
        assembly = handler._parse_assembly_payload(data)
        mp = MultiBoardShellParams(
            style=str((data or {}).get("style", "box_rounded")).lower(),  # type: ignore[arg-type]
            wall_thickness_mm=float((data or {}).get("wall_thickness_mm", 2.2)),
            clearance_mm=float((data or {}).get("clearance_mm", 0.8)),
            fastener_type=str((data or {}).get("fastener_type", "m2_insert")).lower(),  # type: ignore[arg-type]
            led_windows=bool((data or {}).get("led_windows", True)),
            semantic_cutouts=bool((data or {}).get("semantic_cutouts", True)),
            vent_grille_pro=bool((data or {}).get("vent_grille_pro", False)),
            top_engrave_text=str((data or {}).get("top_engrave_text") or ""),
            safety_margin_mm=float((data or {}).get("safety_margin_mm", 1.0)),
            auto_fix_standoff=bool((data or {}).get("auto_fix_standoff", False)),
            render_static_pngs=bool((data or {}).get("render_static_pngs", True)),
            print_profile=str((data or {}).get("print_profile", "custom")).lower(),  # type: ignore[arg-type]
        )
        stem = _safe_stem(assembly.assembly_name)
        out_dir_mb = handler._base_out_root() / stem / "multiboard_shell"
        mb_obj_map = handler._extract_assembly_obj3d_map(data, assembly)
        res_mb = generate_multiboard_enclosure(
            assembly, out_dir_mb, mp, board_obj3d_map=mb_obj_map
        )
        vb_mb = _register_multiboard_viewer_bundle(res_mb, assembly=assembly)
        handler._send_json(
            200,
            {
                "ok": res_mb.ok,
                "result": res_mb.model_dump(),
                "output_dir": str(out_dir_mb.resolve()),
                "preview_png": res_mb.preview_png,
                "preview_png_b64": _file_to_b64(res_mb.preview_png),
                "exploded_view_png": res_mb.exploded_view_png,
                "exploded_view_png_b64": _file_to_b64(res_mb.exploded_view_png),
                "mechanical_bom_rows": res_mb.mechanical_bom_rows,
                "viewer_bundle": vb_mb,
                "files": _collect_artifact_files(out_dir_mb),
            },
        )
        return True
    return False


def _handle_enclosure_post(handler: Any, data: dict[str, Any], dut: DutIR, board: dict[str, Any]) -> bool:
    if handler.path == "/api/gen-form":
        out_dir = handler._resolve_out_dir(data, dut, "form_shell")
        try:
            resp = _exec_gen_form(dut, board, data, out_dir)
        except _HttpError as exc:
            handler._send_json(exc.status, {"ok": False, "error": exc.message})
            return True
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"form generation failed: {exc}"})
            return True
        handler._send_json(200, resp)
        return True

    if handler.path == "/api/gen-shell":
        out_dir = handler._resolve_out_dir(data, dut, "native_shell")
        shell_type = "DRAWER" if str(data.get("shell_type", "T&B")).upper() == "DRAWER" else "T&B"
        raw_margin = data.get("margin_mm")
        try:
            margin_mm = float(raw_margin) if raw_margin not in (None, "") else None
            raw_inner_h = data.get("enclosure_inner_height_mm")
            inner_h = float(raw_inner_h) if raw_inner_h not in (None, "") else None
            validate = bool(data.get("validate", True))
            out_epcb2 = out_dir / "native_shell.epcb2"
            params = JigParams(
                margin_mm=margin_mm if margin_mm is not None else 8.0,
                enclosure_mode=margin_mm is None,
                enclosure_inner_height_mm=inner_h,
            )
        except (ValidationError, ValueError, TypeError) as exc:
            handler._send_json(400, {"ok": False, "error": f"invalid parameters: {exc}"})
            return True
        try:
            res = export_native_shell_epcb2(
                dut,
                out_epcb2,
                params=params,
                shell_type=shell_type,  # type: ignore[arg-type]
                validate=validate,
            )
        except LcedaCliError as exc:
            # 校验器缺失或失败时先保证离线文件仍落盘，并明确返回 validation_ok=False
            try:
                res = export_native_shell_epcb2(
                    dut,
                    out_epcb2,
                    params=params,
                    shell_type=shell_type,  # type: ignore[arg-type]
                    validate=False,
                )
            except Exception as inner_exc:
                handler._send_json(500, {"ok": False, "error": f"native shell failed: {inner_exc}"})
                return True
            handler._send_json(
                200,
                {
                    "ok": False,
                    "project_name": dut.project_name,
                    "board": board,
                    "epcb2_path": res.epcb2_path,
                    "shell_type": res.shell_type,
                    "crease_count": res.crease_count,
                    "slot_count": res.slot_count,
                    "entity_count": res.entity_count,
                    "validated": True,
                    "validation_ok": False,
                    "validation_summary": {"error": exc.message, "code": exc.code},
                    "output_dir": str(out_dir.resolve()),
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return True
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"native shell failed: {exc}"})
            return True

        overall_ok = True if not validate else bool(res.validation_ok)
        handler._send_json(
            200,
            {
                "ok": overall_ok,
                "project_name": dut.project_name,
                "board": board,
                "epcb2_path": res.epcb2_path,
                "shell_type": res.shell_type,
                "crease_count": res.crease_count,
                "slot_count": res.slot_count,
                "entity_count": res.entity_count,
                "validated": res.validated,
                "validation_ok": res.validation_ok,
                "validation_summary": res.validation_summary,
                "output_dir": str(out_dir.resolve()),
                "files": _collect_artifact_files(out_dir),
            },
        )
        return True
    return False


def _handle_tools_post(handler: Any, data: dict[str, Any], dut: DutIR, board: dict[str, Any]) -> bool:
    if handler.path == "/api/plan-jig":
        out_dir = handler._resolve_out_dir(data, dut, "dft_jig")
        try:
            resp = _exec_plan_jig(dut, board, data, out_dir)
        except _HttpError as exc:
            handler._send_json(exc.status, {"ok": False, "error": exc.message})
            return True
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"plan-jig failed: {exc}"})
            return True
        handler._send_json(200, resp)
        return True

    if handler.path == "/api/plan-carrier-pcb":
        out_dir = handler._resolve_out_dir(data, dut, "carrier_pcb")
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
        try:
            margin_mm = float(data.get("margin_mm", 8.0))
        except (ValueError, TypeError) as exc:
            handler._send_json(400, {"ok": False, "error": f"invalid parameters: {exc}"})
            return True
        outline_mode = "rect" if str(data.get("outline_mode", "polygon")).lower() == "rect" else "polygon"
        breakout_tpl = str(data.get("breakout_template", "header_254")).lower()
        if breakout_tpl not in {"header_254", "xh_254", "typec_debug", "bnc_banana"}:
            breakout_tpl = "header_254"
        enable_gnd_pour = bool(data.get("enable_gnd_pour", True))
        run_autoroute = bool(data.get("run_autoroute", True))
        raw_carrier_name = data.get("carrier_name")
        carrier_name = str(raw_carrier_name).strip() if raw_carrier_name else None
        try:
            probe_plan = plan_probes(
                dut,
                target_nets=net_list,
                probe_type=probe_type,  # type: ignore[arg-type]
                allow_vias=allow_vias,
                allow_downgrade=allow_downgrade,
            )
            if not probe_plan.probes:
                handler._send_json(
                    400,
                    {
                        "ok": False,
                        "error": "未找到可放置的镜像测试探针，请先开启允许过孔/自动降级或检查底面露铜焊盘",
                        "issues": [iss.model_dump() for iss in probe_plan.issues],
                    },
                )
                return True
            geom, eda_args = prepare_carrier_pcb_args(
                dut,
                probe_plan,
                carrier_name=carrier_name,
                margin_mm=margin_mm,
                run_autoroute=run_autoroute,
                outline_mode=outline_mode,  # type: ignore[arg-type]
                breakout_template=breakout_tpl,  # type: ignore[arg-type]
                enable_gnd_pour=enable_gnd_pour,
            )
            svg_path = out_dir / "carrier_overlay_verify.svg"
            render_overlay_svg(dut, probe_plan, svg_path)
            (out_dir / "carrier_plan_args.json").write_text(
                json.dumps(eda_args, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"plan-carrier-pcb failed: {exc}"})
            return True
        handler._send_json(
            200,
            {
                "ok": True,
                "project_name": dut.project_name,
                "board": board,
                "carrier_name": eda_args["carrierName"],
                "carrier_bbox_mm": geom["carrier_bbox_mm"],
                "outline_mode": geom["outline_mode"],
                "probe_count": len(probe_plan.probes),
                "mounting_holes_mm": geom["mh_coords_mm"],
                "eda_args": eda_args,
                "overlay_svg_b64": _file_to_b64(svg_path),
                "output_dir": str(out_dir.resolve()),
                "issues": [iss.model_dump() for iss in probe_plan.issues],
                "files": _collect_artifact_files(out_dir),
            },
        )
        return True

    if handler.path == "/api/panel-dft":
        out_dir = handler._resolve_out_dir(data, dut, "panel_dft")
        probe_type = str(data.get("probe_type", "P75")).upper()
        if probe_type not in {"P100", "P75", "P50"}:
            probe_type = "P75"
        try:
            cols = max(1, min(6, int(data.get("cols", 2))))
            rows = max(1, min(6, int(data.get("rows", 2))))
            gap_x_mm = float(data.get("gap_x_mm", 3.0))
            gap_y_mm = float(data.get("gap_y_mm", 3.0))
            rail_y_mm = float(data.get("rail_y_mm", 5.0))
            gen_3d = bool(data.get("generate_3d", False))
            res = build_panel_dft_bundle(
                dut,
                out_dir,
                cols=cols,
                rows=rows,
                gap_x_mm=gap_x_mm,
                gap_y_mm=gap_y_mm,
                rail_y_mm=rail_y_mm,
                probe_type=probe_type,  # type: ignore[arg-type]
                generate_3d=gen_3d,
            )
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"panel-dft failed: {exc}"})
            return True
        handler._send_json(
            200,
            {
                "ok": bool(res.ok),
                "project_name": dut.project_name,
                "board": board,
                "cols": res.cols,
                "rows": res.rows,
                "slot_count": res.slot_count,
                "panel_width_mm": res.panel_width_mm,
                "panel_height_mm": res.panel_height_mm,
                "total_probes": res.total_probes,
                "probes_per_slot": res.probes_per_slot,
                "overlay_svg_b64": _file_to_b64(res.panel_overlay_svg),
                "output_dir": str(out_dir.resolve()),
                "warnings": res.warnings,
                "files": _collect_artifact_files(out_dir),
            },
        )
        return True
    if handler.path == "/api/ai-shell":
        out_dir = handler._resolve_out_dir(data, dut, "ai_shell")
        try:
            resp = _exec_ai_shell(dut, board, data, out_dir)
        except _HttpError as exc:
            handler._send_json(exc.status, {"ok": False, "error": exc.message})
            return True
        except ValueError as exc:
            handler._send_json(400, {"ok": False, "error": f"invalid ai-shell request: {exc}"})
            return True
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"ai-shell failed: {exc}"})
            return True
        handler._send_json(200, resp)
        return True

    if handler.path == "/api/ai-codegen":
        out_dir = handler._resolve_out_dir(data, dut, "ai_codegen")
        try:
            resp = _exec_ai_codegen(dut, board, data, out_dir)
        except _HttpError as exc:
            handler._send_json(exc.status, {"ok": False, "error": exc.message})
            return True
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"ai-codegen failed: {exc}"})
            return True
        handler._send_json(200, resp)
        return True

    if handler.path == "/api/sync-dxf":
        out_dir = handler._resolve_out_dir(data, dut, "dxf_sync")
        dxf_b64 = data.get("dxf_b64")
        raw_dxf_name = str(data.get("dxf_filename") or "modified_layout.dxf")
        suffix = Path(raw_dxf_name).suffix.lower()
        if suffix != ".dxf":
            handler._send_json(400, {"ok": False, "error": f"仅支持 .dxf 文件，当前为: {suffix or '(无后缀)'}"})
            return True
        if not dxf_b64:
            handler._send_json(400, {"ok": False, "error": "缺少 dxf_b64 文件内容"})
            return True
        try:
            dxf_bytes = base64.b64decode(str(dxf_b64), validate=True)
        except Exception as exc:
            handler._send_json(400, {"ok": False, "error": f"dxf_b64 解码失败: {exc}"})
            return True
        if len(dxf_bytes) > _MAX_DXF_BYTES:
            handler._send_json(413, {"ok": False, "error": "DXF 文件超过 10MB 限制"})
            return True
        dxf_path = out_dir / f"upload_{_safe_stem(Path(raw_dxf_name).stem)}.dxf"
        dxf_path.write_bytes(dxf_bytes)
        regen_3d = bool(data.get("regenerate_3d", True))
        raw_clone = data.get("clone_name")
        clone_name = str(raw_clone).strip() if raw_clone else None
        try:
            res = sync_dxf_to_lceda(
                None,
                None,
                dut,
                dxf_path,
                out_dir,
                clone_name=clone_name,
                regenerate_3d=regen_3d,
            )
            updated_ir = DutIR.model_validate_json(Path(res.updated_ir_path).read_text(encoding="utf-8")) if res.updated_ir_path else dut
            live_apply_args = prepare_dxf_clone_args(updated_ir, clone_name=clone_name, project_uuid=dut.project_uuid)
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"sync-dxf failed: {exc}"})
            return True

        preview_png_path: Path | None = None
        viewer_bundle: dict[str, Any] | None = None
        if res.regenerated_cad_dir:
            cad_dir = Path(res.regenerated_cad_dir)
            p_png = cad_dir / "preview_views.png"
            if p_png.exists():
                preview_png_path = p_png
            obj_text_dxf, obj_zip_dxf = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
            viewer_bundle = _register_viewer_bundle(
                updated_ir,
                cad_dir,
                [
                    ("bottom", "改版下托盘", "#38bdf8", -1.0, cad_dir / "tray.stl"),
                    ("top", "改版上压盖", "#f59e0b", 1.0, cad_dir / "lid.stl"),
                ],
                obj_text=obj_text_dxf,
                obj_zip_b64=obj_zip_dxf,
            )
        highlight_designators = sorted(
            {v.designator for v in res.diff.clearance_violations if v.designator}
        )
        handler._send_json(
            200,
            {
                "ok": bool(res.ok),
                "project_name": dut.project_name,
                "board": board,
                "diff": res.diff.model_dump(),
                "highlight_designators": highlight_designators,
                "live_apply_args": live_apply_args,
                "preview_png_b64": _file_to_b64(preview_png_path),
                "viewer_bundle": viewer_bundle,
                "output_dir": str(out_dir.resolve()),
                "files": _collect_artifact_files(out_dir),
            },
        )
        return True

    return False


def _handle_audit_post(handler: Any, data: dict[str, Any], dut: DutIR, board: dict[str, Any]) -> bool:
    if handler.path == "/api/inspect":
        handler._send_json(200, {"ok": True, "project_name": dut.project_name, "board": board})
        return True

    if handler.path == "/api/audit":
        try:
            report = audit_dut(dut)
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"audit failed: {exc}"})
            return True
        highlight_designators = sorted({f.designator for f in report.findings if f.designator})
        handler._send_json(
            200,
            {
                "ok": report.passed,
                "project_name": report.project_name,
                "project_key": dut.project_uuid or dut.project_name,
                "board": board,
                "error_count": report.error_count,
                "warning_count": report.warning_count,
                "highlight_designators": highlight_designators,
                "issues": [f.model_dump() for f in report.findings],
                "uncertain_components": report.uncertain_components,
                "height_summary": report.height_summary,
            },
        )
        return True
    return False


def _handle_no_snapshot_misc_post(handler: Any, data: dict[str, Any]) -> bool:
    if handler.path == "/api/export-carrier-fab":
        stem = _safe_stem(str((data or {}).get("stem") or "carrier_pcb"))
        carrier_uuid = (data or {}).get("carrier_pcb_uuid")
        requested_sid = str((data or {}).get("session_id") or "").strip()
        out_dir = handler._base_out_root() / stem / "carrier_fab"
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            client = LcedaClient.auto_detect()
            sessions = [
                s for s in client.session_list()
                if str(s.get("status") or "").lower() not in {"closed", "error"}
            ]
            chosen = None
            if requested_sid:
                chosen = next((s for s in sessions if str(s.get("sessionId")) == requested_sid), None)
            if chosen is None:
                chosen = next((s for s in sessions if s.get("path")), sessions[0] if sessions else None)
            sid = str(chosen["sessionId"]) if chosen else client.open_session(headless=False)
            opened = chosen is None
            try:
                res = export_carrier_fab_pack(
                    client,
                    sid,
                    out_dir,
                    stem=stem,
                    carrier_pcb_uuid=str(carrier_uuid) if carrier_uuid else None,
                )
            finally:
                if opened:
                    client.close_session(sid, destroy=True)
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"export-carrier-fab failed: {exc}"})
            return True
        handler._send_json(200, res)
        return True
    if handler.path == "/api/wish/gallery" and isinstance(data, dict) and not data.get("snapshot") and "outline" not in data:
        handler._send_json(
            200,
            {
                "ok": True,
                "gallery": list_style_gallery(None),
                "quick_capsules": QUICK_CAPSULES,
            },
        )
        return True
    if handler.path == "/api/parse-recipe":
        prompt = str(data.get("prompt", "")) if isinstance(data, dict) else ""
        try:
            parsed = parse_prompt_to_recipe(prompt)
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"parse-recipe failed: {exc}"})
            return True
        handler._send_json(
            200,
            {
                "ok": True,
                "recipe": parsed.recipe.model_dump(),
                "fastener_type": parsed.fastener_type,
                "vent_grille": parsed.vent_grille,
                "generate_mold": parsed.generate_mold,
                "source": parsed.source,
                "matched_notes": parsed.matched_notes,
            },
        )
        return True
    return False


def _parse_wish_state(data: dict[str, Any], dut: DutIR) -> WishDesignState:
    raw_state = data.get("state")
    if isinstance(raw_state, dict) and raw_state:
        return WishDesignState.model_validate(raw_state)
    return create_initial_state(
        style_id=str(data.get("style_id") or "").strip(),
        dut_ir=dut,
        prompt=str(data.get("prompt") or ""),
    )


def _handle_wish_post(handler: Any, data: dict[str, Any], dut: DutIR, board: dict[str, Any]) -> bool:
    if handler.path == "/api/wish/gallery":
        handler._send_json(
            200,
            {
                "ok": True,
                "board": board,
                "gallery": list_style_gallery(dut),
                "quick_capsules": QUICK_CAPSULES,
            },
        )
        return True
    if handler.path == "/api/wish/grill":
        try:
            state = _parse_wish_state(data, dut)
        except Exception as exc:
            handler._send_json(400, {"ok": False, "error": f"invalid wish state: {exc}"})
            return True
        deep_mode = bool(data.get("deep_mode", False))
        questions, detected = build_grill_questions(dut, state, deep_mode=deep_mode)
        handler._send_json(
            200,
            {
                "ok": True,
                "board": board,
                "state": state.model_dump(),
                "questions": questions,
                "detected_components": detected,
                "quick_capsules": QUICK_CAPSULES,
                "print_guide": build_print_guide(state),
            },
        )
        return True
    if handler.path == "/api/wish/patch":
        try:
            state = _parse_wish_state(data, dut)
            next_state, changes = apply_wish_patch(
                state,
                patch=data.get("patch") if isinstance(data.get("patch"), dict) else None,
                prompt=str(data.get("prompt") or ""),
                capsule_id=str(data.get("capsule_id") or ""),
                question_id=str(data.get("question_id") or ""),
                option_id=str(data.get("option_id") or ""),
                component_action=data.get("component_action")
                if isinstance(data.get("component_action"), dict)
                else None,
            )
        except Exception as exc:
            handler._send_json(400, {"ok": False, "error": f"invalid wish patch: {exc}"})
            return True
        deep_mode = bool(data.get("deep_mode", False))
        questions, detected = build_grill_questions(dut, next_state, deep_mode=deep_mode)
        handler._send_json(
            200,
            {
                "ok": True,
                "board": board,
                "state": next_state.model_dump(),
                "changes": changes,
                "questions": questions,
                "detected_components": detected,
                "quick_capsules": QUICK_CAPSULES,
                "print_guide": build_print_guide(next_state),
            },
        )
        return True
    if handler.path == "/api/wish/generate":
        try:
            state = _parse_wish_state(data, dut)
            changes: list[str] = []
            if any(
                data.get(k)
                for k in ("patch", "prompt", "capsule_id", "component_action")
            ):
                state, changes = apply_wish_patch(
                    state,
                    patch=data.get("patch") if isinstance(data.get("patch"), dict) else None,
                    prompt=str(data.get("prompt") or ""),
                    capsule_id=str(data.get("capsule_id") or ""),
                    question_id=str(data.get("question_id") or ""),
                    option_id=str(data.get("option_id") or ""),
                    component_action=data.get("component_action")
                    if isinstance(data.get("component_action"), dict)
                    else None,
                )
            params, patched_dut, print_guide = compile_wish_to_form_params(state, dut)
        except Exception as exc:
            handler._send_json(400, {"ok": False, "error": f"invalid wish generate payload: {exc}"})
            return True

        stem = _safe_stem(dut.project_name)
        out_dir = handler._base_out_root() / stem / "wish_studio"
        gen_data: dict[str, Any] = {
            "snapshot": data.get("snapshot"),
            "style": params.style,
            "custom_recipe": params.custom_recipe.model_dump() if params.custom_recipe else None,
            "wall_thickness_mm": params.wall_thickness_mm,
            "clearance_mm": params.clearance_mm,
            "led_windows": params.led_windows,
            "led_light_tubes": params.led_light_tubes,
            "vent_grille": False,
            "vent_grille_pro": params.vent_grille_pro,
            "vent_pattern": params.vent_pattern,
            "fastener_type": params.fastener_type,
            "print_profile": params.print_profile,
            "header_top_cutouts": params.header_top_cutouts,
            "acrylic_faceplate": params.acrylic_faceplate,
            "cable_tie_anchors": params.cable_tie_anchors,
            "draft_analysis": False,
            "render_preview_png": False,
            "render_exploded_png": False,
            "optimize_print_orientation": False,
        }
        try:
            gen_res = _exec_gen_form(patched_dut, board, gen_data, out_dir)
        except _HttpError as exc:
            handler._send_json(exc.status, {"ok": False, "error": exc.message})
            return True
        except Exception as exc:
            handler._send_json(500, {"ok": False, "error": f"wish generate failed: {exc}"})
            return True

        deep_mode = bool(data.get("deep_mode", False))
        questions, detected = build_grill_questions(dut, state, deep_mode=deep_mode)
        gen_res.update(
            {
                "kind": "wish_generate",
                "state": state.model_dump(),
                "changes": changes,
                "questions": questions,
                "detected_components": detected,
                "quick_capsules": QUICK_CAPSULES,
                "print_guide": print_guide,
            }
        )
        handler._send_json(200, gen_res)
        return True
    return False


def handle_post(handler: Any, data: dict[str, Any]) -> None:
    if _handle_jobs_and_utils_post(handler, data):
        return
    if _handle_audit_no_snapshot_post(handler, data):
        return
    if _handle_multiboard_post(handler, data):
        return
    if _handle_no_snapshot_misc_post(handler, data):
        return

    snapshot = data.get("snapshot") if isinstance(data, dict) and "snapshot" in data else data
    if not isinstance(snapshot, dict) or not snapshot:
        handler._send_json(400, {"ok": False, "error": "missing snapshot payload"})
        return
    try:
        dut = _snapshot_to_dut(snapshot)
    except Exception as exc:
        handler._send_json(400, {"ok": False, "error": f"invalid snapshot: {exc}"})
        return
    if data.get("apply_height_catalog", True):
        apply_height_catalog(dut)
    overrides = handler._load_overrides(dut.project_uuid or dut.project_name)
    inline_overrides = data.get("component_overrides")
    if isinstance(inline_overrides, list) and inline_overrides:
        overrides = overrides + inline_overrides
    if overrides:
        apply_component_overrides(dut, overrides)
    board = _dut_telemetry(dut)

    if _handle_wish_post(handler, data, dut, board):
        return
    if _handle_audit_post(handler, data, dut, board):
        return
    if _handle_enclosure_post(handler, data, dut, board):
        return
    if _handle_tools_post(handler, data, dut, board):
        return
    handler._send_json(404, {"ok": False, "error": f"unknown endpoint: {handler.path}"})
