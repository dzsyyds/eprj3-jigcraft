"""Route 3 (v0.7.0) 回归测试：build123d 受限沙箱、外廓嫁接、干涉红区高亮与多轮自愈 Diff。"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from jigcraft.bridge_server import create_bridge_server
from jigcraft.cad.code_sandbox import (
    run_sandbox_script,
    run_self_healing_codegen,
)
from jigcraft.cad.sandbox_worker import validate_sandbox_ast
from jigcraft.ir.models import DutIR
from jigcraft.mcp_server import (
    generate_ai_codegen_shell_tool,
    mcp,
    run_build123d_sandbox_tool,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TC02_IR = REPO_ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"


def _load_tc02() -> DutIR:
    assert TC02_IR.exists(), f"missing fixture: {TC02_IR}"
    return DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))


def test_sandbox_ast_and_runtime_security_guards(tmp_path: Path) -> None:
    dut = _load_tc02()

    bad_snippets = [
        "import os\nresult = None\n",
        "from subprocess import Popen\nresult = None\n",
        "x = __import__('os')\n",
        "x = ().__class__.__base__.__subclasses__()\n",
        "f = open('pwn.txt', 'w')\n",
        "eval('1+1')\n",
    ]
    for code in bad_snippets:
        viols = validate_sandbox_ast(code)
        assert viols, f"expected AST rejection for: {code!r}"
        res = run_sandbox_script(dut, code, tmp_path / "sec_case", timeout_sec=10.0)
        assert res.ok is False
        assert res.stage_failed == "ast_security"

    # 硬超时强杀测试（while True 死循环）
    loop_code = "while True:\n    pass\n"
    t_res = run_sandbox_script(dut, loop_code, tmp_path / "timeout_case", timeout_sec=1.8)
    assert t_res.ok is False
    assert t_res.stage_failed == "timeout"


def test_self_healing_clash_overlay_and_diff(tmp_path: Path) -> None:
    dut = _load_tc02()
    res = run_self_healing_codegen(
        dut,
        tmp_path / "heal_direct",
        prompt="八角工业盒，带顶部视窗",
        graft_outer=False,
        max_attempts=3,
        simulate_clash=True,
    )
    assert len(res.attempts) >= 2
    a1, a2 = res.attempts[0], res.attempts[1]
    assert a1.ok is False
    assert a1.stage_failed == "interference"
    assert a1.interference_mm3 > 0.0
    assert a1.clash_overlay_stl is not None
    assert Path(a1.clash_overlay_stl).exists()
    assert Path(a1.clash_overlay_stl).stat().st_size > 84
    assert a1.clashes

    assert res.ok is True
    assert a2.ok is True
    assert a2.brep_valid is True
    assert a2.watertight is True
    assert a2.interference_mm3 == 0.0
    assert a2.interference_delta_mm3 is not None and a2.interference_delta_mm3 < 0.0
    assert a2.volume_delta_mm3 is not None
    assert any(d.kind == "add" for d in a2.code_diff_lines)
    assert any(d.kind == "del" for d in a2.code_diff_lines)
    assert a2.assembly_step and Path(a2.assembly_step).exists()
    assert res.script_path and Path(res.script_path).exists()


def test_outer_solid_grafting_self_healing(tmp_path: Path) -> None:
    dut = _load_tc02()
    res = run_self_healing_codegen(
        dut,
        tmp_path / "heal_graft",
        prompt="圆角猫耳桌面盒",
        graft_outer=True,
        max_attempts=3,
        simulate_clash=True,
    )
    assert len(res.attempts) >= 2
    assert res.attempts[0].ok is False
    assert res.attempts[0].output_mode == "outer_graft"
    assert res.ok is True
    final = res.attempts[-1]
    assert final.output_mode == "outer_graft"
    assert final.brep_valid is True
    assert final.watertight is True
    assert final.interference_mm3 == 0.0
    assert final.bottom_shell_stl and Path(final.bottom_shell_stl).exists()
    assert final.top_shell_stl and Path(final.top_shell_stl).exists()
    assert final.assembly_step and Path(final.assembly_step).exists()
    assert final.preview_png and Path(final.preview_png).exists()


def test_mcp_exposes_13_tools_and_sandbox_works(tmp_path: Path) -> None:
    tool_names = set(getattr(mcp, "_tool_manager")._tools.keys())
    assert len(tool_names) == 14
    assert "run_build123d_sandbox_tool" in tool_names
    assert "generate_ai_codegen_shell_tool" in tool_names

    bad = run_build123d_sandbox_tool(
        str(TC02_IR),
        "import os\nresult = None\n",
        str(tmp_path / "mcp_bad"),
    )
    assert bad["ok"] is False
    assert bad["stage_failed"] == "ast_security"

    good = generate_ai_codegen_shell_tool(
        str(TC02_IR),
        str(tmp_path / "mcp_heal"),
        prompt="圆角工业盒",
        graft_outer=False,
        max_attempts=3,
        simulate_clash=True,
    )
    assert good["ok"] is True
    assert len(good["attempts"]) >= 2


def test_bridge_v07_ai_codegen_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIGCRAFT_BRIDGE_OUT", str(tmp_path))
    srv = create_bridge_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/health", timeout=10) as r:
            health = json.loads(r.read().decode("utf-8"))
        assert health["version"] == __import__("jigcraft").__version__
        assert "/api/ai-codegen" in health["endpoints"]
        assert len(health["endpoints"]) >= 23

        # 使用嘉立创EDA mil 单位标准快照格式（与 test_bridge_server.py 一致）
        snap = {
            "schemaVersion": "1.0.0",
            "projectName": "BridgeCodegenBoard",
            "outlines": [[0, 0, 1600, 0, 1600, 1200, 0, 1200]],
            "components": [
                {
                    "primitiveId": "c1",
                    "designator": "U1",
                    "name": "ESP32",
                    "footprint": "TO-220",
                    "layer": 1,
                    "x": 800,
                    "y": 600,
                    "rotation": 0,
                }
            ],
            "pads": [
                {
                    "primitiveId": "p1",
                    "componentId": "c1",
                    "designator": "U1",
                    "padNumber": "1",
                    "net": "VCC",
                    "layer": 2,
                    "x": 750,
                    "y": 600,
                    "rotation": 0,
                    "pad": ["RECT", 40, 40],
                    "hole": None,
                    "metallization": True,
                    "padType": 1,
                },
                {
                    "primitiveId": "p2",
                    "componentId": "c1",
                    "designator": "U1",
                    "padNumber": "2",
                    "net": "GND",
                    "layer": 2,
                    "x": 850,
                    "y": 600,
                    "rotation": 0,
                    "pad": ["RECT", 40, 40],
                    "hole": None,
                    "metallization": True,
                    "padType": 1,
                },
            ],
            "vias": [],
        }

        # 1) 静态安全拦截
        req_bad = urllib.request.Request(
            f"{base}/api/ai-codegen",
            data=json.dumps({"snapshot": snap, "mode": "code", "code": "import os\nresult=1"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_bad, timeout=30) as r:
            bad_resp = json.loads(r.read().decode("utf-8"))
        assert bad_resp["ok"] is False
        assert bad_resp["attempts"][0]["stage_failed"] == "ast_security"

        # 2) 首轮干涉红区 + 次轮自愈 + viewer-mesh 下载验证
        req_ok = urllib.request.Request(
            f"{base}/api/ai-codegen",
            data=json.dumps(
                {
                    "snapshot": snap,
                    "mode": "prompt",
                    "prompt": "八角工业盒",
                    "simulate_clash": True,
                    "max_attempts": 3,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_ok, timeout=180) as r:
            ok_resp = json.loads(r.read().decode("utf-8"))
        assert ok_resp["ok"] is True
        assert len(ok_resp["attempts"]) >= 2
        att1 = ok_resp["attempts"][0]
        assert att1["has_clash_overlay"] is True
        vb1 = att1["viewer_bundle"]
        clash_parts = [p for p in vb1["parts"] if p["key"] == "clash"]
        assert len(clash_parts) == 1
        assert clash_parts[0]["highlight"] is True
        mesh_url = f"{base}/api/viewer-mesh?token={vb1['token']}&part=clash"
        with urllib.request.urlopen(mesh_url, timeout=15) as r:
            clash_stl_bytes = r.read()
        assert len(clash_stl_bytes) > 84
    finally:
        srv.shutdown()
        srv.server_close()


def test_repair_comment_dedup_and_manual_timeout_short_circuit(tmp_path: Path) -> None:
    from jigcraft.cad.code_sandbox import SandboxAttemptResult, repair_code_deterministically

    dut = _load_tc02()
    code = "TOP_CLEAR_MM = 0.50\nEXTRA_MARGIN_MM = 0.00\n"
    att = SandboxAttemptResult(
        attempt_index=1,
        ok=False,
        stage_failed="interference",
        code=code,
        need_expand_xy_mm=2.0,
        need_raise_top_mm=2.0,
    )
    once = repair_code_deterministically(code, att, dut)
    twice = repair_code_deterministically(once, att, dut)
    assert twice.count("# auto-healed (+clearance)") == 1
    assert twice.count("# auto-healed (+margin)") == 1

    res = run_self_healing_codegen(
        dut,
        tmp_path / "manual_timeout",
        initial_code="while True:\n    pass\n",
        max_attempts=3,
        timeout_sec=1.5,
    )
    assert res.ok is False
    assert len(res.attempts) == 1
    assert res.attempts[0].stage_failed == "timeout"
