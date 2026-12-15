"""5-Layer Real Open-Source Hardware (OSHW) Benchmark & Invariant Harness.

Runs full extraction -> DFT probe planning -> 2D SVG -> 3D CAD + manifold3d boolean interference ->
SolidWorks bundle -> DXF identity & shrink roundtrip -> HTML report & dry-run test script
across real .epro/.epro2 projects downloaded from GitHub.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import ezdxf

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.dxf_sync import apply_dxf_to_ir
from jigcraft.eda.extractor import extract_from_eprj3
from jigcraft.ir.models import PROBE_SPECS
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg

CORPUS_DIR = Path("benchmarks/oshw_corpus")
OUT_ROOT = Path("benchmarks/out")


def _check_invariants(
    dut: Any,
    plan: Any,
    intf: Any,
    dxf_path: Path,
    tmp_dir: Path,
) -> dict[str, Any]:
    inv: dict[str, Any] = {}

    # 1. Mirror symmetry invariant
    if plan.probes:
        max_x_err = max(abs((pr.dut_x_mm + pr.carrier_x_mm) * 0.5 - plan.mirror_axis_x_mm) for pr in plan.probes)
        max_y_err = max(abs(pr.dut_y_mm - pr.carrier_y_mm) for pr in plan.probes)
        inv["mirror_invariant"] = (max_x_err < 1e-3 and max_y_err < 1e-3)
        inv["max_mirror_err_mm"] = round(max(max_x_err, max_y_err), 6)
    else:
        inv["mirror_invariant"] = True
        inv["max_mirror_err_mm"] = 0.0

    # 2. Pitch invariant
    if len(plan.probes) >= 2 and plan.min_inter_probe_distance_mm is not None:
        min_req = min(PROBE_SPECS[pr.probe_type].min_pitch_mm for pr in plan.probes)
        inv["pitch_invariant"] = plan.min_inter_probe_distance_mm >= (min_req - 0.01)
    else:
        inv["pitch_invariant"] = True

    # 3. 3D CAD watertight & zero interference invariant
    all_wt = all(p.is_watertight for p in intf.parts)
    inv["cad_invariant"] = all_wt and (intf.total_interference_volume_mm3 == 0.0)

    # 4. DXF identity roundtrip invariant
    _, id_diff = apply_dxf_to_ir(dut, dxf_path)
    inv["dxf_identity_invariant"] = (not id_diff.outline_changed) and (len(id_diff.hole_changes) == 0)
    inv["dxf_identity_detail"] = {
        "outline_changed": id_diff.outline_changed,
        "delta_w": id_diff.delta_width_mm,
        "delta_h": id_diff.delta_height_mm,
        "hole_changes": len(id_diff.hole_changes),
    }

    # 5. DXF shrink 3.0mm invariant
    mod_dxf = tmp_dir / "shrink_3mm.dxf"
    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()
    for ent in msp:
        if ent.dxftype() == "LWPOLYLINE" and str(ent.dxf.layer).upper() == "BOARD_OUTLINE":
            pts = list(ent.get_points("xy"))
            max_x = max(x for x, _ in pts)
            cut_x = round(max_x - 3.0, 4)
            ent.set_points([(min(x, cut_x), y) for x, y in pts], format="xy")
    doc.saveas(str(mod_dxf))
    _, sh_diff = apply_dxf_to_ir(dut, mod_dxf)
    inv["dxf_shrink_invariant"] = sh_diff.outline_changed and abs(sh_diff.delta_width_mm + 3.0) < 0.15
    inv["dxf_shrink_delta_w"] = sh_diff.delta_width_mm

    return inv


def run_one(board_path: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    name = board_path.stem
    out_dir = OUT_ROOT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {"board": board_path.name, "status": "PASS", "errors": []}

    try:
        dut = extract_from_eprj3(board_path)
        (out_dir / "dut_ir.json").write_text(dut.model_dump_json(indent=2), encoding="utf-8")
        record.update(
            {
                "project_name": dut.project_name,
                "size_mm": f"{dut.outline.width_mm:.2f}x{dut.outline.height_mm:.2f}",
                "outline_pts": len(dut.outline.points_mm),
                "pads": len(dut.pads),
                "vias": len(dut.vias),
                "nets": len(dut.nets),
                "mounting_holes": len(dut.mounting_holes),
                "components": len(dut.components),
            }
        )

        # Pick up to 16 exposed bottom nets for clean bench verification (or all if <=16)
        plan = plan_probes(dut, probe_type="P75", allow_downgrade=True, allow_vias=False)
        if len(plan.probes) == 0:
            # Single-sided top-only board: retry with allow_vias=True for diagnostics
            plan_via = plan_probes(dut, probe_type="P75", allow_downgrade=True, allow_vias=True)
            if len(plan_via.probes) > 0:
                plan = plan_via
                record["used_via_fallback"] = True

        (out_dir / "probe_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        svg_path = out_dir / "overlay.svg"
        render_overlay_svg(dut, plan, svg_path)
        record.update(
            {
                "probes_hit": f"{len(plan.probes)}/{len(plan.target_nets)}",
                "coverage": round(plan.coverage_ratio, 3),
                "alignment": plan.alignment_strategy,
                "min_pitch_mm": plan.min_inter_probe_distance_mm,
            }
        )

        cad_dir = out_dir / "cad_out"
        params = JigParams(enclosure_mode=True)
        cad_res = export_cad_outputs(dut, plan, cad_dir, params)
        intf = check_interference(dut, plan, cad_res, params=params, render_png_path=cad_dir / "preview_views.png")
        sw = export_solidworks_bundle(dut, plan, cad_res, cad_dir, params)
        (cad_dir / "cad_build.json").write_text(cad_res.model_dump_json(indent=2), encoding="utf-8")
        (cad_dir / "interference_report.json").write_text(intf.model_dump_json(indent=2), encoding="utf-8")

        record.update(
            {
                "watertight": all(p.is_watertight for p in intf.parts),
                "interference_mm3": intf.total_interference_volume_mm3,
                "clashes": len(intf.clashes),
            }
        )

        rep_dir = out_dir / "report_out"
        rep_dir.mkdir(parents=True, exist_ok=True)
        pinout = export_pinout_json(plan, rep_dir / "pinout.json")
        runner = generate_test_script(dut, plan, rep_dir / "test_runner.py")
        generate_html_report(
            dut,
            plan,
            rep_dir / "report.html",
            cad_result=cad_res,
            interference_report=intf,
            overlay_svg_path=svg_path,
            preview_png_path=cad_dir / "preview_views.png",
            pinout_data=pinout,
        )
        proc = subprocess.run(
            [sys.executable, str(runner), "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        record["dry_run_ok"] = proc.returncode == 0

        inv = _check_invariants(dut, plan, intf, Path(sw["dxf"]), out_dir)
        record["invariants"] = inv
        all_inv_ok = (
            inv["mirror_invariant"]
            and inv["pitch_invariant"]
            and inv["cad_invariant"]
            and inv["dxf_identity_invariant"]
            and inv["dxf_shrink_invariant"]
            and record["dry_run_ok"]
        )
        if not all_inv_ok:
            record["status"] = "FAIL_INVARIANT"

    except Exception as exc:
        record["status"] = "FAIL_EXCEPTION"
        record["errors"].append(f"{type(exc).__name__}: {exc}")

    record["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return record


def main() -> int:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    boards = sorted(list(CORPUS_DIR.glob("*.epro")) + list(CORPUS_DIR.glob("*.epro2")))
    results: list[dict[str, Any]] = []
    for b in boards:
        print(f"=== Benchmarking {b.name} ===")
        res = run_one(b)
        results.append(res)
        print(json.dumps(res, ensure_ascii=False, indent=2))

    summary_path = OUT_ROOT / "benchmark_summary.json"
    summary_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    passed = sum(1 for r in results if r["status"] == "PASS")
    print(f"\nSUMMARY: {passed}/{len(results)} boards passed all 5 layers -> {summary_path}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
