"""CLI 端到端子进程测试与真实 stdio JSON-RPC MCP Server 协议闭环测试。"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_DIR = ROOT / "examples" / "tc02_esp32_sensor_node"
TC03_DIR = ROOT / "examples" / "tc03_ecad_mcad_roundtrip"
TC04_DIR = ROOT / "examples" / "tc04_dense_conflict"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "jigcraft.cli", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_run_all_e2e_on_tc02(tmp_path: Path) -> None:
    out_dir = tmp_path / "tc02_e2e"
    proc = _run_cli(
        "run-all",
        str(TC02_DIR / "dut_ir.json"),
        "-o",
        str(out_dir),
        "--enclosure-mode",
    )
    assert proc.returncode == 0, proc.stderr
    plan_data = json.loads((out_dir / "probe_plan.json").read_text(encoding="utf-8"))
    intf_data = json.loads((out_dir / "cad_out" / "interference_report.json").read_text(encoding="utf-8"))
    assert plan_data["ok"] is True
    assert intf_data["ok"] is True
    assert intf_data["total_interference_volume_mm3"] == 0.0
    assert (out_dir / "report_out" / "report.html").is_file()
    assert (out_dir / "report_out" / "test_runner.py").is_file()


def test_cli_plan_tc04_strict_fail_and_downgrade_pass(tmp_path: Path) -> None:
    strict_json = tmp_path / "strict.json"
    strict_proc = _run_cli(
        "plan",
        str(TC04_DIR / "dut_ir.json"),
        "-o",
        str(strict_json),
        "--svg",
        str(tmp_path / "strict.svg"),
        "--probe-type",
        "P75",
        "--nets",
        "VCC_3V3,GND,SIG_C,SIG_D",
    )
    assert strict_proc.returncode == 2
    strict_res = json.loads(strict_json.read_text(encoding="utf-8"))
    assert strict_res["ok"] is False

    down_json = tmp_path / "down.json"
    down_proc = _run_cli(
        "plan",
        str(TC04_DIR / "dut_ir.json"),
        "-o",
        str(down_json),
        "--svg",
        str(tmp_path / "down.svg"),
        "--probe-type",
        "P75",
        "--allow-downgrade",
        "--nets",
        "VCC_3V3,GND,SIG_C,SIG_D",
    )
    assert down_proc.returncode == 0, down_proc.stderr
    down_res = json.loads(down_json.read_text(encoding="utf-8"))
    assert down_res["ok"] is True
    assert down_res["coverage_ratio"] == 1.0


def test_cli_sync_dxf_e2e_on_tc03(tmp_path: Path) -> None:
    sync_dir = tmp_path / "sync"
    proc = _run_cli(
        "sync-dxf",
        str(TC02_DIR / "dut_ir.json"),
        str(TC03_DIR / "modified_layout.dxf"),
        "-o",
        str(sync_dir),
    )
    assert proc.returncode == 0, proc.stderr
    res = json.loads((sync_dir / "dxf_sync_result.json").read_text(encoding="utf-8"))
    assert res["diff"]["outline_changed"] is True
    assert res["diff"]["delta_width_mm"] < -3.5
    assert len(res["diff"]["clearance_violations"]) >= 1
    intf = json.loads((sync_dir / "cad_updated" / "interference_report.json").read_text(encoding="utf-8"))
    assert intf["total_interference_volume_mm3"] == 0.0


def test_mcp_server_real_stdio_jsonrpc_handshake_and_tools(tmp_path: Path) -> None:
    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "jigcraft.mcp_server"],
            cwd=str(ROOT),
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools_res = await session.list_tools()
                tool_names = {t.name for t in tools_res.tools}
                assert {
                    "extract_dut",
                    "plan_probes_tool",
                    "generate_carrier_pcb_tool",
                    "generate_3d_jig_tool",
                    "sync_dxf_tool",
                    "build_report_tool",
                }.issubset(tool_names)

                plan_res = await session.call_tool(
                    "plan_probes_tool",
                    {
                        "dut_ir_path": str(TC01_DIR / "dut_ir.json"),
                        "output_path": str(tmp_path / "mcp_plan.json"),
                        "svg_path": str(tmp_path / "mcp_overlay.svg"),
                        "probe_type": "P75",
                    },
                )
                plan_payload = json.loads(plan_res.content[0].text)
                assert plan_payload["ok"] is True
                assert plan_payload["probe_count"] == 4

                cad_res = await session.call_tool(
                    "generate_3d_jig_tool",
                    {
                        "dut_ir_path": str(TC01_DIR / "dut_ir.json"),
                        "probe_plan_path": str(tmp_path / "mcp_plan.json"),
                        "output_dir": str(tmp_path / "mcp_cad"),
                        "enclosure_mode": False,
                    },
                )
                cad_payload = json.loads(cad_res.content[0].text)
                assert cad_payload["ok"] is True
                assert cad_payload["total_interference_volume_mm3"] == 0.0

    asyncio.run(_run())
