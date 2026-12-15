"""对抗式几何 Fuzz 与开源板实测回归测试集。"""

from __future__ import annotations

import math
from pathlib import Path

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.dxf_sync import apply_dxf_to_ir
from jigcraft.eda.extractor import (
    _parse_epcb_stream,
    _parse_poly_segments_mm,
    _sample_rounded_rect_mm,
    _stitch_outline_segments_mm,
)
from jigcraft.ir.models import BoardOutline, ComponentRecord, DutIR, PadRecord
from jigcraft.solver.dft_planner import plan_probes


def _make_dut(
    name: str,
    pts: list[tuple[float, float]],
    pads: list[PadRecord] | None = None,
    comps: list[ComponentRecord] | None = None,
) -> DutIR:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    if pads is None:
        cx, cy = (bbox[0] + bbox[2]) * 0.5, (bbox[1] + bbox[3]) * 0.5
        pads = [
            PadRecord(
                primitive_id="p1",
                designator="TP1",
                pad_number="1",
                net="GND",
                layer_id=2,
                side="bottom",
                x_mm=round(cx - 2.0, 4),
                y_mm=round(cy, 4),
                width_mm=1.2,
                height_mm=1.2,
                is_exposed_bottom=True,
            ),
            PadRecord(
                primitive_id="p2",
                designator="TP2",
                pad_number="1",
                net="VCC",
                layer_id=2,
                side="bottom",
                x_mm=round(cx + 2.0, 4),
                y_mm=round(cy, 4),
                width_mm=1.2,
                height_mm=1.2,
                is_exposed_bottom=True,
            ),
        ]
    nets: dict[str, list[str]] = {}
    for p in pads:
        if p.net:
            nets.setdefault(p.net, []).append(p.primitive_id)
    return DutIR(
        project_name=name,
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=pts,
            bbox_mm=bbox,
            width_mm=round(bbox[2] - bbox[0], 4),
            height_mm=round(bbox[3] - bbox[1], 4),
            thickness_mm=1.6,
        ),
        pads=pads,
        components=comps or [],
        nets=nets,
    )


def _assert_3d_and_dxf_clean(dut: DutIR, tmp_path: Path) -> None:
    plan = plan_probes(dut, allow_downgrade=True)
    params = JigParams(enclosure_mode=True)
    cad_res = export_cad_outputs(dut, plan, tmp_path / "cad", params)
    intf = check_interference(dut, plan, cad_res, params=params, render_png_path=tmp_path / "cad" / "preview.png")
    assert all(p.is_watertight for p in intf.parts)
    assert intf.total_interference_volume_mm3 == 0.0
    assert (tmp_path / "cad" / "preview.png").exists()

    sw = export_solidworks_bundle(dut, plan, cad_res, tmp_path / "cad", params)
    _, diff = apply_dxf_to_ir(dut, sw["dxf"])
    assert diff.outline_changed is False
    assert len(diff.hole_changes) == 0


def test_circular_pcb_outline(tmp_path: Path) -> None:
    pts = [(round(25.0 + 22.0 * math.cos(2 * math.pi * i / 32), 4), round(25.0 + 22.0 * math.sin(2 * math.pi * i / 32), 4)) for i in range(32)]
    dut = _make_dut("circle_pcb", pts)
    _assert_3d_and_dxf_clean(dut, tmp_path)


def test_l_shaped_nonconvex_outline(tmp_path: Path) -> None:
    pts = [(0.0, 0.0), (50.0, 0.0), (50.0, 20.0), (22.0, 20.0), (22.0, 45.0), (0.0, 45.0)]
    dut = _make_dut(
        "l_shaped_pcb",
        pts,
        pads=[
            PadRecord(primitive_id="p1", designator="TP1", pad_number="1", net="GND", layer_id=2, side="bottom", x_mm=8.0, y_mm=8.0, width_mm=1.2, height_mm=1.2, is_exposed_bottom=True),
            PadRecord(primitive_id="p2", designator="TP2", pad_number="1", net="VCC", layer_id=2, side="bottom", x_mm=14.0, y_mm=8.0, width_mm=1.2, height_mm=1.2, is_exposed_bottom=True),
        ],
    )
    _assert_3d_and_dxf_clean(dut, tmp_path)


