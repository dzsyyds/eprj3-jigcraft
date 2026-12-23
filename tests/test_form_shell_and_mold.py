"""异形外壳（机器人/掌机/圆饼/任意外部 3D 网格）与两片式翻模模具测试。

包含：功能测试、严格门禁测试、L4 变异测试（故意破坏产物，独立核验必须报错）与确定性测试。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import manifold3d
import pytest
import trimesh

from jigcraft import mcp_server
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.form_verify import verify_form_result
from jigcraft.cad.mold_engine import FormShellResult, manifold_to_trimesh, trimesh_to_manifold
from jigcraft.ir.models import DutIR

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_DIR = ROOT / "examples" / "tc02_esp32_sensor_node"


def _dut(d: Path) -> DutIR:
    return DutIR.model_validate_json((d / "dut_ir.json").read_text(encoding="utf-8"))


def _make_sample_robot_mesh(out_stl: Path) -> Path:
    """用 manifold3d 合成带头盔、圆躯干、双耳、双天线的机器人公仔外部网格。"""
    torso = manifold3d.Manifold.cube([32.0, 26.0, 18.0], center=True)
    head = manifold3d.Manifold.sphere(15.0, 32).scale([1.15, 0.95, 0.85]).translate([0.0, 0.0, 6.0])
    ear_l = manifold3d.Manifold.cylinder(8.0, 4.5, 4.5, 24).rotate([0.0, 90.0, 0.0]).translate([-19.5, 0.0, 4.0])
    ear_r = manifold3d.Manifold.cylinder(8.0, 4.5, 4.5, 24).rotate([0.0, 90.0, 0.0]).translate([11.5, 0.0, 4.0])
    ant_l = manifold3d.Manifold.cylinder(9.0, 1.5, 2.2, 20).translate([-7.0, 0.0, 15.0])
    ant_r = manifold3d.Manifold.cylinder(9.0, 1.5, 2.2, 20).translate([7.0, 0.0, 15.0])
    robot = manifold3d.Manifold.batch_boolean(
        [torso, head, ear_l, ear_r, ant_l, ant_r], manifold3d.OpType.Add
    )
    mesh = manifold_to_trimesh(robot)
    out_stl.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(out_stl))
    return out_stl


def _check(res: FormShellResult | dict, name: str) -> dict:
    data = res.verification if isinstance(res, FormShellResult) else res
    assert data is not None
    for c in data["checks"]:
        if c["name"] == name:
            return c
    raise AssertionError(f"核验项 {name} 不存在: {[c['name'] for c in data['checks']]}")


def _failed_names(report) -> set[str]:
    return {c.name for c in report.checks if not c.passed and c.severity == "error"}


def _box_mesh(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> trimesh.Trimesh:
    b = trimesh.creation.box(extents=[x1 - x0, y1 - y0, z1 - z0])
    b.apply_translation([(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2])
    return b


def _union_into(stl: str, extra: trimesh.Trimesh) -> None:
    base = trimesh_to_manifold(trimesh.load(stl, force="mesh"))
    merged = base + trimesh_to_manifold(extra)
    manifold_to_trimesh(merged).export(stl)


# ---------------------------------------------------------------- fixtures


@pytest.fixture(scope="module")
def puck_tc02(tmp_path_factory: pytest.TempPathFactory):
    out = tmp_path_factory.mktemp("puck_tc02")
    params = FormShellParams(style="puck")
    return _dut(TC02_DIR), params, generate_form_enclosure(_dut(TC02_DIR), out, params)


@pytest.fixture(scope="module")
def robot_tc01(tmp_path_factory: pytest.TempPathFactory):
    out = tmp_path_factory.mktemp("robot_tc01")
    params = FormShellParams(style="robot", generate_mold=True, mold_type="rigid", allow_misaligned_ports=True)
    return _dut(TC01_DIR), params, generate_form_enclosure(_dut(TC01_DIR), out, params)


@pytest.fixture(scope="module")
def mesh_tc01(tmp_path_factory: pytest.TempPathFactory):
    out = tmp_path_factory.mktemp("mesh_tc01")
    stl = _make_sample_robot_mesh(out / "sample_robot.stl")
    params = FormShellParams(mesh_path=str(stl), generate_mold=True, allow_misaligned_ports=True)
    return _dut(TC01_DIR), params, generate_form_enclosure(_dut(TC01_DIR), out / "res", params)


# ---------------------------------------------------------------- 功能 / 严格门禁


def test_misaligned_ports_fail_strict_gate_on_tc01(tmp_path: Path) -> None:
    """TC01 的 J1/SW1 焊盘朝向与板边矛盾：默认必须红灯，且开孔方向已吸附为轴对齐。"""
    res = generate_form_enclosure(_dut(TC01_DIR), tmp_path / "strict", FormShellParams(style="puck"))
    assert res.ok is False
    assert _check(res, "port.J1.orientation")["passed"] is False
    assert _check(res, "port.SW1.orientation")["passed"] is False
    normals = {p.designator: tuple(p.outward_normal) for p in res.ports}
    assert normals["J1"] == (-1.0, 0.0)
    assert normals["SW1"] == (1.0, 0.0)


def test_parametric_robot_shell_and_mold_on_tc01(robot_tc01) -> None:
    _, _, res = robot_tc01
    assert res.ok is True
    assert res.mode == "parametric"
    assert res.total_interference_volume_mm3 == 0.0
    assert res.verification["passed"] is True
    assert _check(res, "mold.undercut")["passed"] is True
    assert all(p.is_watertight for p in res.parts)
    assert Path(res.bottom_shell_step or "").is_file()
    assert Path(res.top_shell_step or "").is_file()
    assert Path(res.assembly_step or "").is_file()
    assert Path(res.preview_png or "").is_file()
    assert {p.designator for p in res.ports} >= {"J1", "SW1"}
    assert {led.designator for led in res.leds} >= {"D1", "D2", "D3"}
    assert res.mold is not None
    assert res.mold.mold_bottom_watertight and res.mold.mold_top_watertight
    assert len(res.mold.registration_keys_mm) == 4
    assert len(res.mold.vent_xys_mm) == 2


def test_parametric_handheld_and_puck_on_tc02_strict(tmp_path: Path) -> None:
    dut = _dut(TC02_DIR)
    for style in ("handheld", "puck"):
        res = generate_form_enclosure(dut, tmp_path / style, FormShellParams(style=style))  # type: ignore[arg-type]
        assert res.ok is True, [c for c in res.verification["checks"] if not c["passed"]]
        assert res.total_interference_volume_mm3 == 0.0
        assert res.verification["passed"] is True
        assert Path(res.preview_png or "").is_file()


def test_custom_mesh_hollow_split_and_mold_on_tc01(mesh_tc01) -> None:
    _, _, res = mesh_tc01
    assert res.ok is True, [c for c in res.verification["checks"] if not c["passed"]]
    assert res.mode == "custom_mesh"
    assert res.scale_factor > 1.0
    assert res.verification["passed"] is True
    assert len(res.alignment_pins_mm) >= 2
    assert res.mold is not None
    assert res.mold.mold_bottom_watertight and res.mold.mold_top_watertight
    assert _check(res, "mold.sprue_vent_path")["passed"] is True


def test_cli_gen_form_and_mcp_tool(tmp_path: Path) -> None:
    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "jigcraft.cli", "gen-form", *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )

    ok = run([str(TC02_DIR / "dut_ir.json"), "--style", "puck", "--mold", "-o", str(tmp_path / "cli_ok")])
    assert ok.returncode == 0, ok.stderr + ok.stdout
    data = json.loads((tmp_path / "cli_ok" / "form_result.json").read_text(encoding="utf-8"))
    assert data["ok"] is True

    bad = run([str(TC01_DIR / "dut_ir.json"), "--style", "puck", "-o", str(tmp_path / "cli_bad")])
    assert bad.returncode == 2, bad.stderr + bad.stdout
    assert "port.J1.orientation" in bad.stdout

    lenient = run(
        [str(TC01_DIR / "dut_ir.json"), "--style", "puck", "--allow-misaligned-ports", "-o", str(tmp_path / "cli_len")]
    )
    assert lenient.returncode == 0, lenient.stderr + lenient.stdout

    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert "generate_form_shell_tool" in {t.name for t in tools}
    mcp_res = mcp_server.generate_form_shell_tool(
        dut_ir_path=str(TC02_DIR / "dut_ir.json"),
        output_dir=str(tmp_path / "mcp_form"),
        style="robot",
        generate_mold=False,
    )
    assert mcp_res["ok"] is True
    assert mcp_res["verification"]["passed"] is True


# ---------------------------------------------------------------- L4 变异测试：故意破坏，必须报红


def _fresh_puck(tmp_path: Path):
    params = FormShellParams(style="puck")
    dut = _dut(TC02_DIR)
    res = generate_form_enclosure(dut, tmp_path, params)
    assert res.ok is True
    return dut, params, res


def test_mutation_solid_collision_must_fail(tmp_path: Path) -> None:
    dut, params, res = _fresh_puck(tmp_path)
    x0, y0, x1, y1 = dut.outline.bbox_mm
    t = float(dut.outline.thickness_mm)
    _union_into(res.top_shell_stl, _box_mesh(x0 + 3, y0 + 3, t, x1 - 3, y1 - 3, t + 1.5))
    failed = _failed_names(verify_form_result(dut, res, params))
    assert "clash.real_bodies" in failed
    assert "clash.min_gap_0.1mm" in failed


def test_mutation_blocked_port_must_fail(tmp_path: Path) -> None:
    dut, params, res = _fresh_puck(tmp_path)
    port = res.ports[0]
    comp = next(c for c in dut.components if c.designator == port.designator)
    bx0, by0, bx1, by1 = comp.bbox_mm
    t = float(dut.outline.thickness_mm)
    h = max(1.0, float(comp.height_mm))
    nx, ny = {"left": (-1, 0), "right": (1, 0), "bottom": (0, -1), "top": (0, 1)}[port.edge]
    if nx:
        fx = bx0 if nx < 0 else bx1
        lo, hi = sorted((fx + nx * 0.2, fx + nx * 2.0))
        plug = _box_mesh(lo, by0 - 1, t - 0.5, hi, by1 + 1, t + h + 0.5)
    else:
        fy = by0 if ny < 0 else by1
        lo, hi = sorted((fy + ny * 0.2, fy + ny * 2.0))
        plug = _box_mesh(bx0 - 1, lo, t - 0.5, bx1 + 1, hi, t + h + 0.5)
    _union_into(res.bottom_shell_stl, plug)
    failed = _failed_names(verify_form_result(dut, res, params))
    assert f"port.{port.designator}.access" in failed


def test_mutation_blocked_led_must_fail(robot_tc01, tmp_path: Path) -> None:
    dut, params, res0 = robot_tc01
    res = generate_form_enclosure(dut, tmp_path, params.model_copy(update={"generate_mold": False}))
    led = next(item for item in res.leds if item.designator == "D1")
    _union_into(
        res.top_shell_stl,
        _box_mesh(led.x_mm - 4, led.y_mm - 4, led.z_top_mm + 0.3, led.x_mm + 4, led.y_mm + 4, led.z_top_mm + 1.2),
    )
    failed = _failed_names(verify_form_result(dut, res, params))
    assert "led.D1.window" in failed


def test_mutation_assembly_trap_must_fail(tmp_path: Path) -> None:
    dut, params, res = _fresh_puck(tmp_path)
    bot = trimesh_to_manifold(trimesh.load(res.bottom_shell_stl, force="mesh"))
    z = res.parting_z_mm
    x0, y0, x1, y1 = dut.outline.bbox_mm
    slab = manifold3d.Manifold.cube([400.0, 400.0, 1.5], center=False).translate([x0 - 200, y0 - 200, z - 1.5])
    lug = bot ^ slab
    _union_into(res.top_shell_stl, manifold_to_trimesh(lug))
    failed = _failed_names(verify_form_result(dut, res, params))
    assert "assembly.top_lift" in failed


def test_mutation_rigid_mold_undercut_must_fail(mesh_tc01) -> None:
    dut, params, res = mesh_tc01
    rigid = params.model_copy(update={"mold_type": "rigid"})
    failed = _failed_names(verify_form_result(dut, res, rigid))
    assert "mold.undercut" in failed
    # 同一结果用软模判定只告警，不阻断
    assert "mold.undercut" not in _failed_names(verify_form_result(dut, res, params))


def test_mutation_remove_wall_makes_wall_check_fail(tmp_path: Path) -> None:
    """把顶壳替换成 0.3mm 薄皮，壁厚门禁必须报红。"""
    dut, params, res = _fresh_puck(tmp_path)
    top = trimesh_to_manifold(trimesh.load(res.top_shell_stl, force="mesh"))
    inner = top.translate([0, 0, 0])
    bmin = top.bounding_box()
    cx, cy = (bmin[0] + bmin[3]) / 2, (bmin[1] + bmin[4]) / 2
    sx = max(0.5, 1.0 - 1.4 / max(1.0, bmin[3] - bmin[0]))
    sy = max(0.5, 1.0 - 1.4 / max(1.0, bmin[4] - bmin[1]))
    shrunk = inner.translate([-cx, -cy, 0]).scale([sx, sy, 1.0]).translate([cx, cy, 0])
    thin = top - shrunk  # 仅保留外层薄皮
    manifold_to_trimesh(thin).export(res.top_shell_stl)
    assert not verify_form_result(dut, res, params).passed


# ---------------------------------------------------------------- 确定性


def test_determinism_on_tc02(tmp_path: Path) -> None:
    dut = _dut(TC02_DIR)
    a = generate_form_enclosure(dut, tmp_path / "a", FormShellParams(style="puck"))
    b = generate_form_enclosure(dut, tmp_path / "b", FormShellParams(style="puck"))
    assert a.outer_extents_mm == b.outer_extents_mm
    assert [(p.volume_mm3, p.triangle_count) for p in a.parts] == [(p.volume_mm3, p.triangle_count) for p in b.parts]
    assert [p.model_dump() for p in a.ports] == [p.model_dump() for p in b.ports]
    assert a.verification["passed"] == b.verification["passed"]


def test_step_and_3mf_ocp_roundtrip(puck_tc02, robot_tc01) -> None:
    """使用独立 OpenCascade (OCP) 内核校验导出的 STEP 与 3MF 几何合法性。"""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    for _, _, res in (puck_tc02, robot_tc01):
        out_dir = Path(res.bottom_shell_step).parent
        for stem, expected_solids in (("bottom_shell", 1), ("top_shell", 1), ("assembly", 2)):
            step_path = out_dir / f"{stem}.step"
            stl_path = out_dir / f"{stem}.stl"
            reader = STEPControl_Reader()
            assert int(reader.ReadFile(str(step_path))) == 1
            reader.TransferRoots()
            shp = reader.OneShape()
            assert BRepCheck_Analyzer(shp).IsValid() is True

            ex = TopExp_Explorer(shp, TopAbs_SOLID)
            solids = 0
            while ex.More():
                solids += 1
                ex.Next()
            assert solids == expected_solids

            props = GProp_GProps()
            BRepGProp.VolumeProperties_s(shp, props)
            step_vol = float(props.Mass())
            stl_vol = float(trimesh.load(str(stl_path), force="mesh").volume)
            assert step_vol > 0.0
            assert abs(step_vol - stl_vol) / max(stl_vol, 1e-9) < 0.01

        for stem in ("bottom_shell", "top_shell"):
            scene = trimesh.load(str(out_dir / f"{stem}.3mf"))
            geoms = list(scene.geometry.values()) if hasattr(scene, "geometry") else [scene]
            assert geoms and all(g.is_watertight for g in geoms)
