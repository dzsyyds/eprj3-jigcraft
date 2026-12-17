"""嘉立创EDA原生 .epcb2 3D 外壳 (SHELL / CREASE / SHELL_ENTITY) 生成、format validate 与 get3DShellFile 测试。"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from jigcraft import cli, mcp_server
from jigcraft.eda.lceda_client import LcedaCliError, detect_eda_cli
from jigcraft.eda.native_shell import (
    build_native_shell_epcb2_lines,
    export_native_shell_3d_via_cli,
    export_native_shell_epcb2,
)
from jigcraft.ir.models import DutIR, ProbePlan

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_OUT = ROOT / "examples" / "tc02_esp32_sensor_node" / "out"


def _has_lceda_cli() -> bool:
    try:
        detect_eda_cli()
        return True
    except LcedaCliError:
        return False


def _parse_epcb2_records(epcb2_path: Path) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    records: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for line in epcb2_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        assert raw.endswith("|")
        hdr_s, body_s = raw[:-1].split("||", 1)
        records.append((json.loads(hdr_s), json.loads(body_s)))
    return records


def test_native_shell_epcb2_structure_and_format_validate_tc01_and_tc02(tmp_path: Path) -> None:
    has_cli = _has_lceda_cli()
    for case_name, dut_path, plan_path, shell_type in (
        ("tc01_tb", TC01_DIR / "dut_ir.json", TC01_DIR / "probe_plan.json", "T&B"),
        ("tc02_drawer", TC02_OUT / "dut_ir.json", TC02_OUT / "probe_plan.json", "DRAWER"),
    ):
        dut = DutIR.model_validate_json(dut_path.read_text(encoding="utf-8"))
        plan = ProbePlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
        out_file = tmp_path / f"{case_name}.epcb2"

        res = export_native_shell_epcb2(
            dut,
            out_file,
            probe_plan=plan,
            shell_type=shell_type,  # type: ignore[arg-type]
            validate=has_cli,
        )
        assert out_file.is_file()
        assert res.shell_type == shell_type
        assert res.crease_count >= 1
        assert res.slot_count >= len(plan.probes)

        records = _parse_epcb2_records(out_file)
        types = [h["type"] for h, _ in records]
        assert types[0] == "DOCHEAD"
        assert "CANVAS" in types and "META" in types and "BOARD" in types
        assert "SHELL" in types and "CREASE" in types and "SHELL_ENTITY" in types
        assert "SHELLCUT" not in types  # 严禁使用已废弃 SHELLCUT

        shell_bodies = [b for h, b in records if h["type"] == "SHELL"]
        assert len(shell_bodies) == 1
        assert "layerId" not in shell_bodies[0]
        assert shell_bodies[0]["groupId"] == 0

        crease_ids = {h["id"] for h, _ in records if h["type"] == "CREASE"}
        for h, b in records:
            if h["type"] == "SHELL_ENTITY" and "refs" in b:
                assert all(r in crease_ids for r in b["refs"])

        if has_cli:
            assert res.validated is True
            assert res.validation_ok is True
            assert res.validation_summary.get("error", 0) == 0


def test_cli_gen_shell_and_mcp_tool(tmp_path: Path) -> None:
    has_cli = _has_lceda_cli()
    cli_out = tmp_path / "cli_shell.epcb2"
    args = [
        "gen-shell",
        str(TC01_DIR / "dut_ir.json"),
        "--probe-plan",
        str(TC01_DIR / "probe_plan.json"),
        "-o",
        str(cli_out),
        "--shell-type",
        "T&B",
        "--validate" if has_cli else "--no-validate",
    ]
    runner = CliRunner()
    res_cli = runner.invoke(cli.main, args)
    assert res_cli.exit_code == 0, res_cli.output
    assert cli_out.is_file()

    mcp_out = tmp_path / "mcp_shell.epcb2"
    res_mcp = mcp_server.generate_native_shell_tool(
        dut_ir_path=str(TC01_DIR / "dut_ir.json"),
        output_path=str(mcp_out),
        probe_plan_path=str(TC01_DIR / "probe_plan.json"),
        shell_type="DRAWER",
        validate=has_cli,
    )
    assert Path(res_mcp["epcb2_path"]).is_file()
    assert res_mcp["shell_type"] == "DRAWER"
    if has_cli:
        assert res_mcp["validation_ok"] is True


def test_export_native_shell_3d_via_cli_mock(tmp_path: Path) -> None:
    sample_step = b"ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;\n"

    class _FakeShellClient:
        def invoke(self, session_id: str, js_code: str, args: dict[str, Any] | None = None, timeout_ms: int = 120000) -> Any:
            del session_id, js_code, timeout_ms
            assert (args or {}).get("fileType") == "step"
            return {
                "fileName": "JigCraft_Shell.step",
                "sizeBytes": len(sample_step),
                "base64": base64.b64encode(sample_step).decode("ascii"),
            }

    out_step = tmp_path / "shell.step"
    meta = export_native_shell_3d_via_cli(_FakeShellClient(), "sess-1", out_step, file_type="step")  # type: ignore[arg-type]
    assert out_step.read_bytes() == sample_step
    assert meta["size_bytes"] == len(sample_step)


def test_build_native_shell_epcb2_lines_without_probe_plan() -> None:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    lines, meta = build_native_shell_epcb2_lines(dut, probe_plan=None)
    assert len(lines) >= 10
    assert meta["crease_count"] >= 1
