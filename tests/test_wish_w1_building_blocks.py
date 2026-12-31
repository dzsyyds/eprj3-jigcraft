"""Slice W1 tests: acrylic faceplate DXF/SVG, sandwich/sloped console, mounts, cable ties, and 3 benchmark boards."""

from __future__ import annotations

from pathlib import Path

import ezdxf

from jigcraft.bridge.assets import _collect_artifact_files
from jigcraft.cad.custom_recipe import CustomShellRecipe, parse_prompt_to_recipe
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.eda.board_presets import build_board_preset, list_board_presets


def _assert_watertight_zero_clash(res) -> None:
    assert res.ok is True, f"shell generation not ok: {res.warnings}"
    assert res.total_interference_volume_mm3 == 0.0, f"interference={res.total_interference_volume_mm3}, clashes={res.clashes}"
    by_name = {p.name: p for p in res.parts}
    assert by_name["bottom_shell"].is_watertight is True
    assert by_name["top_shell"].is_watertight is True
    assert res.print_plate_3mf is not None and Path(res.print_plate_3mf).exists()


def _assert_faceplate_valid(res, *, expect_clear_window: bool = False, expect_circle_cutout: bool = False) -> None:
    assert res.faceplate_dxf is not None and Path(res.faceplate_dxf).exists()
    assert res.faceplate_svg is not None and Path(res.faceplate_svg).exists()
    doc = ezdxf.readfile(res.faceplate_dxf)
    layer_names = set(doc.layers.entries.keys()) | {l.dxf.name for l in doc.layers}
    for lname in ("OUTLINE", "CUTOUT", "WINDOW_CLEAR", "SILKSCREEN_REF"):
        assert lname in layer_names, f"missing DXF layer {lname}"
    msp = doc.modelspace()
    outline_ents = [e for e in msp if e.dxf.layer == "OUTLINE"]
    assert len(outline_ents) >= 1
    if expect_clear_window:
        clear_ents = [e for e in msp if e.dxf.layer == "WINDOW_CLEAR"]
        assert len(clear_ents) >= 1, "expected WINDOW_CLEAR entities"
    if expect_circle_cutout:
        circle_cuts = [e for e in msp if e.dxf.layer == "CUTOUT" and e.dxftype() == "CIRCLE"]
        assert len(circle_cuts) >= 1, "expected circular cutout in DXF"
    svg_text = Path(res.faceplate_svg).read_text(encoding="utf-8")
    assert "<svg" in svg_text and "viewBox=" in svg_text


def test_board_presets_include_three_benchmarks() -> None:
    ids = {item["id"] for item in list_board_presets()}
    assert {"desk_mini_tv", "rotary_macropad", "rm_power_hub"}.issubset(ids)


def test_benchmark_1_desk_mini_tv_sloped_acrylic(tmp_path: Path) -> None:
    dut = build_board_preset("desk_mini_tv")
    params = FormShellParams(
        style="custom",
        custom_recipe=CustomShellRecipe(
            body_shape="sloped_console",
            slope_deg=18.0,
            corner_radius_mm=4.5,
            mount_feature="desk_feet",
            acrylic_faceplate=True,
            top_engrave_text="MINI-TV",
        ),
        acrylic_faceplate=True,
        fastener_type="m3_screw",
        draft_analysis=False,
        render_preview_png=False,
        render_exploded_png=False,
        optimize_print_orientation=False,
    )
    res = generate_form_enclosure(dut, tmp_path / "desk_tv", params)
    _assert_watertight_zero_clash(res)
    _assert_faceplate_valid(res, expect_clear_window=True)
    assert res.faceplate_meta.get("slope_deg") == 18.0
    assert res.faceplate_meta.get("clear_window_count", 0) >= 1


