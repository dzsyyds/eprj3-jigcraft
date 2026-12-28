"""v0.8.0 Module C 回归测试：primitives 安全代理、6 套免 Key 预设、多模态视觉反思、载板增强与一键制造包。"""

from __future__ import annotations

import base64
import csv
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jigcraft.cad import code_sandbox
from jigcraft.cad.form_shell import FormShellParams
from jigcraft.cad.primitives_lib import KEYLESS_CODEGEN_PRESETS
from jigcraft.cad.sandbox_worker import _build_safe_primitives_proxy, validate_sandbox_ast
from jigcraft.eda.carrier_pcb import (
    classify_carrier_net,
    export_carrier_fab_pack,
    pair_differential_nets,
    prepare_carrier_pcb_args,
)
from jigcraft.ir.models import BoardOutline, ComponentRecord, DutIR, ProbeAssignment, ProbePlan


def _simple_dut() -> DutIR:
    return DutIR(
        project_name="ModC_Board",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (42.0, 0.0), (42.0, 32.0), (0.0, 32.0)],
            bbox_mm=(0.0, 0.0, 42.0, 32.0),
            width_mm=42.0,
            height_mm=32.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[],
        components=[
            ComponentRecord(primitive_id="u1", designator="U1", footprint="SOIC-8", side="top", x_mm=21.0, y_mm=16.0, bbox_mm=(18.0, 13.0, 24.0, 19.0), height_mm=1.8),
        ],
    )


def test_sandbox_primitives_sa01_security_maintained() -> None:
    pr = _build_safe_primitives_proxy()
    assert callable(pr.rounded_shell_body)
    with pytest.raises(AttributeError):
        _ = pr._members
    with pytest.raises(AttributeError):
        _ = pr.__dict__
    with pytest.raises(AttributeError):
        _ = pr.open
    assert validate_sandbox_ast("import primitives as pr\nouter_solid = pr.rounded_shell_body(30,20,-5,8)") == []
    assert validate_sandbox_ast("import os\nimport primitives as pr") != []


def test_codegen_6_keyless_presets_zero_interference(tmp_path: Path) -> None:
    dut = _simple_dut()
    assert len(KEYLESS_CODEGEN_PRESETS) == 6
    fp = FormShellParams(draft_analysis=False, optimize_print_orientation=False)
    for preset_name in KEYLESS_CODEGEN_PRESETS:
        res = code_sandbox.run_self_healing_codegen(
            dut,
            tmp_path / f"preset_{preset_name}",
            prompt="preset run",
            preset=preset_name,
            graft_outer=True,
            max_attempts=2,
            form_params=fp,
        )
        assert res.ok is True, f"preset {preset_name} failed: {res.attempts[-1].diagnostics}"
        assert res.attempts[-1].interference_mm3 == 0.0


def test_codegen_vision_reflection_payload_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIGCRAFT_LLM_API_KEY", "sk-test-fake")
    monkeypatch.setenv("JIGCRAFT_LLM_BASE_URL", "https://api.example.com/v1")
    fake_png = tmp_path / "preview.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    seen_payloads: list[dict] = []

    def _fake_urlopen_ok(req, **_kw):
        body = json.loads(req.data.decode("utf-8"))
        seen_payloads.append(body)
        resp = {"choices": [{"message": {"content": "```python\nimport primitives as pr\nouter_solid = pr.rounded_shell_body(40,30,-4,8)\n```"}}]}
        return json.dumps(resp).encode("utf-8"), "application/json"

    prev_attempt = code_sandbox.SandboxAttemptResult(
        attempt_index=1,
        ok=False,
        stage_failed="interference",
        code="x = 1",
        preview_png=str(fake_png),
        diagnostics=["clash"],
    )
    with patch.object(code_sandbox, "safe_urlopen", side_effect=_fake_urlopen_ok):
        code, note = code_sandbox._try_llm_generate_or_repair(
            "test", {"width_mm": 40}, [prev_attempt], True, enable_vision_reflection=True
        )
    assert code is not None and "rounded_shell_body" in code
    assert note == "vision_reflection"
    last_msg = seen_payloads[0]["messages"][-1]
    assert isinstance(last_msg["content"], list)
    assert any(c.get("type") == "image_url" for c in last_msg["content"])

    # 模拟视觉接口报错时优雅降级为纯文本
    call_n = {"n": 0}

    def _fake_urlopen_fallback(req, **_kw):
        call_n["n"] += 1
        if call_n["n"] == 1:
            raise RuntimeError("HTTP 400 image_url unsupported")
        return _fake_urlopen_ok(req)

    with patch.object(code_sandbox, "safe_urlopen", side_effect=_fake_urlopen_fallback):
        code2, note2 = code_sandbox._try_llm_generate_or_repair(
            "test", {"width_mm": 40}, [prev_attempt], True, enable_vision_reflection=True
        )
    assert code2 is not None
    assert note2 and "downgraded" in note2


