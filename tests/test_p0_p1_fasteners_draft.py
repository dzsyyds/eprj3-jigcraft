from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import trimesh
from click.testing import CliRunner

from jigcraft.cad.draft_analysis import analyze_mesh_draft, render_draft_heatmap_png
from jigcraft.cad.form_shell import generate_form_enclosure
from jigcraft.cad.mold_engine import FormShellParams
from jigcraft.cli import main as cli_main
from jigcraft.ir.models import ComponentRecord, DutIR

ROOT = Path(__file__).resolve().parents[1]
TC02_IR = ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"
TC06_GLB = ROOT / "examples" / "tc06_ai_prompt_enclosure" / "raw_ai_shell.glb"


def _tc02_with_oled_and_button() -> DutIR:
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    cx = (dut.outline.bbox_mm[0] + dut.outline.bbox_mm[2]) * 0.5
    cy = (dut.outline.bbox_mm[1] + dut.outline.bbox_mm[3]) * 0.5
    dut.components.append(
        ComponentRecord(
            primitive_id="oled1",
            designator="OLED1",
            name="OLED_0.96_SSD1306",
            footprint="OLED-128x64",
            side="top",
            x_mm=cx,
            y_mm=cy + 4.0,
            height_mm=2.4,
            bbox_mm=(cx - 10.0, cy - 2.0, cx + 10.0, cy + 10.0),
        )
    )
    dut.components.append(
        ComponentRecord(
            primitive_id="sw1",
            designator="SW1",
            name="BOOT_TACT_SWITCH",
            footprint="SW-TACT-4.5x4.5",
            side="top",
            x_mm=cx - 12.0,
            y_mm=cy - 9.0,
            height_mm=2.2,
            bbox_mm=(cx - 14.5, cy - 11.5, cx - 9.5, cy - 6.5),
        )
    )
    return dut


def test_semantic_cutouts_and_vent_grille(tmp_path: Path) -> None:
    dut = _tc02_with_oled_and_button()
    res = generate_form_enclosure(
        dut,
        tmp_path / "sem_robot",
        FormShellParams(
            style="robot",
            semantic_cutouts=True,
            vent_grille=True,
            optimize_print_orientation=False,
        ),
    )
    assert res.ok is True, res.warnings
    assert res.total_interference_volume_mm3 == 0.0
    assert len(res.semantic_features) >= 2
    kinds = {f.kind for f in res.semantic_features}
    assert "display" in kinds and "button" in kinds


@pytest.mark.parametrize("fastener", ["m2_insert", "m3_screw", "snap_fit"])
def test_parametric_fasteners_watertight_zero_interference(
    tmp_path: Path, fastener: str
) -> None:
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    res = generate_form_enclosure(
        dut,
        tmp_path / f"robot_{fastener}",
        FormShellParams(
            style="robot",
            fastener_type=fastener,  # type: ignore[arg-type]
            optimize_print_orientation=False,
            draft_analysis=False,
        ),
    )
    assert res.ok is True, res.warnings
    assert res.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in res.parts)
    assert res.fasteners is not None
    assert res.fasteners.kind == fastener


@pytest.mark.parametrize("fastener", ["m2_insert", "snap_fit"])
def test_ai_mesh_fasteners_watertight_zero_interference(
    tmp_path: Path, fastener: str
) -> None:
    assert TC06_GLB.exists(), f"Missing TC06 GLB: {TC06_GLB}"
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    res = generate_form_enclosure(
        dut,
        tmp_path / f"ai_{fastener}",
        FormShellParams(
            mesh_path=str(TC06_GLB),
            mesh_up_axis="y",
            auto_repair_mesh=True,
            fastener_type=fastener,  # type: ignore[arg-type]
            optimize_print_orientation=False,
            draft_analysis=False,
        ),
    )
    assert res.ok is True, res.warnings
    assert res.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in res.parts)
    assert res.fasteners is not None
    assert res.fasteners.kind == fastener


def test_draft_analysis_frustum_sphere_and_tc06(tmp_path: Path) -> None:
    # 1) Tapered frustum (drafted cone frustum) -> rigid mold safe near bottom parting plane
    frustum = trimesh.creation.cone(radius=20.0, height=18.0, sections=36)
    rep_f = analyze_mesh_draft(frustum, parting_z_mm=0.2, min_draft_deg=2.0)
    assert rep_f.undercut_area_ratio <= 0.02
    assert rep_f.recommended_mold_type == "rigid"

    # 2) Sphere -> extreme off-center parting Z has more undercut than recommended mid Z
    sphere = trimesh.creation.icosphere(subdivisions=3, radius=20.0)
    rep_bad = analyze_mesh_draft(sphere, parting_z_mm=-17.0, min_draft_deg=2.0)
    rep_auto = analyze_mesh_draft(sphere, parting_z_mm=None, min_draft_deg=2.0)
    assert rep_auto.undercut_area_ratio < rep_bad.undercut_area_ratio

    png_path = render_draft_heatmap_png(sphere, rep_auto, tmp_path / "sphere_draft.png")
    assert Path(png_path).exists() and Path(png_path).stat().st_size > 1024

    # 3) Real TC06 robot mesh
    loaded = trimesh.load(str(TC06_GLB), force="mesh")
    loaded.apply_transform(trimesh.transformations.rotation_matrix(np.pi * 0.5, [1.0, 0.0, 0.0]))
    rep_tc06 = analyze_mesh_draft(loaded, parting_z_mm=None, min_draft_deg=2.0)
    assert len(rep_tc06.candidates) == 15
    png_tc06 = render_draft_heatmap_png(loaded, rep_tc06, tmp_path / "tc06_draft.png")
    assert Path(png_tc06).exists() and Path(png_tc06).stat().st_size > 1024


