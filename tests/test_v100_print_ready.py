"""V1-S2 测试：PrintProfile、插头包胶凹槽、命名平放 print_plate.3mf、开源开发板预设与 pick_targets。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import trimesh

from jigcraft.bridge_server import create_bridge_server
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.multiboard import (
    MultiBoardShellParams,
    build_demo_multiboard_payload,
    generate_multiboard_enclosure,
)
from jigcraft.cad.port_overmold import (
    PLUG_OVERMOLD_SPECS,
    classify_port_connector_kind,
    compute_overmold_dimensions,
)
from jigcraft.cad.print_profile import (
    PRINT_PROFILES,
    get_print_profile,
    list_print_profiles,
    resolve_print_settings,
)
from jigcraft.cad.threemf_plate import export_print_plate_3mf
from jigcraft.eda.board_presets import build_board_preset, list_board_presets
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.ir.models import AssemblyIR, BoardLayerSpec, BoardMateRule


def test_print_profiles_and_hole_compensation(tmp_path: Path) -> None:
    assert set(PRINT_PROFILES.keys()) == {"custom", "fdm_04", "jlc_sla", "sls_nylon"}
    assert len(list_print_profiles()) == 4
    fdm = get_print_profile("fdm_04")
    assert fdm.min_wall_mm == 2.0
    assert fdm.hole_compensation_mm == 0.25

    resolved = resolve_print_settings("fdm_04", wall_mm=1.2, clearance_mm=0.6, pcb_fit_mm=0.1)
    assert resolved["wall_mm"] == 2.0
    assert resolved["pcb_fit_mm"] == 0.30
    assert resolved["enforced_min_wall"] is True
    assert resolved["enforced_min_pcb_fit"] is True
    assert resolved["hole_comp_r_mm"] == 0.125

    dut = build_board_preset("esp32_devkit")
    res = generate_form_enclosure(
        dut,
        tmp_path / "fdm_esp32",
        FormShellParams(
            style="custom",
            fastener_type="m2_insert",
            wall_thickness_mm=1.5,
            print_profile="fdm_04",
            plug_overmold_recess=True,
        ),
    )
    assert res.ok is True
    assert res.total_interference_volume_mm3 == 0.0
    assert res.fasteners is not None
    # M2 热熔螺母基础孔径 3.2mm + FDM 补偿 0.25mm = 3.45mm
    assert abs(res.fasteners.hole_diameter_mm - 3.45) < 1e-3
    assert res.print_profile_meta["wall_mm"] == 2.0
    assert res.print_plate_3mf is not None and Path(res.print_plate_3mf).exists()


def test_plug_overmold_recess_cutouts(tmp_path: Path) -> None:
    assert classify_port_connector_kind("USB-C_SMD-TYPE-C-31-M-12", "TYPE-C", "J1") == "usb_c"
    assert classify_port_connector_kind("USB-Micro_SMD", "MICRO-USB", "J1") == "micro_usb"
    assert classify_port_connector_kind("DC-005", "DC5521", "J3") == "dc5521"
    assert classify_port_connector_kind("HDMI-A", "HDMI", "J4") == "hdmi"
    assert classify_port_connector_kind("HDR-TH_4P-P2.54", "SWD", "J2") == "header_254"
    assert classify_port_connector_kind("R0805", "10k", "R1") is None

    dims = compute_overmold_dimensions("usb_c", 10.6, 4.5, extra_clearance_mm=0.5)
    assert dims["width_mm"] == PLUG_OVERMOLD_SPECS["usb_c"].width_mm + 0.5
    assert dims["height_mm"] == PLUG_OVERMOLD_SPECS["usb_c"].height_mm + 0.5
    assert dims["recess_depth_mm"] > 0.0

    dut = build_board_preset("esp32_devkit")
    res = generate_form_enclosure(
        dut,
        tmp_path / "overmold_esp32",
        FormShellParams(style="custom", print_profile="jlc_sla", plug_overmold_recess=True),
    )
    assert res.ok is True
    assert res.total_interference_volume_mm3 == 0.0
    assert len(res.overmold_ports) >= 1
    assert res.overmold_ports[0]["connector_kind"] == "usb_c"
    assert res.overmold_ports[0]["recess_depth_mm"] == 2.2
    for pq in res.parts:
        assert pq.is_watertight is True


def test_named_flat_oriented_3mf_plate(tmp_path: Path) -> None:
    bot = trimesh.creation.box(extents=[40.0, 30.0, 8.0])
    top = trimesh.creation.box(extents=[40.0, 30.0, 6.0])
    top.apply_translation([0.0, 0.0, 12.0])

    out_3mf = tmp_path / "plate.3mf"
    info = export_print_plate_3mf(
        [("bottom_shell", bot, "bottom_shell"), ("top_shell", top, "top_shell")],
        out_3mf,
        gap_mm=10.0,
    )
    assert out_3mf.exists()
    assert len(info["parts"]) == 2
    assert info["parts"][0]["flipped_for_print"] is False
    assert info["parts"][1]["flipped_for_print"] is True
    assert abs(info["parts"][0]["bounds_min_mm"][2]) < 1e-4
    assert abs(info["parts"][1]["bounds_min_mm"][2]) < 1e-4
    # X 方向不重叠且间隔 10mm
    assert info["parts"][1]["bounds_min_mm"][0] >= info["parts"][0]["bounds_max_mm"][0] + 9.9

    with zipfile.ZipFile(out_3mf, "r") as zf:
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= names
        root = ET.fromstring(zf.read("3D/3dmodel.model"))
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    obj_names = [obj.attrib.get("name") for obj in root.findall(".//m:object", ns)]
    assert obj_names == ["bottom_shell", "top_shell"]

    loaded = trimesh.load(str(out_3mf))
    assert loaded is not None


def test_open_source_board_presets_and_bridge_endpoints(tmp_path: Path) -> None:
    presets = list_board_presets()
    assert len(presets) >= 4
    for item in presets:
        dut = build_board_preset(item["id"])
        rep = audit_dut(dut)
        assert rep.error_count == 0, f"{item['id']} audit failed: {rep.findings}"
        assert rep.warning_count == 0, f"{item['id']} unexpected warning: {rep.findings}"

    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/api/demo-presets", timeout=10) as r:
            body = json.loads(r.read().decode("utf-8"))
            assert body["ok"] is True and len(body["presets"]) >= 4

        with urllib.request.urlopen(f"{base}/api/print-profiles", timeout=10) as r:
            body = json.loads(r.read().decode("utf-8"))
            assert body["ok"] is True and len(body["profiles"]) == 4

        with urllib.request.urlopen(f"{base}/api/demo-board?preset=esp32_devkit", timeout=10) as r:
            body = json.loads(r.read().decode("utf-8"))
            assert body["ok"] is True and body["board"]["project_name"] == "ESP32_S3_DevKitC"
            esp_ir = body["dut_ir"]

        try:
            urllib.request.urlopen(f"{base}/api/demo-board?preset=unknown_xyz", timeout=10)
            raise AssertionError("expected 400 for unknown preset")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        req = urllib.request.Request(
            f"{base}/api/gen-form",
            data=json.dumps(
                {
                    "snapshot": esp_ir,
                    "style": "custom",
                    "print_profile": "fdm_04",
                    "plug_overmold_recess": True,
                }
            ).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            gen_body = json.loads(r.read().decode("utf-8"))
            assert gen_body["ok"] is True
            assert gen_body["print_plate_3mf"] and Path(gen_body["print_plate_3mf"]).exists()
            assert gen_body["overmold_ports"]
            vb = gen_body["viewer_bundle"]
            assert vb and isinstance(vb.get("pick_targets"), list) and len(vb["pick_targets"]) >= 4
            designators = {p["designator"] for p in vb["pick_targets"]}
            assert {"J1", "U1"} <= designators
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_multiboard_print_plate_3mf_and_pick_targets(tmp_path: Path) -> None:
    payload = build_demo_multiboard_payload()
    boards = []
    for idx, b in enumerate(payload["boards"]):
        boards.append(
            BoardLayerSpec(
                board_id=b["board_id"],
                label=b["label"],
                role=b["role"],
                mount_target=b["mount_target"],
                dut=b["dut_ir"],
                mate=None if idx == 0 else BoardMateRule.model_validate(b["mate"]),
            )
        )
    assembly = AssemblyIR(assembly_name=payload["assembly_name"], boards=boards)
    res = generate_multiboard_enclosure(
        assembly,
        tmp_path / "mb_s2",
        MultiBoardShellParams(print_profile="fdm_04", auto_fix_standoff=True),
    )
    assert res.ok is True
    assert res.print_plate_3mf is not None and Path(res.print_plate_3mf).exists()
    assert res.print_profile_meta["wall_mm"] >= 2.0

    from jigcraft.bridge.viewer_store import _register_multiboard_viewer_bundle

    vb = _register_multiboard_viewer_bundle(res, assembly=assembly)
    assert vb is not None
    assert isinstance(vb.get("pick_targets"), list) and len(vb["pick_targets"]) >= 4
    assert all("board_id" in t and t["board_id"] for t in vb["pick_targets"])


def test_header_role_detection_auto_cutouts_and_open_frame(tmp_path: Path) -> None:
    from jigcraft.eda.extractor import classify_component_semantic_role, default_keepout_action_for_role

    for fp in ("CONN-TH_B2B-PH-K-S", "PinHeader_1x15_P2.54mm", "FemaleHeader_2x8", "XH-2.54-4P", "排母 2x10"):
        role = classify_component_semantic_role(fp, "", "J2")
        assert role == "header", f"{fp} expected header, got {role}"
        assert default_keepout_action_for_role(role) == "top_cutout"

    ra_role = classify_component_semantic_role("HDR-1x4-RA", "", "J3")
    assert ra_role != "header", f"right-angle header must not default to vertical top_cutout, got {ra_role}"

    dut = build_board_preset("esp32_devkit").model_copy(deep=True)
    for comp in dut.components:
        if "HDR" in comp.footprint.upper() or comp.designator in {"J2", "J3"}:
            comp.semantic_role = "header"
            comp.keepout_action = "top_cutout"

    res_cut = generate_form_enclosure(
        dut,
        tmp_path / "esp_cutout",
        FormShellParams(style="robot", print_profile="fdm_04", header_top_cutouts=True),
    )
    assert res_cut.ok is True
    assert res_cut.total_interference_volume_mm3 == 0.0
    assert len(res_cut.header_cutouts) >= 1
    assert all(p.is_watertight for p in res_cut.parts)

    res_sealed = generate_form_enclosure(
        dut,
        tmp_path / "esp_sealed",
        FormShellParams(style="robot", print_profile="fdm_04", header_top_cutouts=False),
    )
    assert res_sealed.ok is True
    assert res_sealed.total_interference_volume_mm3 == 0.0
    assert res_sealed.header_cutouts == []

    res_open = generate_form_enclosure(
        dut,
        tmp_path / "esp_open_frame",
        FormShellParams(style="open_frame", print_profile="fdm_04"),
    )
    assert res_open.ok is True
    assert res_open.style_or_mesh == "open_frame"
    assert res_open.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in res_open.parts)
    assert res_open.print_plate_3mf and Path(res_open.print_plate_3mf).exists()


def test_slim_fast_mode_skips_redundant_static_assets(tmp_path: Path) -> None:
    from jigcraft.bridge.assets import _collect_artifact_files

    dut = build_board_preset("demo_single")
    out_dir = tmp_path / "slim_fast"
    res = generate_form_enclosure(
        dut,
        out_dir,
        FormShellParams(
            style="custom",
            draft_analysis=False,
            render_preview_png=False,
            render_exploded_png=False,
            optimize_print_orientation=False,
        ),
    )
    assert res.ok is True
    assert res.preview_png is None
    assert res.exploded_view_png is None
    assert res.draft_heatmap_png is None
    for skipped in (
        "form_preview.png",
        "exploded_view.png",
        "draft_heatmap.png",
        "top_shell_printable.stl",
        "bottom_shell_printable.stl",
    ):
        assert not (out_dir / skipped).exists(), f"{skipped} should be skipped in fast mode"
    for required in (
        "print_plate.3mf",
        "bottom_shell.stl",
        "top_shell.stl",
        "assembly.step",
        "mechanical_bom.md",
    ):
        assert (out_dir / required).exists(), f"missing {required}"
    collected_names = {item["name"].lower() for item in _collect_artifact_files(out_dir)}
    assert "outer_master.stl" not in collected_names
    assert "form_result.json" not in collected_names
    assert "print_plate.3mf" in collected_names


