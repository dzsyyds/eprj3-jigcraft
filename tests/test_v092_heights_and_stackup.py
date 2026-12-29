"""v0.9.2 元器件真实层高（A + B + C）全场景验证测试。

覆盖常见真实器件与场景：
- Module A：LCSC otherProperty（C15850 0805、C131337 PH2.0 直插+背面焊脚、C124375 2.54 排针、C165948 Type-C 卧贴）、
  参数化封装尺寸（IND-SMD_L6.0-W6.0-H4.5、CAP-AE_D8.0-H10.5、SW-TH_6x6x7.5、弯针 vs 直针）、
  无 3D 通孔器件自动补 1.8mm 背面焊脚余量、嘉立创EDA V4 ZIP 包 OBJ 自动解压与 Z 基准双面净高。
- Module B：本地持久化 height_catalog.json（通过 JIGCRAFT_HEIGHT_CATALOG 隔离），
  /api/component-overrides 自动写入记忆库并在全新手工板上命中，以及 audit_dut height_summary 统计。
- Module C：多板叠层检出上板 Top 面通孔件背面焊脚干涉、公差栈计算、
  2.54mm 排针+排母 (11mm) 板间互联定高约束校核（兼容锁定 & 冲突报错）及瓶颈摘要。
"""

from __future__ import annotations

import base64
import io
import json
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest

from jigcraft.bridge_server import BRIDGE_VERSION, create_bridge_server
from jigcraft.cad.multiboard import check_stackup_clearance
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.extractor import (
    _build_dut_ir_from_raw,
    apply_obj_3d_heights,
    estimate_package_height_mm,
    extract_obj_text_from_payload,
)
from jigcraft.eda.height_catalog import apply_height_catalog, upsert_catalog_entries
from jigcraft.ir.models import (
    AssemblyIR,
    BoardLayerSpec,
    BoardMateRule,
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
)


def _rect_outline_mil(w_mm: float = 50.0, h_mm: float = 35.0) -> list[Any]:
    s = 1.0 / 0.0254
    return [["R", 0.0, h_mm * s, w_mm * s, h_mm * s, 0.0, 0.0]]


