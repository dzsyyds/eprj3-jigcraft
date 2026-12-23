"""U1 (DFAM 自动摆盘)、U2 (空心 Core & Cavity 模具)、U4 (.glb / Y-up / 自动修复非水密网格) 回归测试。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
import trimesh

from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.ir.models import DutIR

ROOT = Path(__file__).resolve().parent.parent
TC02_DIR = ROOT / "examples" / "tc02_esp32_sensor_node"


def _dut_tc02() -> DutIR:
    return DutIR.model_validate_json((TC02_DIR / "dut_ir.json").read_text(encoding="utf-8"))


def test_u1_dfam_flips_top_shell_flat_on_bed(tmp_path: Path) -> None:
    """顶壳在装配坐标系下口朝下、顶面在上方；DFAM 优化应自动倒扣平放以大幅降低悬垂。"""
    res = generate_form_enclosure(_dut_tc02(), tmp_path / "dfam", FormShellParams(style="robot"))
    assert res.ok is True
    assert len(res.dfam_orientations) == 2
    top_dfam = next(d for d in res.dfam_orientations if d["part_name"] == "top_shell")
    assert top_dfam["rotated"] is True
    assert top_dfam["overhang_reduction_pct"] > 50.0
    printable = trimesh.load(top_dfam["printable_stl"], force="mesh")
    assert printable.is_watertight is True
    assert abs(float(printable.bounds[0][2])) < 1e-4


def test_u2_hollow_core_and_cavity_mold_for_top_shell(tmp_path: Path) -> None:
    """空心模具模式 (mold_target=top, mold_mode=hollow) 应生成水密凹模+凸模并通过模腔体积比核验。"""
    res = generate_form_enclosure(
        _dut_tc02(),
        tmp_path / "hollow",
        FormShellParams(style="puck", generate_mold=True, mold_target="top", mold_mode="hollow"),
    )
    assert res.ok is True
    assert res.mold is not None
    assert res.mold.mold_mode == "hollow"
    assert res.mold.mold_bottom_watertight is True
    assert res.mold.mold_top_watertight is True
    checks = {c["name"]: c for c in res.verification["checks"]}
    assert checks["mold.hollow_cast_fidelity"]["passed"] is True
    assert "recommended_draft_deg" in checks["mold.undercut"]["value"]


def test_u4_glb_yup_and_auto_repair_mesh(tmp_path: Path) -> None:
    """支持 Y-up .glb 场景加载；非水密网格默认报红，显式开启 auto_repair_mesh 后自动修复通过。"""
    dut = _dut_tc02()

    # 1) 导出 Y-up .glb 场景
    box = trimesh.creation.icosphere(subdivisions=2, radius=18.0)
    box.apply_transform(trimesh.transformations.rotation_matrix(-math.pi * 0.5, [1.0, 0.0, 0.0]))
    glb_path = tmp_path / "yup_shell.glb"
    trimesh.Scene([box]).export(str(glb_path))

    res_glb = generate_form_enclosure(
        dut,
        tmp_path / "glb_out",
        FormShellParams(mesh_path=str(glb_path), mesh_up_axis="y"),
    )
    assert res_glb.ok is True
    assert res_glb.mode == "custom_mesh"

    # 2) 删掉一个三角面构造非水密 STL：严格模式必须抛错，auto_repair_mesh=True 必须修复并通过
    box2 = trimesh.creation.box(extents=[40.0, 32.0, 16.0])
    broken = trimesh.Trimesh(vertices=box2.vertices, faces=box2.faces[:-1], process=False)
    assert not broken.is_watertight
    broken_stl = tmp_path / "broken.stl"
    broken.export(str(broken_stl))

    with pytest.raises(ValueError, match="非水密"):
        generate_form_enclosure(dut, tmp_path / "broken_strict", FormShellParams(mesh_path=str(broken_stl)))

    res_fixed = generate_form_enclosure(
        dut,
        tmp_path / "broken_repaired",
        FormShellParams(mesh_path=str(broken_stl), auto_repair_mesh=True),
    )
    assert res_fixed.ok is True
    assert any("自动修复" in w for w in res_fixed.warnings)
