"""SolidWorks AP214 STEP、1:1 DXF、VBA 宏、pinout.json 与产测脚本产物验收测试。"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import ezdxf

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_OUT = ROOT / "examples" / "tc02_esp32_sensor_node" / "out"


def test_step_files_have_valid_iso10303_brep_structure(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))
    params = JigParams(margin_mm=8.0, enclosure_mode=False)
    cad = export_cad_outputs(dut, plan, tmp_path, params)

    for step_key in (cad.tray_step, cad.lid_step, cad.assembly_step):
        text = Path(step_key).read_text(encoding="utf-8", errors="ignore")
        assert text.startswith("ISO-10303-21;")
        assert "END-ISO-10303-21;" in text
        assert "ADVANCED_FACE" in text


def test_solidworks_dxf_probe_coords_and_vba_macro_match_plan(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC02_OUT / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC02_OUT / "probe_plan.json").read_text(encoding="utf-8"))
    params = JigParams(margin_mm=8.0, enclosure_mode=True)
    cad = export_cad_outputs(dut, plan, tmp_path, params)
    sw = export_solidworks_bundle(dut, plan, cad, tmp_path, params)

    doc = ezdxf.readfile(sw["dxf"])
    msp = doc.modelspace()
    dxf_probes = [
        (float(e.dxf.center.x), float(e.dxf.center.y))
        for e in msp
        if e.dxftype() == "CIRCLE" and str(e.dxf.layer).upper() == "POGO_PROBES"
    ]
    assert len(dxf_probes) == len(plan.probes)
    for pr in plan.probes:
        min_d = min(math.hypot(pr.dut_x_mm - x, pr.dut_y_mm - y) for x, y in dxf_probes)
        assert min_d < 0.01

    vba_text = Path(sw["vba_macro"]).read_text(encoding="utf-8")
    assert "Sub main()" in vba_text
    assert "{" not in vba_text
    assert "}" not in vba_text
    assert "jig_assembly_ap214.step" in vba_text


def test_tc02_pinout_and_dry_run_test_runner(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC02_OUT / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC02_OUT / "probe_plan.json").read_text(encoding="utf-8"))

    pinout = export_pinout_json(plan, tmp_path / "pinout.json")
    assert pinout["probe_count"] == 10
    assert len(pinout["pins"]) == 10
    assert {p["net"] for p in pinout["pins"]} == {p.net for p in plan.probes}

    runner = generate_test_script(dut, plan, tmp_path / "test_runner.py")
    rep_path = tmp_path / "dry_run_report.json"
    proc = subprocess.run(
        [sys.executable, str(runner), "--dry-run", "--report", str(rep_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(rep_path.read_text(encoding="utf-8"))
    assert data["overall_passed"] is True
    assert data["passed_checks"] == data["total_checks"] >= 10