def test_module_a_lcsc_properties_and_package_dims() -> None:
    raw = {
        "projectName": "RealPartsProbe",
        "outlines": _rect_outline_mil(60.0, 40.0),
        "pads": [
            # J2 (PH2.0) THT plated pad: 0.8mm hole = 31.5 mil
            {
                "primitiveId": "p_j2_1",
                "componentId": "comp_j2",
                "designator": "J2",
                "padNumber": "1",
                "net": "VIN",
                "layer": 11,
                "x": 400.0,
                "y": 400.0,
                "rotation": 0.0,
                "pad": ["ELLIPSE", 55.0, 55.0],
                "hole": ["ROUND", 31.5],
                "metallization": True,
                "padType": 0,
            },
            # SW1 (manual THT switch without otherProperty)
            {
                "primitiveId": "p_sw_1",
                "componentId": "comp_sw",
                "designator": "SW1",
                "padNumber": "1",
                "net": "KEY",
                "layer": 11,
                "x": 1200.0,
                "y": 400.0,
                "rotation": 0.0,
                "pad": ["ELLIPSE", 60.0, 60.0],
                "hole": ["ROUND", 39.37],
                "metallization": True,
                "padType": 0,
            },
        ],
        "vias": [],
        "components": [
            {
                "primitiveId": "comp_c1",
                "designator": "C1",
                "name": "10uF",
                "footprint": "C0805",
                "layer": 1,
                "x": 300.0,
                "y": 800.0,
                "supplierId": "C15850",
                "model3D": True,
                "model3DTitle": "C0805_L2.0-W1.3-H1.3",
                "otherProperty": {"3D Model Title": "C0805_L2.0-W1.3-H1.3"},
            },
            {
                "primitiveId": "comp_j2",
                "designator": "J2",
                "name": "B2B-PH-K-S",
                "footprint": "CONN-TH_B2B-PH-K-S",
                "layer": 1,
                "x": 400.0,
                "y": 400.0,
                "supplierId": "C131337",
                "model3D": True,
                "otherProperty": {
                    "Z-Height of the Board": "6mm",
                    "3D Model Transform": "232.283,177.204,0,0,0,0,0,22.244,-133.858",
                    "Mounting Type": "直插",
                },
            },
            {
                "primitiveId": "comp_h1",
                "designator": "H1",
                "name": "B-2100S02P-A110",
                "footprint": "HDR-TH_2P-P2.54-V-M-1",
                "layer": 1,
                "x": 800.0,
                "y": 800.0,
                "supplierId": "C124375",
                "model3D": True,
                "otherProperty": {
                    "Length of Mating Pin": "6mm",
                    "Insulation Height": "2.54mm",
                    "Length of End Connection Pin": "3mm",
                    "Mounting Type": "直插",
                },
            },
            {
                "primitiveId": "comp_j1",
                "designator": "J1",
                "name": "TYPE-C-31-M-12",
                "footprint": "USB-C_SMD-TYPE-C-31-M-12_1",
                "layer": 1,
                "x": 200.0,
                "y": 600.0,
                "supplierId": "C165948",
                "model3D": True,
                "otherProperty": {
                    "Mounting Type": "卧贴",
                    "3D Model Transform": "351.9678,311.023,0,180,0,0,0,-43.307,-33.465",
                },
            },
            {
                "primitiveId": "comp_l1",
                "designator": "L1",
                "name": "4.7uH",
                "footprint": "IND-SMD_L6.0-W6.0-H4.5",
                "layer": 1,
                "x": 1000.0,
                "y": 800.0,
                "model3D": False,
            },
            {
                "primitiveId": "comp_sw",
                "designator": "SW1",
                "name": "TACT",
                "footprint": "SW-TH_6x6x7.5",
                "layer": 1,
                "x": 1200.0,
                "y": 400.0,
                "model3D": False,
            },
            {
                "primitiveId": "comp_ra",
                "designator": "H2",
                "name": "Header RA",
                "footprint": "HDR-TH_4P-P2.54-RA",
                "layer": 1,
                "x": 1400.0,
                "y": 400.0,
                "model3D": False,
            },
            {
                "primitiveId": "comp_u_unk",
                "designator": "U9",
                "name": "CustomMod",
                "footprint": "MY_CUSTOM_FOO",
                "layer": 1,
                "x": 1600.0,
                "y": 800.0,
                "model3D": False,
            },
        ],
    }
    dut = _build_dut_ir_from_raw(raw, source_mode="eda_extension")
    by_des = {c.designator: c for c in dut.components}

    assert by_des["C1"].height_mm == pytest.approx(1.3, abs=0.01)
    assert by_des["C1"].height_source == "model_title"

    assert by_des["J2"].height_mm == pytest.approx(6.0, abs=0.01)
    assert by_des["J2"].height_source == "lcsc_property"
    assert by_des["J2"].through_protrusion_mm == pytest.approx(1.8, abs=0.05)
    assert by_des["J2"].through_protrusion_source == "transform_z"

    assert by_des["H1"].height_mm == pytest.approx(8.54, abs=0.01)
    assert by_des["H1"].height_source == "lcsc_property"
    assert by_des["H1"].through_protrusion_mm == pytest.approx(1.4, abs=0.05)
    assert by_des["H1"].through_protrusion_source == "lcsc_property"

    # SMD 卧贴 Type-C 不应误报为 THT 穿板焊脚
    assert by_des["J1"].through_protrusion_mm == 0.0

    # 参数化封装尺寸解析
    assert by_des["L1"].height_mm == pytest.approx(4.5, abs=0.01)
    assert by_des["L1"].height_source == "package_dim"
    assert by_des["SW1"].height_mm == pytest.approx(7.5, abs=0.01)
    assert by_des["SW1"].height_source == "package_dim"
    assert by_des["SW1"].through_protrusion_mm == pytest.approx(1.8, abs=0.05)
    assert by_des["SW1"].through_protrusion_source == "tht_default"

    # 弯针 vs 直针
    assert by_des["H2"].height_mm == pytest.approx(3.5, abs=0.01)
    h_cap, src_cap = estimate_package_height_mm("CAP-AE_D8.0-H10.5")
    assert h_cap == pytest.approx(10.5, abs=0.01)
    assert src_cap == "package_dim"

    # 审计汇总检查
    rep = audit_dut(dut)
    assert rep.height_summary["total"] == 8
    assert rep.height_summary["catalog_or_lcsc"] == 3  # C1, J2, H1
    assert rep.height_summary["fallback"] == 1  # U9
    assert rep.height_summary["tht_protrusion_count"] == 3  # J2, H1, SW1


