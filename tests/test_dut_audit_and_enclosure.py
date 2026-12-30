"""DUT 前置机械审计 (audit-dut) 与紧贴式原生 3D 外壳重构测试。"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from jigcraft import cli
from jigcraft.cad.builder_b123d import JigParams
from jigcraft.eda.dut_audit import audit_dut, classify_connector
from jigcraft.eda.lceda_client import LcedaCliError, detect_eda_cli
from jigcraft.eda.native_shell import (
    build_native_shell_epcb2_lines,
    embed_native_shell_into_epcb2,
)
from jigcraft.ir.models import (
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
)

ROOT = Path(__file__).resolve().parent.parent
TC01_IR = ROOT / "examples" / "tc01_555_breathing_led" / "dut_ir.json"


def _has_lceda_cli() -> bool:
    try:
        detect_eda_cli()
        return True
    except LcedaCliError:
        return False


def _make_clean_dut() -> DutIR:
    pts = [(0.0, 0.0), (52.0, 0.0), (52.0, 36.0), (0.0, 36.0), (0.0, 0.0)]
    comps = [
        ComponentRecord(
            primitive_id="c_j1",
            designator="J1",
            name="TYPE-C",
            footprint="USB-C_SMD-TYPE-C-31-M-12_1",
            side="top",
            x_mm=3.8,
            y_mm=18.0,
            rotation_deg=270.0,
            bbox_mm=(0.1, 13.0, 6.8, 23.0),
            height_mm=3.26,
            height_source="model_3d",
        ),
        ComponentRecord(
            primitive_id="c_sw1",
            designator="SW1",
            name="MSK12C02",
            footprint="SW-TH_MSK12C02",
            side="top",
            x_mm=49.5,
            y_mm=22.0,
            rotation_deg=90.0,
            bbox_mm=(47.0, 17.8, 51.8, 26.2),
            height_mm=1.6,
            height_source="model_3d",
        ),
        ComponentRecord(
            primitive_id="c_j2",
            designator="J2",
            name="BAT_HDR",
            footprint="CONN-TH_B2B-PH-K-S",
            side="top",
            x_mm=11.5,
            y_mm=8.5,
            rotation_deg=0.0,
            bbox_mm=(9.7, 7.7, 13.3, 9.3),
            height_mm=6.0,
            height_source="model_3d",
        ),
    ]
    pads = [
        # J1 signal pins at x=6.3 (> x_mm=3.8) -> outward normal points -X
        PadRecord(
            primitive_id="p_j1_a5",
            designator="J1",
            pad_number="A5",
            net="USB_CC1",
            layer_id=1,
            side="top",
            x_mm=6.3,
            y_mm=18.5,
            width_mm=0.3,
            height_mm=0.8,
        ),
        PadRecord(
            primitive_id="p_j1_b5",
            designator="J1",
            pad_number="B5",
            net="USB_CC2",
            layer_id=1,
            side="top",
            x_mm=6.3,
            y_mm=17.5,
            width_mm=0.3,
            height_mm=0.8,
        ),
        # SW1 signal pins at x=47.8 (< x_mm=49.5) -> outward normal points +X
        PadRecord(
            primitive_id="p_sw1_1",
            designator="SW1",
            pad_number="1",
            net="VBAT",
            layer_id=1,
            side="top",
            x_mm=47.8,
            y_mm=23.5,
            width_mm=0.7,
            height_mm=1.0,
        ),
        PadRecord(
            primitive_id="p_sw1_2",
            designator="SW1",
            pad_number="2",
            net="VCC_SW",
            layer_id=1,
            side="top",
            x_mm=47.8,
            y_mm=21.2,
            width_mm=0.7,
            height_mm=1.0,
        ),
    ]
    holes = [
        MountingHole(id=f"h{i}", x_mm=x, y_mm=y, diameter_mm=2.7)
        for i, (x, y) in enumerate([(3.5, 3.5), (48.5, 3.5), (48.5, 32.5), (3.5, 32.5)])
    ]
    return DutIR(
        project_name="clean_v2_test",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=pts,
            bbox_mm=(0.0, 0.0, 52.0, 36.0),
            width_mm=52.0,
            height_mm=36.0,
        ),
        mounting_holes=holes,
        pads=pads,
        components=comps,
    )


def test_connector_classifier_distinguishes_vertical_and_side_entry() -> None:
    assert classify_connector("USB-C_SMD-TYPE-C-31-M-12_1", "TYPE-C", "J1") == "side_entry"
    assert classify_connector("SW-TH_MSK12C02", "MSK12C02", "SW1") == "side_entry"
    assert classify_connector("CONN-TH_B2B-PH-K-S", "PH2.0", "J2") == "top_entry_vertical"
    assert classify_connector("R0805", "10k", "R1") == "none"


def test_audit_dut_catches_tc01_defects_and_passes_clean_board() -> None:
    old_dut = DutIR.model_validate_json(TC01_IR.read_text(encoding="utf-8"))
    old_report = audit_dut(old_dut)
    assert old_report.passed is False
    assert old_report.error_count >= 2
    assert old_report.warning_count >= 1
    cats = {f.category for f in old_report.findings}
    assert "edge_connector_orientation" in cats
    assert "mounting_holes" in cats

    clean_dut = _make_clean_dut()
    clean_report = audit_dut(clean_dut)
    assert clean_report.passed is True
    assert clean_report.error_count == 0
    assert clean_report.warning_count == 0


def test_snug_enclosure_mode_skips_vertical_header_and_uses_layer53_slots() -> None:
    dut = _make_clean_dut()
    lines, meta = build_native_shell_epcb2_lines(
        dut, probe_plan=None, params=JigParams(enclosure_mode=True)
    )
    assert meta["crease_count"] == 2  # only left (J1) + right (SW1), NOT J2
    assert meta["slot_count"] == 2

    records = [
        (json.loads(l[:-1].split("||", 1)[0]), json.loads(l[:-1].split("||", 1)[1]))
        for l in lines
    ]
    shell_rec = next(b for h, b in records if h["type"] == "SHELL")
    # Shell path should be ~2.4mm larger per side (~56.8mm wide), NOT +8mm per side (68mm)
    ring = shell_rec["path"][0]
    xs = [float(ring[i]) * 0.0254 for i in range(0, len(ring), 3)]
    shell_w = max(xs) - min(xs)
    assert 55.5 <= shell_w <= 58.0

    for h, b in records:
        if h["type"] == "SHELL_ENTITY" and b.get("type") == "SLOT":
            assert b["layerId"] == 53
            assert b["slotOptions"] == ["ENTITY", "SCREW_PILLAR", "OUTLINE"]
            assert len(b.get("refs", [])) == 1


def test_embed_native_shell_preserves_source_records_and_cli_audit(tmp_path: Path) -> None:
    dut = _make_clean_dut()
    src_epcb2 = tmp_path / "src.epcb2"
    out_epcb2 = tmp_path / "out.epcb2"

    # Build a minimal valid source .epcb2 containing a copper LINE record to verify preservation
    base_lines, _ = build_native_shell_epcb2_lines(dut, params=JigParams(enclosure_mode=True))
    kept_base = [
        ln for ln in base_lines
        if json.loads(ln[:-1].split("||", 1)[0])["type"] not in ("SHELL", "CREASE", "SHELL_ENTITY")
    ]
    kept_base.append(
        '{"type":"POLY","ticket":99,"id":"e_keep_track"}||{"partitionId":null,"groupId":0,"layerId":1,"locked":false,"zIndex":-1,"netName":"VBUS","width":10,"path":[100,100,"L",300,100],"polyType":"TRACK"}|'
    )
    src_epcb2.write_text("\n".join(kept_base) + "\n", encoding="utf-8", newline="\n")

    has_cli = _has_lceda_cli()
    res = embed_native_shell_into_epcb2(src_epcb2, dut, out_epcb2, validate=has_cli)
    out_text = out_epcb2.read_text(encoding="utf-8")
    assert "e_keep_track" in out_text
    assert '"type":"SHELL"' in out_text
    if has_cli:
        assert res.validation_ok is True
        assert res.validation_summary.get("error", 0) == 0

    # CLI audit-dut smoke test
    dut_json = tmp_path / "clean_dut.json"
    dut_json.write_text(dut.model_dump_json(indent=2), encoding="utf-8")
    runner = CliRunner()
    res_cli = runner.invoke(cli.main, ["audit-dut", str(dut_json)])
    assert res_cli.exit_code == 0, res_cli.output
    assert "passed=True" in res_cli.output


def test_classify_connector_designator_fallback_and_placeholder_bbox() -> None:
    assert classify_connector("", "", "USB1") == "side_entry"
    assert classify_connector("", "", "TypeC1") == "side_entry"
    assert classify_connector("", "", "J2") == "none"

    pts = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0), (0.0, 0.0)]
    comps = [
        ComponentRecord(
            primitive_id="c1",
            designator="R1",
            side="top",
            x_mm=10.0,
            y_mm=10.0,
            bbox_mm=(9.0, 9.0, 11.0, 11.0),
            height_mm=1.0,
        ),
        ComponentRecord(
            primitive_id="c2",
            designator="R2",
            side="top",
            x_mm=11.0,
            y_mm=10.0,
            bbox_mm=(10.0, 9.0, 12.0, 11.0),
            height_mm=1.0,
        ),
    ]
    dut = DutIR(
        project_name="synthetic_bbox",
        source_mode="synthetic",
        outline=BoardOutline(points_mm=pts, bbox_mm=(0.0, 0.0, 40.0, 40.0), width_mm=40.0, height_mm=40.0),
        components=comps,
        mounting_holes=[MountingHole(id="mh1", x_mm=3.0, y_mm=3.0, diameter_mm=2.5, pad_diameter_mm=4.5)],
    )
    report = audit_dut(dut)
    assert report.passed is True
    assert not any(f.category == "component_overlap" for f in report.findings)


def test_embed_native_shell_activates_hidden_shell_layers(tmp_path: Path) -> None:
    dut = _make_clean_dut()
    src_epcb2 = tmp_path / "hidden_layers.epcb2"
    out_epcb2 = tmp_path / "activated.epcb2"
    src_epcb2.write_text(
        "\n".join(
            [
                '{"type":"HEAD","ticket":1,"id":"HEAD"}||{"version":"3.0","docType":"PCB","editorVersion":"4.1.128"}|',
                '{"type":"LAYER","ticket":2,"id":"[\\"LAYER\\",53]"}||{"layerId":53,"layerType":"3D_SHELL_OUTLINE","layerName":"3D Shell Outline Layer","use":false,"show":false,"locked":false}|',
                '{"type":"BOARD","ticket":3,"id":"BOARD"}||{"path":[[0,0,"L",2047.24,0,"L",2047.24,1417.32,"L",0,1417.32]]}|',
            ]
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    embed_native_shell_into_epcb2(src_epcb2, dut, out_epcb2, validate=False)
    for line in out_epcb2.read_text(encoding="utf-8").splitlines():
        if "||" not in line:
            continue
        hdr_s, body_s = (line[:-1] if line.endswith("|") else line).split("||", 1)
        if json.loads(hdr_s).get("id") == '["LAYER",53]':
            body = json.loads(body_s)
            assert body["use"] is True
            assert body["show"] is True
            break
    else:
        raise AssertionError("LAYER 53 not found in output .epcb2")
