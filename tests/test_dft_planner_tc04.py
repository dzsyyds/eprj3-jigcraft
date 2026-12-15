"""TC-04 (dense-conflict-board) 异常诊断与降级回归测试。"""

from pathlib import Path
from shapely.geometry import Point, Polygon

from jigcraft.ir.models import DutIR
from jigcraft.solver.dft_planner import plan_probes

FIXTURE_PATH = Path(__file__).resolve().parent.parent / "examples" / "tc04_dense_conflict" / "dut_ir.json"


def test_tc04_rejects_conflicts_and_no_exposed_pad():
    dut = DutIR.model_validate_json(FIXTURE_PATH.read_text(encoding="utf-8"))
    plan = plan_probes(
        dut,
        target_nets=["GND", "VCC_3V3", "SIG_A", "SIG_B", "SIG_C", "SIG_D", "TOP_ONLY_NET"],
        probe_type="P75",
        allow_downgrade=False,
    )

    assert plan.ok is False
    assert plan.alignment_strategy == "mounting_holes"

    codes = {iss.code for iss in plan.issues}
    assert "NO_EXPOSED_BOTTOM_PAD" in codes
    assert "PITCH_CONFLICT" in codes

    # 验证无露铜网络给出板框内合法的建议测试点坐标
    top_issue = next(i for i in plan.issues if i.net == "TOP_ONLY_NET")
    assert top_issue.code == "NO_EXPOSED_BOTTOM_PAD"
    assert top_issue.suggested_testpoint_mm is not None
    poly = Polygon(dut.outline.points_mm)
    assert poly.contains(Point(top_issue.suggested_testpoint_mm))

    # 验证绝不静默输出间距冲突的探针
    for i in range(len(plan.probes)):
        for j in range(i + 1, len(plan.probes)):
            p1, p2 = plan.probes[i], plan.probes[j]
            d = ((p1.dut_x_mm - p2.dut_x_mm) ** 2 + (p1.dut_y_mm - p2.dut_y_mm) ** 2) ** 0.5
            assert d >= 1.90 - 1e-6


def test_tc04_downgrades_when_allowed():
    dut = DutIR.model_validate_json(FIXTURE_PATH.read_text(encoding="utf-8"))
    plan = plan_probes(
        dut,
        target_nets=["GND", "VCC_3V3", "SIG_C", "SIG_D"],
        probe_type="P75",
        allow_downgrade=True,
    )

    assert plan.ok is True
    assert len(plan.probes) == 4
    assert any(i.code == "DOWNGRADED_PROBE_TYPE" for i in plan.issues)
    assert any(p.probe_type == "P50" for p in plan.probes)
