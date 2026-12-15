"""TC-01 (555-breathing-led) 真实工程抽取与 DFT 探针规划回归测试。"""

import math
from pathlib import Path
from shapely.geometry import Point, Polygon

from jigcraft.ir.models import DutIR
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg

TC01_IR_PATH = Path(__file__).resolve().parent.parent / "examples" / "tc01_555_breathing_led" / "dut_ir.json"


def test_tc01_extracted_ground_truth():
    dut = DutIR.model_validate_json(TC01_IR_PATH.read_text(encoding="utf-8"))
    assert dut.project_name == "555-breathing-led"
    assert dut.source_mode == "lceda_cli"
    assert abs(dut.outline.width_mm - 45.7708) < 0.05
    assert abs(dut.outline.height_mm - 32.004) < 0.05
    assert len(dut.components) == 29
    assert len(dut.mounting_holes) == 0

    j2 = next(c for c in dut.components if c.designator == "J2")
    assert j2.height_mm == 6.0
    assert j2.height_source == "package_table"


def test_tc01_auto_plan_p75_passes():
    dut = DutIR.model_validate_json(TC01_IR_PATH.read_text(encoding="utf-8"))
    plan = plan_probes(dut, probe_type="P75")

    assert plan.ok is True
    assert plan.alignment_strategy == "corner_l_recess"
    assert plan.coverage_ratio == 1.0
    assert set(plan.target_nets) == {"GND", "VBUS", "VBAT", "BAT_N"}
    assert len(plan.probes) == 4
    assert plan.min_inter_probe_distance_mm is not None
    assert plan.min_inter_probe_distance_mm >= 1.90

    # 镜像误差 < 0.0001 mm
    for pr in plan.probes:
        reconstructed_x = 2.0 * plan.mirror_axis_x_mm - pr.carrier_x_mm
        err = math.hypot(reconstructed_x - pr.dut_x_mm, pr.carrier_y_mm - pr.dut_y_mm)
        assert err < 1e-4

    svg = render_overlay_svg(dut, plan)
    assert "<svg" in svg
    assert "0.000000 mm" in svg


def test_tc01_explicit_top_only_nets_report_suggested_testpoints():
    dut = DutIR.model_validate_json(TC01_IR_PATH.read_text(encoding="utf-8"))
    plan = plan_probes(dut, target_nets=["VBUS", "VBAT", "VCC_SW", "NE555_OUT"], probe_type="P75")

    assert plan.ok is False
    missing_nets = {i.net for i in plan.issues if i.code == "NO_EXPOSED_BOTTOM_PAD"}
    assert missing_nets == {"VCC_SW", "NE555_OUT"}

    poly = Polygon(dut.outline.points_mm)
    for iss in plan.issues:
        if iss.code == "NO_EXPOSED_BOTTOM_PAD":
            assert iss.suggested_testpoint_mm is not None
            assert poly.contains(Point(iss.suggested_testpoint_mm))
