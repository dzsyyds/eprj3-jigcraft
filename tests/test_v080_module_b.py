"""v0.8.0 Module B 回归测试：复杂板框/镂空/圆弧、双面语义避让、5项产线结构特征、爆炸图/BOM、manifold3d 引擎。"""

from __future__ import annotations

import json
import math
from pathlib import Path

import trimesh

from jigcraft.ai.mesh_providers import MeshGenerationRequest, run_ai_prompt_to_enclosure
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.eda.extractor import _arc_points_mm, extract_from_snapshot_json
from jigcraft.ir.models import BoardOutline, ComponentRecord, DutIR, MountingHole


def test_complex_outline_cutouts_arcs_dualside_and_semantic_keepout(tmp_path: Path) -> None:
    # 1. 圆弧弦高误差 <= 0.1 mm 验证 (半径 R=20mm, 90°)
    pts = _arc_points_mm(20.0, 0.0, 0.0, 20.0, 90.0)
    assert len(pts) >= 9
    for i in range(len(pts) - 1):
        mx = (pts[i][0] + pts[i + 1][0]) * 0.5
        my = (pts[i][1] + pts[i + 1][1]) * 0.5
        # 圆心约为 (0, 0)
        d = math.hypot(mx, my)
        assert abs(20.0 - d) <= 0.12

    # 2. snapshot 提取 cutouts_mm 验证
    snap = {
        "projectName": "CutoutBoard",
        "thickness_mm": 1.6,
        "outlines": [
            ["R", 0, 2000, 2400, 2000, 0, 0],
            ["R", 800, 1200, 600, 400, 0, 0],
        ],
        "components": [],
        "pads": [],
        "vias": [],
    }
    snap_p = tmp_path / "cutout.json"
    snap_p.write_text(json.dumps(snap), encoding="utf-8")
    dut_ext = extract_from_snapshot_json(snap_p)
    assert len(dut_ext.outline.cutouts_mm) == 1

    # 3. L 型带镂空双面 + 语义避让器件 (side_slot FPC / top_cutout Header / no_snap Shield / LED)
    l_pts = [(0.0, 0.0), (50.0, 0.0), (50.0, 24.0), (30.0, 24.0), (30.0, 42.0), (0.0, 42.0)]
    hole = [(10.0, 10.0), (10.0, 18.0), (18.0, 18.0), (18.0, 10.0)]
    dut = DutIR(
        project_name="LShapeComplex",
        source_mode="synthetic",
        outline=BoardOutline(points_mm=l_pts, cutouts_mm=[hole], bbox_mm=(0.0, 0.0, 50.0, 42.0), width_mm=50.0, height_mm=42.0, thickness_mm=1.6),
        mounting_holes=[
            MountingHole(id="MH1", x_mm=4.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="MH2", x_mm=46.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="MH3", x_mm=26.0, y_mm=38.0, diameter_mm=3.2),
            MountingHole(id="MH4", x_mm=4.0, y_mm=38.0, diameter_mm=3.2),
        ],
        components=[
            ComponentRecord(primitive_id="b1", designator="CB1", footprint="ELEC", side="bottom", x_mm=25.0, y_mm=12.0, bbox_mm=(21.0, 8.0, 29.0, 16.0), height_mm=3.5),
            ComponentRecord(primitive_id="f1", designator="FPC1", footprint="FPC-10P", side="top", x_mm=47.0, y_mm=12.0, bbox_mm=(44.0, 8.0, 50.0, 16.0), height_mm=2.2, semantic_role="fpc", keepout_action="side_slot"),
            ComponentRecord(primitive_id="h1", designator="J1", footprint="HDR-1X4", side="top", x_mm=14.0, y_mm=30.0, bbox_mm=(10.0, 28.0, 18.0, 32.0), height_mm=6.5, semantic_role="header", keepout_action="top_cutout"),
            ComponentRecord(primitive_id="s1", designator="U2", footprint="ESP32-WROOM", side="top", x_mm=25.0, y_mm=20.0, bbox_mm=(20.0, 16.0, 30.0, 24.0), height_mm=3.3, semantic_role="shield", keepout_action="no_snap"),
            ComponentRecord(primitive_id="l1", designator="LED1", footprint="LED-0603", side="top", x_mm=8.0, y_mm=24.0, bbox_mm=(7.0, 23.0, 9.0, 25.0), height_mm=1.0, semantic_role="led"),
        ],
    )
    res = generate_form_enclosure(
        dut,
        tmp_path / "lshape_out",
        FormShellParams(fastener_type="snap_fit", draft_analysis=False, optimize_print_orientation=False),
    )
    assert res.total_interference_volume_mm3 == 0.0
    assert Path(res.bottom_shell_stl).exists()
    assert Path(res.top_shell_stl).exists()
    assert trimesh.load(res.bottom_shell_stl, force="mesh").is_watertight
    assert trimesh.load(res.top_shell_stl, force="mesh").is_watertight


