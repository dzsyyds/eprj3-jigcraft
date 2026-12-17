"""测试产线测试脚本多后端 (dry-run / serial / pyvisa + 故障注入)、.eext 快照抽取与伴侣扩展契约。"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import types
from pathlib import Path

from click.testing import CliRunner

from jigcraft.cli import main as cli_main
from jigcraft.eda.extractor import extract_from_snapshot_json
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.report.test_script_gen import generate_test_script
from jigcraft.solver.dft_planner import plan_probes

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"


def _prepare_runner_script(tmp_path: Path) -> Path:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan: ProbePlan = plan_probes(dut, probe_type="P75", allow_downgrade=True)
    script_path = tmp_path / "test_runner.py"
    generate_test_script(dut, plan, script_path)
    return script_path


def test_runner_dry_run_and_fault_injection(tmp_path: Path) -> None:
    script_path = _prepare_runner_script(tmp_path)

    ok_report = tmp_path / "ok.json"
    res_ok = subprocess.run(
        [sys.executable, str(script_path), "--backend", "dry-run", "--report", str(ok_report)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok.returncode == 0, res_ok.stderr
    ok_data = json.loads(ok_report.read_text(encoding="utf-8"))
    assert ok_data["backend"] == "dry-run"
    assert ok_data["overall_passed"] is True

    short_report = tmp_path / "short.json"
    res_short = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--backend",
            "dry-run",
            "--inject-fault",
            "short",
            "--report",
            str(short_report),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_short.returncode == 1
    short_data = json.loads(short_report.read_text(encoding="utf-8"))
    assert short_data["overall_passed"] is False
    assert any(c["stage"] == "short_check" and not c["passed"] for c in short_data["checks"])

    volt_report = tmp_path / "volt.json"
    res_volt = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--backend",
            "dry-run",
            "--inject-fault",
            "voltage",
            "--report",
            str(volt_report),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_volt.returncode == 1
    volt_data = json.loads(volt_report.read_text(encoding="utf-8"))
    assert volt_data["overall_passed"] is False
    assert any(c["stage"] == "voltage_rail" and not c["passed"] for c in volt_data["checks"])


def test_runner_serial_and_pyvisa_backends_mocked(tmp_path: Path, monkeypatch) -> None:
    script_path = _prepare_runner_script(tmp_path)
    spec = importlib.util.spec_from_file_location("generated_test_runner", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 1) Mock pyvisa
    visa_cmds: list[str] = []

    class FakeInst:
        def __init__(self) -> None:
            self._last_write = ""

        def write(self, cmd: str) -> None:
            self._last_write = cmd
            visa_cmds.append(f"W:{cmd}")

        def query(self, cmd: str) -> str:
            visa_cmds.append(f"Q:{cmd}")
            if "RES" in cmd:
                return "18000.0\n"
            # TC-01 includes BAT_P (3.00~4.25V) or VBUS (4.75~5.25V); 3.80V or 5.01V depending on pin
            for p in mod.PINS:
                if p["net_class"] == "power" and p["header_pin"] in self._last_write:
                    return f"{(p['vmin'] + p['vmax']) * 0.5:.3f}\n"
            return "3.80\n"

        def close(self) -> None:
            visa_cmds.append("INST_CLOSE")

    class FakeRM:
        def open_resource(self, res: str) -> FakeInst:
            visa_cmds.append(f"OPEN:{res}")
            return FakeInst()

        def close(self) -> None:
            visa_cmds.append("RM_CLOSE")

    fake_pyvisa = types.ModuleType("pyvisa")
    fake_pyvisa.ResourceManager = FakeRM  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyvisa", fake_pyvisa)

    drv_visa = mod.FixtureDriver(
        dry_run=False,
        backend="pyvisa",
        visa_resource="USB0::0x1AB1::0x0C94::DM3O::INSTR",
    )
    drv_visa.open()
    try:
        summary_visa = mod.run_suite(drv_visa)
    finally:
        drv_visa.close()

    assert summary_visa["backend"] == "pyvisa"
    assert summary_visa["dry_run"] is False
    assert summary_visa["overall_passed"] is True
    assert any(c.startswith("Q:MEAS:RES?") for c in visa_cmds)
    assert any(c.startswith("Q:MEAS:VOLT:DC?") for c in visa_cmds)
    assert "INST_CLOSE" in visa_cmds and "RM_CLOSE" in visa_cmds

    # 2) Mock pyserial
    ser_cmds: list[str] = []

    class FakeSerial:
        def __init__(self, port: str, baud: int, timeout: float = 2.0) -> None:
            ser_cmds.append(f"OPEN:{port}:{baud}")
            self._last = ""

        def write(self, data: bytes) -> None:
            self._last = data.decode("ascii")
            ser_cmds.append(f"W:{self._last.strip()}")

        def readline(self) -> bytes:
            if "MEAS:CONT" in self._last:
                return b"15000.0\n"
            for p in mod.PINS:
                if p["net_class"] == "power" and p["header_pin"] in self._last:
                    return f"{(p['vmin'] + p['vmax']) * 0.5:.3f}\n".encode("ascii")
            return b"3.80\n"

        def close(self) -> None:
            ser_cmds.append("SER_CLOSE")

    fake_serial = types.ModuleType("serial")
    fake_serial.Serial = FakeSerial  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "serial", fake_serial)

    drv_ser = mod.FixtureDriver(dry_run=False, backend="serial", port="COM99", baud=115200)
    drv_ser.open()
    try:
        summary_ser = mod.run_suite(drv_ser)
    finally:
        drv_ser.close()

    assert summary_ser["backend"] == "serial"
    assert summary_ser["dry_run"] is False
    assert summary_ser["overall_passed"] is True
    assert "OPEN:COM99:115200" in ser_cmds
    assert "SER_CLOSE" in ser_cmds


def test_extract_from_eext_snapshot_json_and_cli(tmp_path: Path) -> None:
    snap = {
        "schemaVersion": "1.0.0",
        "sourceExtension": "eprj3-jigcraft-companion@0.1.0",
        "projectName": "eext_demo_board",
        "projectUuid": "proj-123",
        "outlines": [
            [0, 0, "L", 1968.5, 0, 1968.5, 1181.1, 0, 1181.1, 0, 0],  # 50x30 mm in 10-mil
        ],
        "components": [
            {
                "primitiveId": "c1",
                "designator": "J1",
                "name": "USB-C",
                "footprint": "USB-TYPE-C-16P",
                "layer": 1,
                "x": 984.25,
                "y": 590.55,
                "rotation": 0,
                "model3D": True,
                "supplierId": "",
            }
        ],
        "pads": [
            {
                "primitiveId": "p1",
                "componentId": "c1",
                "designator": "J1",
                "padNumber": "1",
                "net": "GND",
                "layer": 12,
                "x": 393.7,
                "y": 393.7,
                "rotation": 0,
                "pad": ["ELLIPSE", 80, 80],
                "hole": ["CIRCLE", 40],
                "metallization": True,
                "padType": 0,
            },
            {
                "primitiveId": "p2",
                "componentId": "c1",
                "designator": "J1",
                "padNumber": "2",
                "net": "VBUS",
                "layer": 2,
                "x": 787.4,
                "y": 590.55,
                "rotation": 0,
                "pad": ["RECT", 60, 60],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
        ],
        "vias": [],
        "warnings": [],
    }
    snap_path = tmp_path / "demo_jigcraft_snapshot.json"
    snap_path.write_text(json.dumps(snap), encoding="utf-8")

    dut = extract_from_snapshot_json(snap_path)
    assert dut.source_mode == "eda_extension"
    assert dut.project_name == "eext_demo_board"
    assert 49.5 <= dut.outline.width_mm <= 50.5
    assert 29.5 <= dut.outline.height_mm <= 30.5
    assert len(dut.pads) == 2

    out_ir = tmp_path / "dut_ir.json"
    res = CliRunner().invoke(cli_main, ["extract", "--eprj3", str(snap_path), "-o", str(out_ir)])
    assert res.exit_code == 0, res.output
    assert out_ir.exists()


def test_eda_extension_manifest_and_exports_contract() -> None:
    ext_dir = ROOT / "eda-extension"
    manifest = json.loads((ext_dir / "extension.json").read_text(encoding="utf-8"))
    index_ts = (ext_dir / "src" / "index.ts").read_text(encoding="utf-8")

    assert re.fullmatch(r"[a-z0-9-]{5,30}", manifest["name"])
    assert re.fullmatch(r"[0-9a-f]{32}", manifest["uuid"]), f"uuid 未回填或格式非法: {manifest['uuid']!r}"

    for scope in ("home", "pcb"):
        for group in manifest["headerMenus"][scope]:
            for item in group["menuItems"]:
                fn = item["registerFn"]
                assert f"export async function {fn}" in index_ts or f"export function {fn}" in index_ts