def test_module_a_v4_zip_obj_extraction_with_board_z_reference() -> None:
    """验证嘉立创EDA V4 ZIP 包装的 OBJ 能自动解压并按 PCB 板体 Z 区间计算正反净高。"""
    obj_text = "\n".join(
        [
            "o Board",
            "v 0 0 0",
            "v 50 0 0",
            "v 50 35 1.6",
            "v 0 35 1.6",
            "o J2_PH20",
            "v 10 10 -1.9",
            "v 16 10 -1.9",
            "v 16 15 7.6",
            "v 10 15 7.6",
        ]
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("probe_3d.mtl", "newmtl default\n")
        zf.writestr("probe_3d.obj", obj_text)
    zip_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    extracted = extract_obj_text_from_payload(obj_zip_b64=zip_b64)
    assert "o J2_PH20" in extracted

    dut = DutIR(
        project_name="ZipObjTest",
        source_mode="eda_extension",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (50.0, 0.0), (50.0, 35.0), (0.0, 35.0)],
            bbox_mm=(0.0, 0.0, 50.0, 35.0),
            width_mm=50.0,
            height_mm=35.0,
            thickness_mm=1.6,
        ),
        components=[
            ComponentRecord(
                primitive_id="c_j2",
                designator="J2",
                footprint="PH2.0",
                side="top",
                x_mm=13.0,
                y_mm=12.5,
                bbox_mm=(10.0, 10.0, 16.0, 15.0),
                height_mm=2.0,
                height_source="default_fallback",
            )
        ],
    )
    res = apply_obj_3d_heights(dut, extracted)
    assert res["matched"] == 1
    assert dut.components[0].height_source == "model_3d"
    assert dut.components[0].height_mm == pytest.approx(6.0, abs=0.05)  # 7.6 - 1.6
    assert dut.components[0].through_protrusion_mm == pytest.approx(1.9, abs=0.05)  # 0 - (-1.9)
    assert dut.components[0].through_protrusion_source == "model_3d"


