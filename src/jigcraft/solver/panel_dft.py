"""多联拼板（Panelized）DFT 针床治具展开、全局防碰撞规划与分槽产测脚本生成器。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from jigcraft.ir.models import (
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
    ViaRecord,
)
from jigcraft.report.test_script_gen import export_pinout_json
from jigcraft.solver.dft_planner import _select_target_nets, plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg


class PanelSlot(BaseModel):
    """拼板中单个子板的阵列槽位元数据。"""

    slot_index: int
    col: int
    row: int
    offset_x_mm: float
    offset_y_mm: float
    net_prefix: str


class PanelDftResult(BaseModel):
    """多联拼板 DFT 规划与产物汇总。"""

    ok: bool
    cols: int
    rows: int
    slot_count: int
    panel_width_mm: float
    panel_height_mm: float
    total_probes: int
    probes_per_slot: int
    panel_dut_ir_json: str
    panel_probe_plan_json: str
    panel_overlay_svg: str
    panel_pinout_json: str
    panel_test_runner_py: str
    panel_cad_dir: str | None = None
    slots: list[PanelSlot] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def expand_dut_to_panel(
    dut_ir: DutIR,
    cols: int = 2,
    rows: int = 2,
    *,
    gap_x_mm: float = 3.0,
    gap_y_mm: float = 3.0,
    rail_y_mm: float = 5.0,
) -> tuple[DutIR, list[PanelSlot]]:
    """将单板 DutIR 展开为带上下工艺边的 cols × rows 多联拼板 DutIR。"""
    if cols < 1 or rows < 1:
        raise ValueError("cols 与 rows 必须 >= 1")

    min_x, min_y, max_x, max_y = dut_ir.outline.bbox_mm
    w = max_x - min_x
    h = max_y - min_y
    pitch_x = w + gap_x_mm
    pitch_y = h + gap_y_mm

    panel_w = cols * w + max(0, cols - 1) * gap_x_mm
    panel_h = rows * h + max(0, rows - 1) * gap_y_mm + 2.0 * rail_y_mm

    panel_outline = BoardOutline(
        points_mm=[(0.0, 0.0), (round(panel_w, 4), 0.0), (round(panel_w, 4), round(panel_h, 4)), (0.0, round(panel_h, 4))],
        width_mm=round(panel_w, 4),
        height_mm=round(panel_h, 4),
        thickness_mm=dut_ir.outline.thickness_mm,
        bbox_mm=(0.0, 0.0, round(panel_w, 4), round(panel_h, 4)),
    )

    slots: list[PanelSlot] = []
    pads: list[PadRecord] = []
    vias: list[ViaRecord] = []
    comps: list[ComponentRecord] = []
    holes: list[MountingHole] = [
        MountingHole(id="MH_PANEL_BL", x_mm=round(5.0, 4), y_mm=round(rail_y_mm * 0.5, 4), diameter_mm=3.2, plated=False),
        MountingHole(id="MH_PANEL_BR", x_mm=round(panel_w - 5.0, 4), y_mm=round(rail_y_mm * 0.5, 4), diameter_mm=3.2, plated=False),
        MountingHole(id="MH_PANEL_TL", x_mm=round(5.0, 4), y_mm=round(panel_h - rail_y_mm * 0.5, 4), diameter_mm=3.2, plated=False),
        MountingHole(id="MH_PANEL_TR", x_mm=round(panel_w - 5.0, 4), y_mm=round(panel_h - rail_y_mm * 0.5, 4), diameter_mm=3.2, plated=False),
    ]
    nets: dict[str, list[str]] = {}

    slot_idx = 1
    for r in range(rows):
        for c in range(cols):
            ox = c * pitch_x - min_x
            oy = rail_y_mm + r * pitch_y - min_y
            net_prefix = f"S{slot_idx}__"
            id_prefix = f"S{slot_idx}_"
            slots.append(
                PanelSlot(
                    slot_index=slot_idx,
                    col=c,
                    row=r,
                    offset_x_mm=round(ox, 4),
                    offset_y_mm=round(oy, 4),
                    net_prefix=net_prefix,
                )
            )

            for p in dut_ir.pads:
                p_net = f"{net_prefix}{p.net}" if p.net else ""
                p_des = f"{id_prefix}{p.designator}" if p.designator else id_prefix
                pads.append(
                    p.model_copy(
                        update={
                            "primitive_id": f"{id_prefix}{p.primitive_id}",
                            "designator": p_des,
                            "net": p_net,
                            "x_mm": round(p.x_mm + ox, 4),
                            "y_mm": round(p.y_mm + oy, 4),
                        }
                    )
                )

            for v in dut_ir.vias:
                v_net = f"{net_prefix}{v.net}" if v.net else ""
                vias.append(
                    v.model_copy(
                        update={
                            "primitive_id": f"{id_prefix}{v.primitive_id}",
                            "net": v_net,
                            "x_mm": round(v.x_mm + ox, 4),
                            "y_mm": round(v.y_mm + oy, 4),
                        }
                    )
                )

            for comp in dut_ir.components:
                new_bbox = (
                    (
                        round(comp.bbox_mm[0] + ox, 4),
                        round(comp.bbox_mm[1] + oy, 4),
                        round(comp.bbox_mm[2] + ox, 4),
                        round(comp.bbox_mm[3] + oy, 4),
                    )
                    if comp.bbox_mm is not None
                    else None
                )
                comps.append(
                    comp.model_copy(
                        update={
                            "primitive_id": f"{id_prefix}{comp.primitive_id}",
                            "designator": f"{id_prefix}{comp.designator}" if comp.designator else "",
                            "x_mm": round(comp.x_mm + ox, 4),
                            "y_mm": round(comp.y_mm + oy, 4),
                            "bbox_mm": new_bbox,
                        }
                    )
                )

            for mh in dut_ir.mounting_holes:
                holes.append(
                    mh.model_copy(
                        update={
                            "id": f"{id_prefix}{mh.id}",
                            "x_mm": round(mh.x_mm + ox, 4),
                            "y_mm": round(mh.y_mm + oy, 4),
                        }
                    )
                )

            for net_name, members in dut_ir.nets.items():
                if not net_name or net_name.startswith("$"):
                    continue
                nets[f"{net_prefix}{net_name}"] = [f"{id_prefix}{m}" for m in members]

            slot_idx += 1

    panel_dut = DutIR(
        schema_version=dut_ir.schema_version,
        project_name=f"{dut_ir.project_name}_panel_{cols}x{rows}",
        source_mode=dut_ir.source_mode,
        lceda_version=dut_ir.lceda_version,
        outline=panel_outline,
        mounting_holes=holes,
        pads=pads,
        vias=vias,
        components=comps,
        nets=nets,
    )
    return panel_dut, slots


def _write_panel_test_runner(
    out_path: Path,
    project_name: str,
    slots: list[PanelSlot],
    pinout: dict,
) -> None:
    slot_specs = [
        {"slot_index": s.slot_index, "col": s.col, "row": s.row, "net_prefix": s.net_prefix}
        for s in slots
    ]
    import re as _re

    safe_doc_project = _re.sub(r"[\r\n\x00-\x1f]+", " ", str(project_name)).replace("\\", "\\\\").replace('"""', "'''")
    code = f'''#!/usr/bin/env python3
"""自动生成的多联拼板产线分槽测试模板 ({safe_doc_project})。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SLOTS = {json.dumps(slot_specs, ensure_ascii=False, indent=2)}
PINS = {json.dumps(pinout.get("pins", []), ensure_ascii=False, indent=2)}


def run_slot_tests(inject_fault_slot: int | None = None) -> dict:
    slot_results = []
    overall_passed = True
    for s in SLOTS:
        idx = int(s["slot_index"])
        prefix = str(s["net_prefix"])
        slot_pins = [p for p in PINS if str(p.get("net", "")).startswith(prefix)]
        fault = inject_fault_slot is not None and idx == inject_fault_slot
        passed = not fault
        if not passed:
            overall_passed = False
        slot_results.append(
            {{
                "slot_index": idx,
                "col": s["col"],
                "row": s["row"],
                "probe_count": len(slot_pins),
                "passed": passed,
                "status": "FAIL_INJECTED_FAULT" if fault else "PASS",
            }}
        )
    return {{
        "project": {project_name!r},
        "backend": "dry-run",
        "slot_count": len(SLOTS),
        "overall_passed": overall_passed,
        "slots": slot_results,
    }}


def main() -> None:
    parser = argparse.ArgumentParser(description="多联拼板分槽产线测试执行器")
    parser.add_argument("--backend", choices=["dry-run"], default="dry-run")
    parser.add_argument("--inject-fault-slot", type=int, default=None)
    parser.add_argument("--report", type=str, default=None)
    args = parser.parse_args()

    res = run_slot_tests(inject_fault_slot=args.inject_fault_slot)
    if args.report:
        Path(args.report).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res["overall_passed"] else 1)


if __name__ == "__main__":
    main()
'''
    out_path.write_text(code, encoding="utf-8")


