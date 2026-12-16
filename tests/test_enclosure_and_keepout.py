"""3D 外壳/压板参数化、高度干涉自动修复闭环与多种探针规格回归测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.interference import check_interference
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.solver.dft_planner import plan_probes

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_DIR = ROOT / "examples" / "tc02_esp32_sensor_node"


def test_enclosure_mode_vs_jig_press_lid_on_tc02(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC02_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC02_DIR / "out" / "probe_plan.json").read_text(encoding="utf-8"))

    jig_dir = tmp_path / "jig"
    enc_dir = tmp_path / "enc"

    jig_params = JigParams(margin_mm=8.0, enclosure_mode=True, enclosure_inner_height_mm=10.0)
    enc_params = JigParams(margin_mm=8.0, enclosure_mode=True, enclosure_inner_height_mm=14.0)

    cad_jig = export_cad_outputs(dut, plan, jig_dir, jig_params)
    cad_enc = export_cad_outputs(dut, plan, enc_dir, enc_params)

    rep_jig = check_interference(dut, plan, cad_jig, params=jig_params)
    rep_enc = check_interference(dut, plan, cad_enc, params=enc_params)

    assert rep_jig.ok is True and rep_jig.total_interference_volume_mm3 == 0.0
    assert rep_enc.ok is True and rep_enc.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in rep_jig.parts)
    assert all(p.is_watertight for p in rep_enc.parts)

    lid_jig_vol = next(p.volume_mm3 for p in rep_jig.parts if p.name == "lid")
    lid_enc_vol = next(p.volume_mm3 for p in rep_enc.parts if p.name == "lid")
    assert lid_enc_vol > lid_jig_vol


def test_tc05_height_clash_auto_recovery_closed_loop(tmp_path: Path) -> None:
    raw = json.loads((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    for comp in raw["components"]:
        if comp["designator"] == "U1":
            comp["has_3d_model"] = False
            comp["height_source"] = "default_fallback"
            comp["height_mm"] = 2.0
    dut = DutIR.model_validate(raw)
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))

    low_params = JigParams(margin_mm=8.0, enclosure_mode=True, enclosure_inner_height_mm=3.0)
    cad_low = export_cad_outputs(dut, plan, tmp_path / "low", low_params)
    rep_low = check_interference(dut, plan, cad_low, params=low_params)

    assert rep_low.ok is False
    assert rep_low.total_interference_volume_mm3 > 10.0
    clashed_refs = {c.target_designator for c in rep_low.clashes}
    assert {"J1", "J2"}.issubset(clashed_refs)

    needed_raise = max(c.min_raise_mm for c in rep_low.clashes)
    fixed_params = JigParams(
        margin_mm=8.0,
        enclosure_mode=True,
        enclosure_inner_height_mm=low_params.enclosure_inner_height_mm + needed_raise,
    )
    cad_fixed = export_cad_outputs(dut, plan, tmp_path / "fixed", fixed_params)
    rep_fixed = check_interference(dut, plan, cad_fixed, params=fixed_params)

    assert rep_fixed.ok is True
    assert rep_fixed.total_interference_volume_mm3 == 0.0
    assert len(rep_fixed.clashes) == 0


@pytest.mark.parametrize("probe_type", ["P100", "P75", "P50"])
def test_probe_types_build_watertight_zero_interference(tmp_path: Path, probe_type: str) -> None:
    dut = DutIR.model_validate_json((TC02_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = plan_probes(dut, target_nets=["3V3", "GND", "TXD", "RXD"], probe_type=probe_type, allow_downgrade=True)
    assert plan.ok is True
    assert len(plan.probes) == 4

    params = JigParams(margin_mm=8.0, enclosure_mode=False)
    out = tmp_path / probe_type
    cad = export_cad_outputs(dut, plan, out, params)
    rep = check_interference(dut, plan, cad, params=params)
    assert rep.ok is True
    assert rep.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in rep.parts)
