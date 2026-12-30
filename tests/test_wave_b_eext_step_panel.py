from __future__ import annotations

import asyncio
import base64
import json
import re
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

from click.testing import CliRunner

from jigcraft.bridge_server import create_bridge_server
from jigcraft.cad.hybrid_step import export_hybrid_assembly_step
from jigcraft.cli import main as cli_main
from jigcraft.ir.models import DutIR
from jigcraft.mcp_server import mcp
from jigcraft.solver.panel_dft import build_panel_dft_bundle

ROOT = Path(__file__).resolve().parents[1]
TC01_IR = ROOT / "examples" / "tc01_555_breathing_led" / "dut_ir.json"
TC02_IR = ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"
TC06_OUT = ROOT / "examples" / "tc06_ai_prompt_enclosure" / "out"


def _sample_snapshot() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "projectName": "WaveBBridgeBoard",
        "outlines": [[0, 0, 1600, 0, 1600, 1200, 0, 1200]],
        "components": [
            {
                "primitiveId": "c1",
                "designator": "J1",
                "name": "USB-C",
                "footprint": "USB-TYPE-C-16P",
                "layer": 1,
                "x": 800,
                "y": 500,
                "rotation": 0,
            }
        ],
        "pads": [
            {
                "primitiveId": "p1",
                "componentId": "c1",
                "designator": "J1",
                "padNumber": "1",
                "net": "VBUS",
                "layer": 1,
                "x": 750,
                "y": 500,
                "rotation": 0,
                "pad": ["RECT", 40, 40],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
            {
                "primitiveId": "p2",
                "componentId": "c1",
                "designator": "J1",
                "padNumber": "2",
                "net": "GND",
                "layer": 1,
                "x": 850,
                "y": 500,
                "rotation": 0,
                "pad": ["RECT", 40, 40],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
        ],
        "vias": [],
    }


def _http_json(url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_bridge_server_v030_audit_highlight_and_form_b64(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, h = _http_json(f"{base}/health")
        assert st == 200
        assert h["ok"] is True
        assert h["version"] == __import__("jigcraft").__version__

        st, audit = _http_json(f"{base}/api/audit", {"snapshot": _sample_snapshot()})
        assert st == 200
        assert "highlight_designators" in audit
        assert isinstance(audit["highlight_designators"], list)

        out_dir = tmp_path / "bridge_v030_form"
        st, gen = _http_json(
            f"{base}/api/gen-form",
            {
                "snapshot": _sample_snapshot(),
                "style": "puck",
                "fastener_type": "m2_insert",
                "vent_grille": True,
                "auto_parting_z": True,
                "output_dir": str(out_dir),
            },
        )
        assert st == 200
        assert gen["ok"] is True
        assert len(base64.b64decode(gen["preview_png_b64"])) > 1000
        assert len(base64.b64decode(gen["draft_heatmap_b64"])) > 1000
    finally:
        srv.shutdown()
        srv.server_close()


def test_eext_v030_manifest_iframe_and_package_contract() -> None:
    from jigcraft import __version__

    ext_dir = ROOT / "eda-extension"
    manifest = json.loads((ext_dir / "extension.json").read_text(encoding="utf-8"))
    index_ts = (ext_dir / "src" / "index.ts").read_text(encoding="utf-8")
    panel_html = (ext_dir / "iframe" / "panel.html").read_text(encoding="utf-8")
    panel_js = (ext_dir / "iframe" / "panel.bundle.js").read_text(encoding="utf-8")

    assert manifest["version"] == __version__
    assert manifest["categories"] == ["PCB", "Project"]
    assert manifest["images"]["logo"] == "./images/logo.png"
    assert "banner" not in manifest["images"]
    assert re.fullmatch(r"[0-9a-f]{32}", manifest["uuid"])
    assert "export async function openWorkbench" in index_ts
    assert "doCrossProbeSelect" in index_ts
    assert "zoomToSelectedPrimitives" in index_ts
    assert "doCrossProbeSelect" in (panel_html + "\n" + panel_js)
    assert "zoomToSelectedPrimitives" in (panel_html + "\n" + panel_js)

    eext_path = ext_dir / "build" / "dist" / f"eprj3-jigcraft-companion_v{__version__}.eext"
    if eext_path.exists():
        import io
        from PIL import Image

        with zipfile.ZipFile(eext_path, "r") as zf:
            names = set(zf.namelist())
            assert "iframe/panel.html" in names
            assert "iframe/panel.css" in names
            assert "iframe/panel.bundle.js" in names
            assert "iframe/viewer3d.bundle.js" in names
            assert "dist/index.js" in names
            assert "extension.json" in names
            assert "images/logo.png" in names
            assert "README.md" in names
            assert "CHANGELOG.md" in names
            pkg_manifest = json.loads(zf.read("extension.json").decode("utf-8"))
            assert pkg_manifest["version"] == __version__
            assert pkg_manifest["categories"] == ["PCB", "Project"]

            logo_bytes = zf.read("images/logo.png")
            assert len(logo_bytes) <= 5 * 1024 * 1024
            with Image.open(io.BytesIO(logo_bytes)) as logo_img:
                assert logo_img.width == logo_img.height >= 500

            banner_bytes = zf.read("images/banner.jpg")
            with Image.open(io.BytesIO(banner_bytes)) as banner_img:
                assert abs((banner_img.width / banner_img.height) - (64 / 27)) < 0.01


def test_hybrid_mesh_to_step_on_tc06(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    bot_stl = TC06_OUT / "bottom_shell.stl"
    top_stl = TC06_OUT / "top_shell.stl"
    assert bot_stl.exists() and top_stl.exists()

    out_step = tmp_path / "assembly_hybrid.step"
    info = export_hybrid_assembly_step(dut, bot_stl, top_stl, out_step, max_faces_per_shell=400)
    assert info["read_ok"] is True
    assert info["pcb_brep_analytical"] is True
    assert info["roundtrip_solids"] >= 1
    assert out_step.exists() and out_step.stat().st_size > 1000
    head = out_step.read_text(encoding="utf-8", errors="ignore")[:200]
    assert "ISO-10303-21" in head


def test_panel_dft_2x2_and_runner_cli_and_mcp(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json(TC01_IR.read_text(encoding="utf-8"))
    out_dir = tmp_path / "panel_2x2"
    res = build_panel_dft_bundle(dut, out_dir, cols=2, rows=2, probe_type="P75", generate_3d=False)
    assert res.ok is True, res.warnings
    assert res.slot_count == 4
    assert res.total_probes == 4 * res.probes_per_slot
    assert res.probes_per_slot >= 1
    assert Path(res.panel_overlay_svg).exists()

    # Dry-run all 4 slots pass
    r_ok = subprocess.run(
        [sys.executable, res.panel_test_runner_py, "--backend", "dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ok.returncode == 0, r_ok.stderr
    ok_data = json.loads(r_ok.stdout)
    assert ok_data["overall_passed"] is True
    assert len(ok_data["slots"]) == 4

    # Fault injection on slot 2 fails only slot 2
    r_fail = subprocess.run(
        [sys.executable, res.panel_test_runner_py, "--backend", "dry-run", "--inject-fault-slot", "2"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_fail.returncode == 1
    fail_data = json.loads(r_fail.stdout)
    assert fail_data["overall_passed"] is False
    slot2 = [s for s in fail_data["slots"] if s["slot_index"] == 2][0]
    assert slot2["passed"] is False

    # CLI check
    cli_out = tmp_path / "cli_panel"
    cli_res = CliRunner().invoke(
        cli_main,
        ["panel-dft", str(TC01_IR), "--cols", "2", "--rows", "1", "-o", str(cli_out)],
    )
    assert cli_res.exit_code == 0, cli_res.output

    # MCP 10 tools check
    tools = asyncio.run(mcp.list_tools())
    tool_names = {t.name for t in tools}
    assert "generate_panel_dft_tool" in tool_names
    assert len(tool_names) >= 10