def test_extreme_offset_coordinates_mirror_and_cad(tmp_path: Path) -> None:
    pts = [(1500.0, -800.0), (1545.0, -800.0), (1545.0, -765.0), (1500.0, -765.0)]
    dut = _make_dut("offset_pcb", pts)
    plan = plan_probes(dut, allow_downgrade=True)
    assert len(plan.probes) == 2
    for pr in plan.probes:
        assert abs((pr.dut_x_mm + pr.carrier_x_mm) * 0.5 - plan.mirror_axis_x_mm) < 1e-4
    _assert_3d_and_dxf_clean(dut, tmp_path)


def test_single_sided_top_only_board_graceful_diagnostic() -> None:
    pts = [(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)]
    pads = [
        PadRecord(primitive_id="p1", designator="U1", pad_number="1", net="GND", layer_id=1, side="top", x_mm=10.0, y_mm=15.0, width_mm=1.0, height_mm=1.0, is_exposed_bottom=False),
        PadRecord(primitive_id="p2", designator="U1", pad_number="2", net="3V3", layer_id=1, side="top", x_mm=15.0, y_mm=15.0, width_mm=1.0, height_mm=1.0, is_exposed_bottom=False),
    ]
    dut = _make_dut("top_only", pts, pads=pads)
    plan = plan_probes(dut, target_nets=["GND", "3V3"], allow_downgrade=True)
    assert plan.ok is False
    assert len(plan.probes) == 0
    assert len(plan.issues) == 2
    assert all(i.code == "NO_EXPOSED_BOTTOM_PAD" for i in plan.issues)


def test_tiny_and_large_board_preview_autoscale(tmp_path: Path) -> None:
    tiny = _make_dut("tiny_16x16", [(0.0, 0.0), (16.0, 0.0), (16.0, 16.0), (0.0, 16.0)])
    _assert_3d_and_dxf_clean(tiny, tmp_path / "tiny")

    large = _make_dut("large_210x140", [(0.0, 0.0), (210.0, 0.0), (210.0, 140.0), (0.0, 140.0)])
    _assert_3d_and_dxf_clean(large, tmp_path / "large")


def test_epcb_via_rulename_and_microgap_stitch_regressions() -> None:
    # 1. .epcb VIA 带 ruleName="" 时不抛 ValueError
    epcb = '\n'.join([
        '["DOCTYPE","PCB","1.7"]',
        '["POLY","e0",0,"",11,10,["R",0,1000,1000,1000,0,0],0]',
        '["VIA","v1",0,"GND","",500,500,12,24,0,null,null,0,[]]',
    ])
    _, _, vias, _ = _parse_epcb_stream(epcb, {}, {})
    assert len(vias) == 1
    assert vias[0]["x"] == 500.0 and vias[0]["y"] == 500.0

    # 2. 0.023mm 微小缝隙 + CARC 圆角多段板框可无缝缝合为凸圆角
    segs = []
    for raw in (
        [20, 561.5403, "L", 20, 1900.123],
        [139.0198, 2018.2332, "L", 1476.6929, 2018.2332],
        [138.1102, 443.4301, "L", 1476.6929, 443.4301],
        [1594.8031, 1900.123, "L", 1594.8031, 561.5403],
        [20, 561.5403, "CARC", 90, 138.1102, 443.4301],
        [138.1102, 2018.2332, "CARC", 90, 20, 1900.123],
        [1594.8031, 1900.123, "CARC", 90, 1476.6929, 2018.2332],
        [1476.6929, 443.4301, "CARC", 90, 1594.8031, 561.5403],
    ):
        segs.extend(_parse_poly_segments_mm(raw))
    ring = _stitch_outline_segments_mm(segs)
    assert len(ring) >= 32
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    assert abs((max(xs) - min(xs)) - 40.0) < 0.05
    assert abs((max(ys) - min(ys)) - 40.0) < 0.05

    # 3. 180° 旋转的 ['R', ...] 板框正确落在 X=[2643-1428, 2643]
    rpts = _sample_rounded_rect_mm(2643.0403, -1421.5478, 1428.3465, 763.3858, 118.1102, rotation_deg=180.0)
    rxs = [p[0] for p in rpts]
    assert min(rxs) < 40.0 and max(rxs) > 65.0
