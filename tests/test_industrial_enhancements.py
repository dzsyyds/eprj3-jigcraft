"""工程实用化增强测试：3D 安全下压柱/磁铁/防呆、针床多边形外扩与工业丝印、get3DFile OBJ 真实高度提取。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import ezdxf
from shapely.geometry import Point, Polygon as ShapelyPolygon, box as shapely_box

from jigcraft.cad.builder_b123d import (
    JigParams,
    compute_clamp_bosses,
    compute_magnet_pockets,
    compute_poka_yoke_notch,
    export_cad_outputs,
)
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.carrier_pcb import (
    build_carrier_silkscreen_specs,
    compute_carrier_geometry,
    generate_carrier_pcb,
    to_lceda_polygon_source,
)
from jigcraft.eda.extractor import apply_obj_3d_heights, extract_from_cli
from jigcraft.ir.models import BoardOutline, ComponentRecord, DutIR, PadRecord, ProbePlan
from jigcraft.solver.dft_planner import plan_probes

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"
TC02_DIR = ROOT / "examples" / "tc02_esp32_sensor_node"


def test_cad_clamp_bosses_magnets_poka_yoke_and_zero_interference(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))
    params = JigParams(margin_mm=8.0, enclosure_mode=True)

    bosses = compute_clamp_bosses(dut, params)
    pockets = compute_magnet_pockets(dut, params)
    notch = compute_poka_yoke_notch(dut, params)

    assert len(bosses) >= 1
    assert len(pockets) >= 1
    assert notch is not None

    # 每个安全下压柱必须严格避开所有顶面器件 keepout
    for bx, by, bdia in bosses:
        b_disk = Point(bx, by).buffer(bdia / 2.0)
        for comp in dut.components:
            if comp.side == "top" and comp.bbox_mm is not None:
                keep = shapely_box(*comp.bbox_mm).buffer(params.clamp_keepout_mm - 0.05)
                assert not b_disk.intersects(keep), f"Boss ({bx},{by}) intrudes {comp.designator}"

    cad_res = export_cad_outputs(dut, plan, tmp_path, params)
    assert cad_res.clamp_bosses_mm == bosses
    assert cad_res.magnet_pockets_mm == pockets
    assert cad_res.poka_yoke_notch_mm == notch

    report = check_interference(dut, plan, cad_res, params=params, render_png_path=tmp_path / "preview.png")
    assert report.ok is True
    assert report.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in report.parts)

    sw = export_solidworks_bundle(dut, plan, cad_res, tmp_path, params)
    dxf_doc = ezdxf.readfile(sw["dxf"])
    assert "CLAMP_BOSSES" in dxf_doc.layers
    assert "MAGNET_POCKETS" in dxf_doc.layers


def test_clamp_bosses_graceful_empty_when_board_completely_covered() -> None:
    dut = DutIR(
        project_name="tiny_dense",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)],
            bbox_mm=(0.0, 0.0, 10.0, 10.0),
            width_mm=10.0,
            height_mm=10.0,
        ),
        components=[
            ComponentRecord(
                primitive_id="c1",
                designator="U1",
                side="top",
                x_mm=5.0,
                y_mm=5.0,
                bbox_mm=(0.5, 0.5, 9.5, 9.5),
                height_mm=2.5,
            )
        ],
    )
    assert compute_clamp_bosses(dut, JigParams()) == []


def test_carrier_polygon_outline_and_industrial_silkscreen() -> None:
    # 构造 L 形异形板框
    l_pts = [(0.0, 0.0), (50.0, 0.0), (50.0, 20.0), (22.0, 20.0), (22.0, 45.0), (0.0, 45.0)]
    pads = [
        PadRecord(
            primitive_id="p1",
            designator="TP1",
            pad_number="1",
            net="GND",
            layer_id=2,
            side="bottom",
            x_mm=10.0,
            y_mm=10.0,
            width_mm=1.5,
            height_mm=1.5,
            is_exposed_bottom=True,
        ),
        PadRecord(
            primitive_id="p2",
            designator="TP2",
            pad_number="1",
            net="VCC_3V3",
            layer_id=2,
            side="bottom",
            x_mm=38.0,
            y_mm=10.0,
            width_mm=1.5,
            height_mm=1.5,
            is_exposed_bottom=True,
        ),
    ]
    dut = DutIR(
        project_name="L_Shape_Board",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=l_pts,
            bbox_mm=(0.0, 0.0, 50.0, 45.0),
            width_mm=50.0,
            height_mm=45.0,
        ),
        pads=pads,
        nets={"GND": ["p1"], "VCC_3V3": ["p2"]},
    )
    plan = plan_probes(dut, probe_type="P75", allow_downgrade=True)
    geom = compute_carrier_geometry(dut, plan, margin_mm=8.0, outline_mode="polygon")

    carrier_poly = ShapelyPolygon(geom["carrier_outline_points_mm"])
    assert carrier_poly.is_valid
    # 验证四角 M3 孔与底部排针均被异形板框包络
    for hx, hy in geom["mh_coords_mm"]:
        assert carrier_poly.contains(Point(hx, hy))
    for hx, hy in geom["header_coords_mm"]:
        assert carrier_poly.contains(Point(hx, hy))

    # L 形多边形外扩面积应显著小于完整外接矩形面积
    cb0, cb1, cb2, cb3 = geom["carrier_bbox_mm"]
    rect_area = (cb2 - cb0) * (cb3 - cb1)
    assert carrier_poly.area < rect_area * 0.96

    # EasyEDA Polygon 命令数组不得包含 'Z'
    poly_src = to_lceda_polygon_source(geom["carrier_outline_points_mm"])
    assert "Z" not in poly_src
    assert "L" in poly_src
    assert poly_src[0] == poly_src[-2] and poly_src[1] == poly_src[-1]

    # 丝印标注含标题栏、防呆方向、探针网络与 90° 排针网络
    silks = build_carrier_silkscreen_specs(dut, plan, geom)
    texts = [s["text"] for s in silks]
    assert any("JIGCRAFT" in t and "X-MIRROR" in t for t in texts)
    assert any("DUT-BOT-DOWN" in t for t in texts)
    assert any(t.startswith("P1:") for t in texts)
    rotated_headers = [s for s in silks if s["text"].startswith("H") and s["rotation"] == 90]
    assert len(rotated_headers) == len(plan.probes)


def test_generate_carrier_pcb_reports_silkscreen_telemetry() -> None:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))

    class _FakeClient:
        def __init__(self) -> None:
            self.last_args: dict[str, Any] = {}

        def invoke(self, session_id: str, js_code: str, args: dict[str, Any] | None = None, timeout_ms: int = 60000) -> Any:
            del session_id, js_code, timeout_ms
            self.last_args = args or {}
            placed = {
                p["padNumber"]: {"xMil": p["x"], "yMil": p["y"], "net": p["net"]}
                for p in self.last_args["probesMil"]
            }
            return {
                "pcbUuid": "fake-carrier-uuid",
                "carrierName": self.last_args["carrierName"],
                "routeRes": {"success": True, "successNetsCount": len(placed), "totalNetsCount": len(placed)},
                "drcPassed": True,
                "drcDetails": [],
                "placedProbes": placed,
                "silkscreenCount": len(self.last_args["silkscreenSpecs"]),
                "silkscreenErrors": [],
            }

    fake = _FakeClient()
    res = generate_carrier_pcb(fake, "sess-1", dut, plan)  # type: ignore[arg-type]
    assert res.outline_mode == "polygon"
    assert len(res.carrier_outline_points_mm) >= 6
    assert res.silkscreen_count == len(fake.last_args["silkscreenSpecs"]) > 4
    assert res.silkscreen_errors == []
    assert res.drc_passed is True
    assert res.max_mirror_error_mm < 0.02


def _make_box_obj(name: str, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> str:
    return (
        f"o {name}\n"
        f"v {x0} {y0} {z0}\n"
        f"v {x1} {y0} {z0}\n"
        f"v {x1} {y1} {z0}\n"
        f"v {x0} {y1} {z0}\n"
        f"v {x0} {y0} {z1}\n"
        f"v {x1} {y0} {z1}\n"
        f"v {x1} {y1} {z1}\n"
        f"v {x0} {y1} {z1}\n"
    )


def test_apply_obj_3d_heights_name_spatial_and_mil_scaling() -> None:
    dut = DutIR(
        project_name="obj_test",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)],
            bbox_mm=(0.0, 0.0, 40.0, 30.0),
            width_mm=40.0,
            height_mm=30.0,
        ),
        components=[
            ComponentRecord(
                primitive_id="c_u1",
                designator="U1",
                footprint="CUSTOM_IC",
                side="top",
                x_mm=15.0,
                y_mm=15.0,
                bbox_mm=(12.0, 12.0, 18.0, 18.0),
                height_mm=2.0,
                height_source="default_fallback",
                has_3d_model=False,
            ),
            ComponentRecord(
                primitive_id="c_j1",
                designator="J1",
                footprint="USB_CONN",
                side="top",
                x_mm=36.0,
                y_mm=15.0,
                bbox_mm=(34.0, 11.0, 38.0, 19.0),
                height_mm=2.0,
                height_source="default_fallback",
                has_3d_model=False,
            ),
        ],
        warnings=[
            "ESTIMATED_HEIGHT: U1 缺少 3D 模型与封装匹配，使用默认高度 2.0mm",
            "ESTIMATED_HEIGHT: J1 缺少 3D 模型与封装匹配，使用默认高度 2.0mm",
        ],
    )

    # 1. mm Z-up OBJ: U1 按名称匹配，J1 使用不带位号的分组名走空间质心匹配且扩展悬出 bbox
    obj_mm = (
        _make_box_obj("Board_PCB", 0.0, 0.0, 0.0, 40.0, 30.0, 1.6)
        + _make_box_obj("Comp_U1_Model", 12.5, 12.5, 1.6, 17.5, 17.5, 6.45)
        + _make_box_obj("AnonymousConnectorMesh", 34.0, 11.5, 1.6, 41.2, 18.5, 5.1)
    )
    stats = apply_obj_3d_heights(dut, obj_mm)
    assert stats["matched"] == 2
    assert stats["scale_applied"] == 1.0
    assert stats["up_axis"] == "z"

    u1 = next(c for c in dut.components if c.designator == "U1")
    j1 = next(c for c in dut.components if c.designator == "J1")
    assert math.isclose(u1.height_mm, 4.85, abs_tol=0.01)
    assert u1.height_source == "model_3d"
    assert u1.has_3d_model is True
    assert math.isclose(j1.height_mm, 3.5, abs_tol=0.01)
    assert j1.height_source == "model_3d"
    assert j1.bbox_mm is not None and j1.bbox_mm[2] >= 41.1
    assert dut.warnings == []

    # 2. mil 单位自动缩放测试
    dut_mil = DutIR.model_validate_json((TC02_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    # TC02 宽约 48mm (~1890mil)
    first_c = dut_mil.components[0]
    obj_mil = (
        _make_box_obj("Board", 0.0, 0.0, 0.0, 1890.0, 1200.0, 63.0)
        + _make_box_obj(first_c.designator, 400.0, 400.0, 63.0, 600.0, 600.0, 263.0)
    )
    stats_mil = apply_obj_3d_heights(dut_mil, obj_mil)
    assert stats_mil["scale_applied"] == 0.0254
    assert math.isclose(first_c.height_mm, 200.0 * 0.0254, abs_tol=0.02)
    assert first_c.height_source == "model_3d"


def test_extract_from_cli_consumes_get3dfile_obj_text() -> None:
    class _FakeExtractClient:
        def invoke(self, session_id: str, js_code: str, args: dict[str, Any] | None = None, timeout_ms: int = 90000) -> Any:
            del session_id, js_code, args, timeout_ms
            return {
                "lcedaVersion": "4.1.128",
                "projectName": "LiveObjDemo",
                "projectUuid": "proj-1",
                "pcbUuid": "pcb-1",
                "outlines": [["R", 0, 1000, 1500, 1000, 0, 0]],
                "components": [
                    {
                        "primitiveId": "c1",
                        "designator": "U1",
                        "name": "MysteryChip",
                        "footprint": "UNKNOWN_PKG",
                        "layer": 1,
                        "x": 500,
                        "y": 500,
                        "rotation": 0,
                        "model3D": False,
                    }
                ],
                "pads": [],
                "vias": [],
                "obj3DText": _make_box_obj("U1_STEP", 10.0, 10.0, 1.6, 15.0, 15.0, 8.8),
                "warnings": [],
            }

    dut = extract_from_cli(_FakeExtractClient(), "sess-live", fetch_3d_heights=True)  # type: ignore[arg-type]
    assert len(dut.components) == 1
    assert dut.components[0].height_source == "model_3d"
    assert math.isclose(dut.components[0].height_mm, 7.2, abs_tol=0.01)
    assert dut.warnings == []