def test_cli_draft_check_and_gen_form_flags(tmp_path: Path) -> None:
    runner = CliRunner()
    draft_out = tmp_path / "cli_draft"
    r1 = runner.invoke(
        cli_main,
        ["draft-check", str(TC06_GLB), "--min-draft-deg", "2.0", "-o", str(draft_out)],
    )
    assert r1.exit_code == 0, r1.output
    assert (draft_out / "draft_report.json").exists()
    assert (draft_out / "draft_heatmap.png").exists()

    form_out = tmp_path / "cli_form_m2"
    r2 = runner.invoke(
        cli_main,
        [
            "gen-form",
            str(TC02_IR),
            "--style",
            "robot",
            "--fastener",
            "m2_insert",
            "--auto-parting-z",
            "--no-optimize-print-orientation",
            "-o",
            str(form_out),
        ],
    )
    assert r2.exit_code == 0, r2.output
    data = json.loads((form_out / "form_result.json").read_text(encoding="utf-8"))
    assert data["ok"] is True
    assert data["fasteners"]["kind"] == "m2_insert"
    assert data["draft_report"] is not None
    assert Path(data["draft_heatmap_png"]).exists()


def test_circular_puck_snap_fit_single_connected_body(tmp_path: Path) -> None:
    """回归测试：正方形板生成圆形 puck + snap_fit 时，卡扣柱必须位于圆环壁内且无漂浮碎片。"""
    import trimesh

    from jigcraft.ir.models import BoardOutline, DutIR

    dut = DutIR(
        project_name="square-puck-test",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)],
            width_mm=40.0,
            height_mm=40.0,
            thickness_mm=1.6,
            bbox_mm=(0.0, 0.0, 40.0, 40.0),
        ),
    )
    res = generate_form_enclosure(
        dut,
        tmp_path / "puck_snap",
        FormShellParams(
            style="puck",
            fastener_type="snap_fit",
            optimize_print_orientation=False,
        ),
    )
    assert res.ok is True, f"warnings={res.warnings}"
    assert res.total_interference_volume_mm3 == 0.0
    bot_m = trimesh.load(res.bottom_shell_stl, force="mesh")
    top_m = trimesh.load(res.top_shell_stl, force="mesh")
    assert len(bot_m.split(only_watertight=False)) == 1
    assert len(top_m.split(only_watertight=False)) == 1


def test_adjacent_buttons_single_connected_body(tmp_path: Path) -> None:
    """回归测试：相邻双按键（纵向/横向）与 3 按键紧簇不得将顶壳切成多个孤立实体。"""
    from jigcraft.ir.models import BoardOutline, DutIR

    def _make_board(name: str, btn_specs: list[tuple[str, float, float]]) -> DutIR:
        comps = [
            ComponentRecord(
                primitive_id=f"btn_{i}",
                designator=des,
                name=f"{des}_TACT_SWITCH",
                footprint="SW-TACT-3x3",
                side="top",
                x_mm=bx,
                y_mm=by,
                height_mm=2.0,
                bbox_mm=(bx - 1.5, by - 1.5, bx + 1.5, by + 1.5),
            )
            for i, (des, bx, by) in enumerate(btn_specs)
        ]
        return DutIR(
            project_name=name,
            source_mode="synthetic",
            outline=BoardOutline(
                points_mm=[(0.0, 0.0), (47.0, 0.0), (47.0, 35.3), (0.0, 35.3)],
                width_mm=47.0,
                height_mm=35.3,
                thickness_mm=1.6,
                bbox_mm=(0.0, 0.0, 47.0, 35.3),
            ),
            components=comps,
        )

    cases = [
        ("bio_vertical_pair", [("RESET", 23.5, 18.669), ("BOOT", 23.5, 14.732)]),
        ("horizontal_pair", [("BTN1", 21.5, 17.65), ("BTN2", 25.4, 17.65)]),
        ("triple_cluster", [("KEY1", 20.0, 17.65), ("KEY2", 23.5, 17.65), ("KEY3", 27.0, 17.65)]),
    ]
    for case_name, specs in cases:
        res = generate_form_enclosure(
            _make_board(case_name, specs),
            tmp_path / case_name,
            FormShellParams(
                style="robot",
                semantic_cutouts=True,
                optimize_print_orientation=False,
                draft_analysis=False,
            ),
        )
        assert res.ok is True, f"{case_name} warnings={res.warnings}"
        assert res.total_interference_volume_mm3 == 0.0
        bot_m = trimesh.load(res.bottom_shell_stl, force="mesh")
        top_m = trimesh.load(res.top_shell_stl, force="mesh")
        assert bot_m.is_watertight and top_m.is_watertight
        assert len(bot_m.split(only_watertight=False)) == 1, case_name
        assert len(top_m.split(only_watertight=False)) == 1, case_name