def test_benchmark_2_rotary_macropad_sandwich_magnet(tmp_path: Path) -> None:
    dut = build_board_preset("rotary_macropad")
    params = FormShellParams(
        style="sandwich",
        acrylic_faceplate=True,
        fastener_type="m2_insert",
        draft_analysis=False,
        render_preview_png=False,
        render_exploded_png=False,
        optimize_print_orientation=False,
    )
    res = generate_form_enclosure(dut, tmp_path / "macropad_sandwich", params)
    _assert_watertight_zero_clash(res)
    _assert_faceplate_valid(res, expect_clear_window=True, expect_circle_cutout=True)
    sem_kinds = {sf.kind for sf in res.semantic_features}
    assert {"rotary", "display", "button"}.issubset(sem_kinds)

    # Also validate custom magnet_recess bottom mount with solid floor protection
    params_mag = FormShellParams(
        style="custom",
        custom_recipe=CustomShellRecipe(
            body_shape="rounded_rect",
            mount_feature="magnet_recess",
            acrylic_faceplate=True,
        ),
        fastener_type="m2_insert",
        draft_analysis=False,
        render_preview_png=False,
        render_exploded_png=False,
        optimize_print_orientation=False,
    )
    res_mag = generate_form_enclosure(dut, tmp_path / "macropad_magnet", params_mag)
    _assert_watertight_zero_clash(res_mag)
    assert res_mag.feature_meta.get("mount_feature", {}).get("kind") == "magnet_recess"
    assert len(res_mag.feature_meta["mount_feature"]["locations_mm"]) == 4


def test_benchmark_3_rm_power_hub_mounts_and_ties(tmp_path: Path) -> None:
    dut = build_board_preset("rm_power_hub")
    # 1) 2020 extrusion ears + cable tie anchors
    params_2020 = FormShellParams(
        style="custom",
        custom_recipe=CustomShellRecipe(
            body_shape="rounded_rect",
            mount_feature="extrusion_2020",
            cable_tie_anchors=True,
        ),
        fastener_type="m3_screw",
        draft_analysis=False,
        render_preview_png=False,
        render_exploded_png=False,
        optimize_print_orientation=False,
    )
    res_2020 = generate_form_enclosure(dut, tmp_path / "rm_2020", params_2020)
    _assert_watertight_zero_clash(res_2020)
    port_kinds = {p.connector_kind for p in res_2020.ports}
    assert {"xt60", "xt30", "gh125"}.issubset(port_kinds)
    assert len(res_2020.overmold_ports) >= 4
    assert res_2020.feature_meta.get("mount_feature", {}).get("kind") == "extrusion_2020"
    assert res_2020.feature_meta.get("cable_tie_anchors", {}).get("count", 0) >= 2

    # 2) Carbon tube 16mm clamp
    params_tube = FormShellParams(
        style="custom",
        custom_recipe=CustomShellRecipe(
            body_shape="rounded_rect",
            mount_feature="carbon_tube",
            carbon_tube_dia_mm=16.0,
        ),
        cable_tie_anchors=True,
        fastener_type="m3_screw",
        draft_analysis=False,
        render_preview_png=False,
        render_exploded_png=False,
        optimize_print_orientation=False,
    )
    res_tube = generate_form_enclosure(dut, tmp_path / "rm_tube", params_tube)
    _assert_watertight_zero_clash(res_tube)
    assert res_tube.feature_meta.get("mount_feature", {}).get("kind") == "carbon_tube"
    assert res_tube.feature_meta["mount_feature"]["carbon_tube_dia_mm"] == 16.0


def test_parse_prompt_to_recipe_new_keywords() -> None:
    r1 = parse_prompt_to_recipe("20度斜面桌面小电视，嵌入式亚克力面板，磁吸底座")
    assert r1.recipe.body_shape == "sloped_console"
    assert r1.recipe.slope_deg == 20.0
    assert r1.recipe.acrylic_faceplate is True
    assert r1.recipe.mount_feature == "magnet_recess"

    r2 = parse_prompt_to_recipe("2020铝型材安装耳，接口加扎带防拉脱")
    assert r2.recipe.mount_feature == "extrusion_2020"
    assert r2.recipe.cable_tie_anchors is True

    r3 = parse_prompt_to_recipe("Ø20mm碳管抱箍外壳，带防脱扎带孔")
    assert r3.recipe.mount_feature == "carbon_tube"
    assert r3.recipe.carbon_tube_dia_mm == 20.0
    assert r3.recipe.cable_tie_anchors is True


def test_collect_artifact_files_prioritizes_faceplate(tmp_path: Path) -> None:
    for name in ("print_plate.3mf", "assembly.step", "faceplate.dxf", "faceplate.svg", "bottom_shell.stl", "mechanical_bom.md"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    items = _collect_artifact_files(tmp_path)
    names = [it["name"] for it in items]
    kinds = {it["name"]: it["kind"] for it in items}
    assert kinds["faceplate.dxf"] == "dxf"
    assert names.index("print_plate.3mf") < names.index("assembly.step")
    assert names.index("assembly.step") < names.index("faceplate.dxf")
    assert names.index("faceplate.dxf") < names.index("bottom_shell.stl")