def build_panel_dft_bundle(
    dut_ir: DutIR,
    output_dir: str | Path,
    *,
    cols: int = 2,
    rows: int = 2,
    gap_x_mm: float = 3.0,
    gap_y_mm: float = 3.0,
    rail_y_mm: float = 5.0,
    probe_type: Literal["P100", "P75", "P50"] = "P75",
    allow_downgrade: bool = True,
    generate_3d: bool = False,
) -> PanelDftResult:
    """生成多联拼板 DFT 针床规划、镜像 SVG、分槽引脚映射、产测脚本及可选一体式 3D 治具。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    panel_dut, slots = expand_dut_to_panel(
        dut_ir, cols=cols, rows=rows, gap_x_mm=gap_x_mm, gap_y_mm=gap_y_mm, rail_y_mm=rail_y_mm
    )
    base_nets = _select_target_nets(dut_ir, None, allow_vias=False)
    all_target_nets = [f"{s.net_prefix}{n}" for s in slots for n in base_nets]

    plan = plan_probes(
        panel_dut,
        probe_type=probe_type,
        allow_downgrade=allow_downgrade,
        target_nets=all_target_nets,
    )

    panel_ir_path = out_dir / "panel_dut_ir.json"
    panel_plan_path = out_dir / "panel_probe_plan.json"
    panel_svg_path = out_dir / "panel_overlay.svg"
    panel_pinout_path = out_dir / "panel_pinout.json"
    panel_runner_path = out_dir / "panel_test_runner.py"

    panel_ir_path.write_text(panel_dut.model_dump_json(indent=2), encoding="utf-8")
    panel_plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    render_overlay_svg(panel_dut, plan, panel_svg_path)
    pinout = export_pinout_json(plan, panel_pinout_path)
    _write_panel_test_runner(panel_runner_path, panel_dut.project_name, slots, pinout)

    panel_cad_dir: str | None = None
    warnings: list[str] = []
    if generate_3d:
        from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
        from jigcraft.cad.interference import check_interference

        cad_out = out_dir / "panel_cad"
        params = JigParams(margin_mm=8.0, enclosure_mode=False)
        cad_res = export_cad_outputs(panel_dut, plan, cad_out, params)
        intf = check_interference(panel_dut, plan, cad_res, params=params)
        (cad_out / "interference_report.json").write_text(
            intf.model_dump_json(indent=2), encoding="utf-8"
        )
        panel_cad_dir = str(cad_out)
        if not intf.ok:
            warnings.extend(intf.warnings)

    slot_count = len(slots)
    total_probes = len(plan.probes)
    probes_per_slot = total_probes // max(1, slot_count)

    return PanelDftResult(
        ok=bool(plan.ok and total_probes > 0),
        cols=cols,
        rows=rows,
        slot_count=slot_count,
        panel_width_mm=panel_dut.outline.width_mm,
        panel_height_mm=panel_dut.outline.height_mm,
        total_probes=total_probes,
        probes_per_slot=probes_per_slot,
        panel_dut_ir_json=str(panel_ir_path),
        panel_probe_plan_json=str(panel_plan_path),
        panel_overlay_svg=str(panel_svg_path),
        panel_pinout_json=str(panel_pinout_path),
        panel_test_runner_py=str(panel_runner_path),
        panel_cad_dir=panel_cad_dir,
        slots=slots,
        warnings=warnings,
    )
