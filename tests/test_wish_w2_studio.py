"""Slice W2 tests: Wish Studio offline Grill-Me engine, incremental patch, component overrides, and /api/wish/* routes."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from jigcraft.bridge_server import create_bridge_server
from jigcraft.cad.form_shell import generate_form_enclosure
from jigcraft.cad.wish_studio import (
    apply_wish_patch,
    build_grill_questions,
    compile_wish_to_form_params,
    create_initial_state,
    list_style_gallery,
)
from jigcraft.eda.board_presets import build_board_preset


def _post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def test_gallery_smart_ranking_for_three_benchmarks() -> None:
    g_tv = list_style_gallery(build_board_preset("desk_mini_tv"))
    assert len(g_tv) == 6
    assert g_tv[0]["id"] == "desk_console" and g_tv[0]["recommended"] is True

    g_mp = list_style_gallery(build_board_preset("rotary_macropad"))
    assert g_mp[0]["id"] == "geek_sandwich" and g_mp[0]["recommended"] is True

    g_rm = list_style_gallery(build_board_preset("rm_power_hub"))
    assert g_rm[0]["id"] == "rm_armor" and g_rm[0]["recommended"] is True


def test_grill_questions_basic_and_deep_mode() -> None:
    dut = build_board_preset("rm_power_hub")
    state = create_initial_state("rm_armor", dut)
    qs_basic, detected = build_grill_questions(dut, state, deep_mode=False)
    assert len(qs_basic) == 4
    assert any(c["designator"] == "H1" and c["current_action"] == "top_cutout" for c in detected)

    qs_deep, _ = build_grill_questions(dut, state, deep_mode=True)
    assert len(qs_deep) == 7
    assert any(q["id"] == "q_faceplate_finish" for q in qs_deep)


def test_incremental_patch_preserves_prior_choices() -> None:
    dut = build_board_preset("desk_mini_tv")
    s0 = create_initial_state("desk_console", dut)
    assert s0.acrylic_faceplate is True
    assert s0.recipe.body_shape == "sloped_console"

    # Round 1: quick capsule rounder
    s1, c1 = apply_wish_patch(s0, capsule_id="rounder")
    assert c1
    assert s1.recipe.corner_radius_mm > s0.recipe.corner_radius_mm
    assert s1.acrylic_faceplate is True
    assert s1.recipe.body_shape == "sloped_console"

    # Round 2: natural language adds magnet_recess and stronger wall, keeps radius & faceplate
    s2, c2 = apply_wish_patch(s1, prompt="底面加磁吸，外壳再加厚防摔")
    assert c2
    assert s2.recipe.mount_feature == "magnet_recess"
    assert s2.wall_thickness_mm > s1.wall_thickness_mm
    assert s2.recipe.corner_radius_mm == s1.recipe.corner_radius_mm
    assert s2.acrylic_faceplate is True

    # Round 3: component action override
    s3, c3 = apply_wish_patch(
        s2,
        component_action={"designator": "BTN1", "action": "ignore"},
    )
    assert c3
    assert s3.component_actions["BTN1"]["action"] == "ignore"


def test_component_semantic_override_end_to_end(tmp_path: Path) -> None:
    dut = build_board_preset("demo_single")
    s0 = create_initial_state("home_minimal", dut)
    s1, _ = apply_wish_patch(
        s0,
        component_action={"designator": "C1", "action": "top_cutout", "height_mm": 7.5},
    )
    s2, _ = apply_wish_patch(
        s1,
        component_action={"designator": "D1", "action": "ignore"},
    )
    params, patched_dut, guide = compile_wish_to_form_params(s2, dut)
    assert "bullets" in guide and len(guide["bullets"]) >= 2
    c1 = next(c for c in patched_dut.components if c.designator == "C1")
    d1 = next(c for c in patched_dut.components if c.designator == "D1")
    assert c1.height_mm == 7.5 and c1.keepout_action == "top_cutout"
    assert d1.semantic_override == "ignore"

    res = generate_form_enclosure(patched_dut, tmp_path / "override_out", params)
    assert res.ok is True
    assert res.total_interference_volume_mm3 == 0.0
    assert any(h["designator"] == "C1" for h in res.header_cutouts)


def test_wish_bridge_endpoints_end_to_end(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1) Gallery without snapshot
        g_plain = _post_json(f"{base}/api/wish/gallery", {})
        assert g_plain["ok"] is True and len(g_plain["gallery"]) == 6

        # 2) desk_mini_tv full flow: gallery -> grill -> patch -> generate
        tv_snap = build_board_preset("desk_mini_tv").model_dump()
        g_tv = _post_json(f"{base}/api/wish/gallery", {"snapshot": tv_snap})
        assert g_tv["ok"] is True and g_tv["gallery"][0]["id"] == "desk_console"

        gr = _post_json(f"{base}/api/wish/grill", {"snapshot": tv_snap, "style_id": "desk_console", "deep_mode": True})
        assert gr["ok"] is True and len(gr["questions"]) == 7

        pt = _post_json(
            f"{base}/api/wish/patch",
            {"snapshot": tv_snap, "state": gr["state"], "capsule_id": "rounder", "prompt": "加磁吸底"},
        )
        assert pt["ok"] is True and pt["state"]["recipe"]["mount_feature"] == "magnet_recess"

        gen_tv = _post_json(
            f"{base}/api/wish/generate",
            {"snapshot": tv_snap, "state": pt["state"]},
        )
        assert gen_tv["ok"] is True
        assert gen_tv["interference_mm3"] == 0.0
        assert gen_tv["faceplate_dxf"] and Path(gen_tv["faceplate_dxf"]).exists()
        assert gen_tv["print_guide"]["bullets"]

        # 3) rm_power_hub generate with 2020 + cable ties
        rm_snap = build_board_preset("rm_power_hub").model_dump()
        gen_rm = _post_json(
            f"{base}/api/wish/generate",
            {"snapshot": rm_snap, "style_id": "rm_armor"},
        )
        assert gen_rm["ok"] is True
        assert gen_rm["interference_mm3"] == 0.0
        assert gen_rm["feature_meta"].get("mount_feature", {}).get("kind") == "extrusion_2020"
        assert gen_rm["feature_meta"].get("cable_tie_anchors", {}).get("count", 0) >= 2
    finally:
        srv.shutdown()
        srv.server_close()
