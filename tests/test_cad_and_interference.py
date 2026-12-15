"""M4 build123d 3D 夹具/外壳、manifold3d 布尔干涉、SolidWorks 导出与 TC-05 回归测试。"""

import json
from pathlib import Path

import ezdxf
import trimesh

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.ir.models import DutIR, ProbePlan

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"


def test_tc01_3d_cad_watertight_zero_interference_and_sw_bundle(tmp_path: Path):
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))
    params = JigParams(margin_mm=8.0, enclosure_mode=True)

    cad_res = export_cad_outputs(dut, plan, tmp_path, params)
    report = check_interference(dut, plan, cad_res, params=params, render_png_path=tmp_path / "preview.png")
    sw = export_solidworks_bundle(dut, plan, cad_res, tmp_path, params)

    assert report.ok is True
    assert report.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in report.parts)
    assert (tmp_path / "tray.step").is_file()
    assert (tmp_path / "lid.step").is_file()
    assert (tmp_path / "assembly.step").is_file()
    assert (tmp_path / "tray.3mf").is_file()
    assert (tmp_path / "lid.3mf").is_file()
    assert (tmp_path / "preview.png").is_file()

    # 校验 3MF 与 DXF / VBA 宏可读性
    m_tray = trimesh.load(str(tmp_path / "tray.3mf"), force="mesh")
    assert len(m_tray.faces) > 0

    dxf_doc = ezdxf.readfile(sw["dxf"])
    for layer in ("BOARD_OUTLINE", "CARRIER_OUTLINE", "MOUNTING_HOLES", "POGO_PROBES", "COMPONENTS"):
        assert layer in dxf_doc.layers

    bas_txt = Path(sw["vba_macro"]).read_text(encoding="utf-8")
    assert "Sub main()" in bas_txt
    assert "jig_assembly_ap214.step" in bas_txt


def test_tc05_missing_3d_and_low_enclosure_catches_j2_clash_then_resolves(tmp_path: Path):
    raw = json.loads((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    # 构造缺 3D 模型与回退高度场景
    for comp in raw["components"]:
        if comp["designator"] == "U1":
            comp["has_3d_model"] = False
            comp["height_source"] = "default_fallback"
            comp["height_mm"] = 2.0

    dut = DutIR.model_validate(raw)
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))

    # 1. 强行指定过低内腔高度 3.0mm -> 必须拦截 J2 (6.0mm) 干涉
    low_params = JigParams(margin_mm=8.0, enclosure_mode=True, enclosure_inner_height_mm=3.0)
    low_dir = tmp_path / "low"
    cad_low = export_cad_outputs(dut, plan, low_dir, low_params)
    rep_low = check_interference(dut, plan, cad_low, params=low_params, render_png_path=low_dir / "preview.png")

    assert rep_low.ok is False
    assert rep_low.total_interference_volume_mm3 > 0.0
    assert any("ESTIMATED_HEIGHT" in w for w in rep_low.warnings)
    j2_clashes = [c for c in rep_low.clashes if c.target_designator == "J2"]
    assert len(j2_clashes) == 1
    assert j2_clashes[0].min_raise_mm >= 3.0

    # 2. 按建议抬高内腔高度后重跑 -> 干涉归零
    raised_h = low_params.enclosure_inner_height_mm + j2_clashes[0].min_raise_mm
    ok_params = JigParams(margin_mm=8.0, enclosure_mode=True, enclosure_inner_height_mm=raised_h)
    ok_dir = tmp_path / "raised"
    cad_ok = export_cad_outputs(dut, plan, ok_dir, ok_params)
    rep_ok = check_interference(dut, plan, cad_ok, params=ok_params)

    assert rep_ok.ok is True
    assert rep_ok.total_interference_volume_mm3 == 0.0