def test_carrier_pcb_power_diff_templates_pour_and_fab_pack(tmp_path: Path) -> None:
    assert classify_carrier_net("GND") == "power"
    assert classify_carrier_net("VCC_3V3") == "power"
    assert classify_carrier_net("USB_DP") == "diff"
    assert classify_carrier_net("SWCLK") == "debug"
    assert classify_carrier_net("LED_DATA") == "signal"
    assert pair_differential_nets(["LED_DATA", "USB_DM", "GND", "USB_DP"]) == [("USB_DP", "USB_DM")]

    dut = _simple_dut()
    probes = [
        ProbeAssignment(probe_index=1, net="LED_DATA", probe_type="P75", source_primitive_id="p1", dut_x_mm=10, dut_y_mm=10, carrier_x_mm=32, carrier_y_mm=10, score=1.0),
        ProbeAssignment(probe_index=2, net="USB_DM", probe_type="P75", source_primitive_id="p2", dut_x_mm=14, dut_y_mm=10, carrier_x_mm=28, carrier_y_mm=10, score=1.0),
        ProbeAssignment(probe_index=3, net="USB_DP", probe_type="P75", source_primitive_id="p3", dut_x_mm=18, dut_y_mm=10, carrier_x_mm=24, carrier_y_mm=10, score=1.0),
        ProbeAssignment(probe_index=4, net="GND", probe_type="P75", source_primitive_id="p4", dut_x_mm=22, dut_y_mm=10, carrier_x_mm=20, carrier_y_mm=10, score=1.0),
        ProbeAssignment(probe_index=5, net="VCC_5V", probe_type="P75", source_primitive_id="p5", dut_x_mm=26, dut_y_mm=10, carrier_x_mm=16, carrier_y_mm=10, score=1.0),
    ]
    plan = ProbePlan(
        project_name="ModC_Board",
        default_probe_type="P75",
        mirror_axis_x_mm=21.0,
        alignment_strategy="corner_l_recess",
        target_nets=[p.net for p in probes],
        coverage_ratio=1.0,
        ok=True,
        probes=probes,
    )

    for tpl in ("header_254", "xh_254", "typec_debug", "bnc_banana"):
        geom, args = prepare_carrier_pcb_args(dut, plan, breakout_template=tpl, enable_gnd_pour=True)  # type: ignore[arg-type]
        assert args["enableGndPour"] is True
        assert args["hasGndNet"] is True
        assert args["pourPolygonSource"][0] == "R"
        assert geom["net_rules"]["GND"]["trace_width_mm"] == 0.8
        assert geom["net_rules"]["LED_DATA"]["trace_width_mm"] == 0.25
        # 差分对必须邻脚排列且带 [DIFF] 标签
        h_nets = [h["net"] for h in geom["header_pads_mil"] if h["padNumber"].startswith("H")]
        dp_i, dm_i = h_nets.index("USB_DP"), h_nets.index("USB_DM")
        assert abs(dp_i - dm_i) == 1
        assert geom["net_rules"]["USB_DP"]["tag"] == "[DIFF]"
        if tpl == "bnc_banana":
            assert any(h["padNumber"].startswith("BNC") for h in geom["header_pads_mil"])

    # mock LcedaClient.invoke 验证一键制造包 zip + UTF-16LE TSV -> UTF-8 CSV 规范化
    bom_utf16 = ("\ufeffDesignator\tComment\tFootprint\nR1\t10k\t0603\n").encode("utf-16-le")
    pnp_utf16 = ("\ufeffDesignator\tMid X\tMid Y\nR1\t10mm\t20mm\n").encode("utf-16-le")
    gerber_bytes = b"PK\x05\x06" + b"\x00" * 18
    fake_client = MagicMock()
    fake_client.invoke.return_value = {
        "gerber": {"b64": base64.b64encode(gerber_bytes).decode("ascii")},
        "bom": {"b64": base64.b64encode(bom_utf16).decode("ascii")},
        "pnp": {"b64": base64.b64encode(pnp_utf16).decode("ascii")},
        "errors": [],
    }
    res = export_carrier_fab_pack(fake_client, "sid-1", tmp_path / "fab", stem="ModC_Carrier")
    assert res["ok"] is True
    zp = Path(res["zip_path"])
    assert zp.exists()
    with zipfile.ZipFile(zp, "r") as zf:
        names = set(zf.namelist())
        assert "ModC_Carrier_Gerber.zip" in names
        assert "ModC_Carrier_BOM.csv" in names
        assert "ModC_Carrier_PickAndPlace.csv" in names
        assert "manifest.json" in names
        bom_txt = zf.read("ModC_Carrier_BOM.csv").decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(bom_txt)))
        assert rows[0] == ["Designator", "Comment", "Footprint"]
        assert rows[1] == ["R1", "10k", "0603"]
