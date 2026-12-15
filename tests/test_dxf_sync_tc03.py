"""TC-03: ECAD <-> MCAD DXF 反向同步、外围孔过滤、净距违规检测与 3D 重生成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import ezdxf

from jigcraft.eda.dxf_sync import apply_dxf_to_ir, parse_dxf_geometry, sync_dxf_to_lceda
from jigcraft.ir.models import DutIR

ROOT = Path(__file__).resolve().parent.parent
TC02_IR = ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"
TC02_DXF = ROOT / "examples" / "tc02_esp32_sensor_node" / "out" / "cad_out" / "solidworks" / "jig_layout_1to1.dxf"


def test_parse_dxf_filters_outer_carrier_holes() -> None:
    outline_pts, holes = parse_dxf_geometry(TC02_DXF)
    assert len(outline_pts) == 4
    # jig_layout_1to1.dxf 同时含 4 个板外治具 M3 孔与 4 个板内 DUT M2.2 孔，必须只保留板内 4 个
    assert len(holes) == 4
    for x, y, dia in holes:
        assert 0.0 < x < 50.0
        assert 0.0 < y < 40.0
        assert abs(dia - 2.2) < 0.05


def test_dxf_sync_detects_shrink_hole_move_and_clearance_violation(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    mod_dxf = tmp_path / "mod.dxf"
    doc = ezdxf.readfile(str(TC02_DXF))
    msp = doc.modelspace()
    for ent in msp:
        if ent.dxftype() == "LWPOLYLINE" and str(ent.dxf.layer).upper() == "BOARD_OUTLINE":
            pts = list(ent.get_points("xy"))
            ent.set_points([(46.0 if abs(x - 50.0) < 1e-4 else x, y) for x, y in pts], format="xy")
        if ent.dxftype() == "CIRCLE" and str(ent.dxf.layer).upper() == "MOUNTING_HOLES":
            cx, cy = float(ent.dxf.center.x), float(ent.dxf.center.y)
            if abs(cx - 3.5) < 1e-3 and abs(cy - 36.5) < 1e-3:
                ent.dxf.center = (5.0, 36.5, 0.0)
    doc.saveas(str(mod_dxf))

    updated_ir, diff = apply_dxf_to_ir(dut, mod_dxf)
    assert diff.outline_changed is True
    assert diff.delta_width_mm == -4.0
    assert diff.delta_height_mm == 0.0
    assert updated_ir.outline.width_mm == 46.0
    assert any(hc.kind == "moved" and hc.hole_id == "MH4" for hc in diff.hole_changes)
    assert any(cv.kind == "pad_edge_clearance" and cv.net == "SCL" for cv in diff.clearance_violations)

    res = sync_dxf_to_lceda(None, None, dut, mod_dxf, tmp_path / "sync_out", regenerate_3d=True)
    assert res.ok is False
    assert res.regenerated_cad_dir is not None
    intf = json.loads((Path(res.regenerated_cad_dir) / "interference_report.json").read_text(encoding="utf-8"))
    assert intf["total_interference_volume_mm3"] == 0.0
    assert (Path(res.regenerated_cad_dir) / "preview_views.png").exists()