def test_production_shell_features_exploded_view_and_bom(tmp_path: Path) -> None:
    dut = DutIR(
        project_name="=ProdFeatures",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (54.0, 0.0), (54.0, 40.0), (0.0, 40.0)],
            bbox_mm=(0.0, 0.0, 54.0, 40.0),
            width_mm=54.0,
            height_mm=40.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[
            MountingHole(id="MH1", x_mm=4.0, y_mm=4.0, diameter_mm=3.0),
            MountingHole(id="MH2", x_mm=50.0, y_mm=4.0, diameter_mm=3.0),
            MountingHole(id="MH3", x_mm=50.0, y_mm=36.0, diameter_mm=3.0),
            MountingHole(id="MH4", x_mm=4.0, y_mm=36.0, diameter_mm=3.0),
        ],
        components=[
            ComponentRecord(primitive_id="u1", designator="U1", footprint="STM32-QFP", side="top", x_mm=27.0, y_mm=20.0, bbox_mm=(22.0, 15.0, 32.0, 25.0), height_mm=1.6, semantic_role="power"),
            ComponentRecord(primitive_id="l1", designator="LED1", footprint="LED-0805", side="top", x_mm=12.0, y_mm=30.0, bbox_mm=(11.0, 29.0, 13.0, 31.0), height_mm=1.1, semantic_role="led"),
        ],
    )
    params = FormShellParams(
        fastener_type="m2_insert",
        vent_grille_pro=True,
        vent_pattern="louver",
        led_light_tubes=True,
        top_engrave_text="JIG",
        battery_door=True,
        oring_seal_groove=True,
        oring_cs_mm=1.5,
        oring_compression_pct=20.0,
        draft_analysis=False,
        optimize_print_orientation=False,
    )
    res = generate_form_enclosure(dut, tmp_path / "prod_out", params)
    assert res.total_interference_volume_mm3 == 0.0
    assert res.battery_door_stl and Path(res.battery_door_stl).exists()
    assert res.exploded_view_png and Path(res.exploded_view_png).exists()
    assert res.mechanical_bom_md and Path(res.mechanical_bom_md).exists()
    assert res.mechanical_bom_csv and Path(res.mechanical_bom_csv).exists()

    oring = res.feature_meta.get("oring") or {}
    assert oring.get("enabled") is True
    assert abs(float(oring["groove_depth_mm"]) - 1.2) < 0.02
    assert 1.95 <= float(oring["groove_width_mm"]) <= 2.05
    assert 0.65 <= float(oring["fill_ratio"]) <= 0.85
    assert trimesh.load(res.bottom_shell_stl, force="mesh").is_watertight
    assert trimesh.load(res.top_shell_stl, force="mesh").is_watertight


def test_ai_shell_manifold3d_fast_path(tmp_path: Path) -> None:
    dut = DutIR(
        project_name="AiFastBoard",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)],
            bbox_mm=(0.0, 0.0, 40.0, 30.0),
            width_mm=40.0,
            height_mm=30.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[],
        components=[
            ComponentRecord(primitive_id="u1", designator="U1", footprint="QFN-16", side="top", x_mm=20.0, y_mm=15.0, bbox_mm=(17.0, 12.0, 23.0, 18.0), height_mm=1.0),
        ],
    )
    req = MeshGenerationRequest(provider="replay", prompt="圆润小盒", export_step=False)
    res = run_ai_prompt_to_enclosure(
        dut,
        tmp_path / "ai_fast",
        req,
        FormShellParams(auto_repair_mesh=True, draft_analysis=False, optimize_print_orientation=False),
    )
    assert res.form_result.boolean_engine == "manifold3d"
    assert Path(res.form_result.bottom_shell_stl).exists()
    assert Path(res.form_result.top_shell_stl).exists()
    assert Path(res.form_result.exploded_view_png).exists()