def test_module_b_persistent_height_catalog_and_bridge_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cat_file = tmp_path / "height_catalog.json"
    monkeypatch.setenv("JIGCRAFT_HEIGHT_CATALOG", str(cat_file))

    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # 1) 通过 /api/component-overrides 写入本地器件库
        req = urllib.request.Request(
            f"{base}/api/component-overrides",
            data=json.dumps(
                {
                    "project": "OldBoard",
                    "save_to_catalog": True,
                    "overrides": [
                        {
                            "designator": "U1",
                            "supplier_id": "C999888",
                            "footprint": "MY_CUSTOM_MODULE",
                            "height_mm": 11.2,
                            "through_protrusion_mm": 2.1,
                            "keepout_action": "top_cutout",
                        }
                    ],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-JigCraft-Ext-Version": BRIDGE_VERSION},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            saved = json.loads(resp.read().decode("utf-8"))
        assert saved["ok"] is True
        assert saved["catalog_updated"] == 2
        assert cat_file.is_file()

        # 2) 全新工程不传 overrides，自动通过 /api/audit 命中本地记忆库
        new_snap = {
            "projectName": "BrandNewManualBoard",
            "outlines": _rect_outline_mil(50.0, 35.0),
            "pads": [],
            "vias": [],
            "components": [
                {
                    "primitiveId": "c1",
                    "designator": "M1",
                    "footprint": "MY_CUSTOM_MODULE",
                    "layer": 1,
                    "x": 500.0,
                    "y": 500.0,
                    "model3D": False,
                }
            ],
        }
        req2 = urllib.request.Request(
            f"{base}/api/audit",
            data=json.dumps({"snapshot": new_snap}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-JigCraft-Ext-Version": BRIDGE_VERSION},
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=10) as resp:
            audit_res = json.loads(resp.read().decode("utf-8"))
        assert audit_res["height_summary"]["catalog_or_lcsc"] == 1
        assert audit_res["height_summary"]["fallback"] == 0

        # 3) 直接调用 apply_height_catalog 验证 supplier_id 与 footprint 命中
        dut_direct = _build_dut_ir_from_raw(new_snap, source_mode="synthetic")
        assert apply_height_catalog(dut_direct) == 1
        assert dut_direct.components[0].height_mm == pytest.approx(11.2, abs=0.01)
        assert dut_direct.components[0].through_protrusion_mm == pytest.approx(2.1, abs=0.01)
        assert dut_direct.components[0].height_source == "catalog"
        assert dut_direct.components[0].keepout_action == "top_cutout"

        # 4) GET /api/height-catalog 与 upsert_catalog_entries 校验忽略 16 位 UUID
        upsert_catalog_entries([{"footprint": "43b4a4d25328cbe9", "height_mm": 5.0}])
        req3 = urllib.request.Request(
            f"{base}/api/height-catalog",
            headers={"X-JigCraft-Ext-Version": BRIDGE_VERSION},
        )
        with urllib.request.urlopen(req3, timeout=10) as resp:
            cat_body = json.loads(resp.read().decode("utf-8"))
        assert cat_body["ok"] is True
        assert "MY_CUSTOM_MODULE" in cat_body["by_footprint"]
        assert "43B4A4D25328CBE9" not in cat_body["by_footprint"]
    finally:
        srv.shutdown()
        srv.job_manager.shutdown()
        srv.server_close()


def test_module_c_multiboard_tht_protrusion_and_interconnect_lock() -> None:
    """验证多板叠层同时检查上板 Top 面通孔背面焊脚干涉、公差栈与 2.54 排针排母 11mm 定高约束。"""
    holes = [("H1", 4.0, 4.0, 3.2), ("H2", 56.0, 4.0, 3.2), ("H3", 56.0, 36.0, 3.2), ("H4", 4.0, 36.0, 3.2)]
    main = DutIR(
        project_name="Main",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (60.0, 0.0), (60.0, 40.0), (0.0, 40.0)],
            bbox_mm=(0.0, 0.0, 60.0, 40.0),
            width_mm=60.0,
            height_mm=40.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[MountingHole(id=hid, x_mm=hx, y_mm=hy, diameter_mm=hd) for hid, hx, hy, hd in holes],
        components=[
            ComponentRecord(
                primitive_id="c_cap",
                designator="C1",
                footprint="CAP-AE_D8.0-H8.5",
                side="top",
                x_mm=30.0,
                y_mm=20.0,
                bbox_mm=(25.0, 15.0, 35.0, 25.0),
                height_mm=8.5,
                height_source="package_dim",
            )
        ],
    )
    top_tht = DutIR(
        project_name="TopTht",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (60.0, 0.0), (60.0, 40.0), (0.0, 40.0)],
            bbox_mm=(0.0, 0.0, 60.0, 40.0),
            width_mm=60.0,
            height_mm=40.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[MountingHole(id=f"T{i+1}", x_mm=hx, y_mm=hy, diameter_mm=hd) for i, (_, hx, hy, hd) in enumerate(holes)],
        components=[
            # 贴在 Top 面，但通孔焊脚穿透到 Bottom 面 2.0mm
            ComponentRecord(
                primitive_id="c_j2",
                designator="J2",
                footprint="CONN-TH_B2B-PH-K-S",
                side="top",
                x_mm=30.0,
                y_mm=20.0,
                bbox_mm=(26.0, 16.0, 34.0, 24.0),
                height_mm=6.0,
                height_source="lcsc_property",
                through_protrusion_mm=2.0,
                through_protrusion_source="transform_z",
            )
        ],
    )

    # 8.5 + 2.0 = 10.5mm，若铜柱选 10.0mm，应该精确检出 C1 vs J2(背面焊脚) 对顶碰撞；
    # 加上绝缘 1.0 + 公差 0.3 => min_safe = 11.8mm，选 2.54 排针排母(11mm) 必须判定不兼容！
    asm_bad_ic = AssemblyIR(
        assembly_name="ThtClashAndInterconnect",
        boards=[
            BoardLayerSpec(board_id="main", role="main", mount_target="bottom_shell", dut=main),
            BoardLayerSpec(
                board_id="top",
                role="display_top",
                mount_target="standoff_stack",
                dut=top_tht,
                mate=BoardMateRule(
                    kind="auto_hole_match",
                    standoff_mm=10.0,
                    interconnect_kind="pin_header_254_11mm",
                    tolerance_margin_mm=0.3,
                ),
            ),
        ],
    )
    rep = check_stackup_clearance(asm_bad_ic, safety_margin_mm=1.0)
    assert not rep.ok
    lg = rep.layer_gaps[0]
    assert lg.tht_protrusion_considered is True
    assert lg.min_safe_standoff_mm == pytest.approx(11.8, abs=0.05)
    assert lg.interconnect_target_mm == pytest.approx(11.0, abs=0.01)
    assert lg.interconnect_compatible is False
    assert "J2(背面焊脚)" in lg.bottleneck_summary
    assert any("J2(背面焊脚)" in c.upper_designator for c in rep.clashes)

    # 降低电容高度到 6.0mm => 6.0 + 2.0 + 1.0 + 0.3 = 9.3mm <= 11.0mm => 锁定到 11.0mm！
    main_ok = main.model_copy(
        update={
            "components": [
                main.components[0].model_copy(update={"height_mm": 6.0})
            ]
        }
    )
    asm_ok_ic = AssemblyIR(
        assembly_name="ThtCompatibleLock",
        boards=[
            BoardLayerSpec(board_id="main", role="main", mount_target="bottom_shell", dut=main_ok),
            BoardLayerSpec(
                board_id="top",
                role="display_top",
                mount_target="standoff_stack",
                dut=top_tht,
                mate=BoardMateRule(
                    kind="auto_hole_match",
                    standoff_mm=11.0,
                    interconnect_kind="pin_header_254_11mm",
                    tolerance_margin_mm=0.3,
                ),
            ),
        ],
    )
    rep_ok = check_stackup_clearance(asm_ok_ic, safety_margin_mm=1.0)
    assert rep_ok.ok
    assert rep_ok.layer_gaps[0].interconnect_compatible is True
    assert rep_ok.layer_gaps[0].recommended_commercial_standoff_mm == pytest.approx(11.0, abs=0.01)


def test_module_a_merged_whole_board_obj_not_matched_to_small_part() -> None:
    """防止未分组整板 3D OBJ 网格误匹配到中心附近的小封装器件（如 C0805）。"""
    merged_obj = "\n".join(
        [
            "v -1.0 0.0 0.0",
            "v 52.8 0.0 0.0",
            "v 52.8 36.0 9.4",
            "v -1.0 36.0 9.4",
            "f 1 2 3 4",
        ]
    )
    dut = DutIR(
        project_name="MergedObjRegression",
        source_mode="eda_extension",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (52.0, 0.0), (52.0, 36.0), (0.0, 36.0)],
            bbox_mm=(0.0, 0.0, 52.0, 36.0),
            width_mm=52.0,
            height_mm=36.0,
            thickness_mm=1.6,
        ),
        components=[
            ComponentRecord(
                primitive_id="c_c2",
                designator="C2",
                footprint="C0805",
                side="top",
                x_mm=28.0,
                y_mm=18.5,
                bbox_mm=(26.3, 17.8, 29.7, 19.2),
                height_mm=1.3,
                height_source="model_title",
                model_3d_title="C0805_L2.0-W1.3-H1.3",
            ),
            ComponentRecord(
                primitive_id="c_r1",
                designator="R1",
                footprint="R0805",
                side="top",
                x_mm=10.0,
                y_mm=10.0,
                bbox_mm=(8.3, 9.3, 11.7, 10.7),
                height_mm=0.6,
                height_source="model_title",
            ),
        ],
    )
    res = apply_obj_3d_heights(dut, merged_obj)
    assert res["matched"] == 0
    c2 = dut.components[0]
    assert c2.height_source == "model_title"
    assert c2.height_mm == pytest.approx(1.3, abs=0.01)
    assert c2.bbox_mm == (26.3, 17.8, 29.7, 19.2)
