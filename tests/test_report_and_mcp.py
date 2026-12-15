"""G5/G6 验收测试：HTML 报告、pinout.json、产线 test_runner.py --dry-run、TC-02 与 MCP Server。"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from jigcraft import mcp_server
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_OUT = ROOT / "examples" / "tc02_esp32_sensor_node" / "out"


def test_report_pinout_and_dry_run_runner(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))

    pinout = export_pinout_json(plan, tmp_path / "pinout.json")
    assert pinout["probe_count"] == 4
    assert len(pinout["pins"]) == 4

    runner = generate_test_script(dut, plan, tmp_path / "test_runner.py")
    log_json = tmp_path / "dry_run.json"
    proc = subprocess.run(
        [sys.executable, str(runner), "--dry-run", "--report", str(log_json)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(log_json.read_text(encoding="utf-8"))
    assert summary["overall_passed"] is True
    assert summary["passed_checks"] == summary["total_checks"] == 4

    html_path = generate_html_report(
        dut,
        plan,
        tmp_path / "report.html",
        overlay_svg_path=TC01_DIR / "overlay.svg",
        preview_png_path=TC01_DIR / "cad_out" / "preview_views.png",
        pinout_data=pinout,
    )
    html_text = html_path.read_text(encoding="utf-8")
    assert "<svg" in html_text
    assert "data:image/png;base64," in html_text
    assert "J_PROBE.1" in html_text
    # 严禁系统彩色 Emoji
    for ch in ("✅", "❌", "⚠️", "🚀", "🔧"):
        assert ch not in html_text


def test_tc02_mounting_holes_and_zero_interference() -> None:
    plan = ProbePlan.model_validate_json((TC02_OUT / "probe_plan.json").read_text(encoding="utf-8"))
    assert plan.alignment_strategy == "mounting_holes"
    assert plan.coverage_ratio == 1.0
    assert len(plan.probes) == 10
    assert plan.ok is True

    intf = json.loads((TC02_OUT / "cad_out" / "interference_report.json").read_text(encoding="utf-8"))
    assert intf["ok"] is True
    assert intf["total_interference_volume_mm3"] == 0.0
    assert all(p["is_watertight"] for p in intf["parts"])


def test_mcp_server_tools_registered_and_callable(tmp_path: Path) -> None:
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    expected = {
        "extract_dut",
        "plan_probes_tool",
        "generate_carrier_pcb_tool",
        "generate_3d_jig_tool",
        "sync_dxf_tool",
        "build_report_tool",
    }
    assert expected.issubset(names)

    plan_res = mcp_server.plan_probes_tool(
        dut_ir_path=str(TC01_DIR / "dut_ir.json"),
        output_path=str(tmp_path / "probe_plan.json"),
        svg_path=str(tmp_path / "overlay.svg"),
    )
    assert plan_res["ok"] is True
    assert plan_res["probe_count"] == 4

    rep_res = mcp_server.build_report_tool(
        dut_ir_path=str(TC01_DIR / "dut_ir.json"),
        probe_plan_path=str(tmp_path / "probe_plan.json"),
        output_dir=str(tmp_path / "rep"),
        overlay_svg_path=str(tmp_path / "overlay.svg"),
    )
    assert Path(rep_res["report_html"]).exists()
    assert Path(rep_res["pinout_json"]).exists()
    assert Path(rep_res["test_runner_py"]).exists()
