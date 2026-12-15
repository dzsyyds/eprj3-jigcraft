"""IR 模型、单位换算与多边形解析单元测试。"""

from jigcraft.eda.extractor import _parse_polygon_to_points_mm, estimate_package_height_mm
from jigcraft.ir.models import PROBE_SPECS, DutIR


def test_rounded_rect_y_up_mil_to_mm():
    # 555-breathing-led 板框: ['R', -30, 1260, 1802, 1260, 0, 79]
    pts = _parse_polygon_to_points_mm(["R", -30, 1260, 1802, 1260, 0, 79])
    assert len(pts) >= 4
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    assert abs(width - 45.7708) < 0.05
    assert abs(height - 32.004) < 0.05
    assert abs(min(ys) - 0.0) < 0.01
    assert abs(max(ys) - 32.004) < 0.01


def test_package_height_table():
    h_typec, src_typec = estimate_package_height_mm("USB-TYPE-C-31-M-12")
    assert src_typec == "package_table"
    assert h_typec > 3.0

    h_unk, src_unk = estimate_package_height_mm("MYSTERY-COMP-XYZ")
    assert src_unk == "default_fallback"
    assert h_unk == 2.0


def test_probe_specs_monotonic():
    assert PROBE_SPECS["P100"].min_pitch_mm > PROBE_SPECS["P75"].min_pitch_mm > PROBE_SPECS["P50"].min_pitch_mm


def test_tc04_fixture_loads():
    from pathlib import Path

    p = Path(__file__).resolve().parent.parent / "examples" / "tc04_dense_conflict" / "dut_ir.json"
    dut = DutIR.model_validate_json(p.read_text(encoding="utf-8"))
    assert dut.project_name == "dense-conflict-board"
    assert len(dut.mounting_holes) == 4
