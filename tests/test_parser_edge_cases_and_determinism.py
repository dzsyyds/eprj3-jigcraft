"""解析器边界格式、单位换算精度与确定性可重复性压力测试。"""

from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

import pytest

from jigcraft.eda.lceda_client import LcedaCliError
from jigcraft.eda.extractor import (
    MIL_TO_MM,
    _stitch_outline_segments_mm,
    estimate_package_height_mm,
    extract_from_eprj3,
)
from jigcraft.ir.models import (
    BoardOutline,
    ComponentRecord,
    DutIR,
    PadRecord,
)
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg

ROOT = Path(__file__).resolve().parent.parent
TC01_DIR = ROOT / "examples" / "tc01_555_breathing_led"


@pytest.mark.parametrize("val", [0.0, 1.27, 2.54, 19.05, 45.77, 211.58])
def test_mil_mm_roundtrip_precision(val: float) -> None:
    mil = val / MIL_TO_MM
    assert abs(mil * MIL_TO_MM - val) < 1e-6


@pytest.mark.parametrize(
    ("pkg", "min_h"),
    [
        ("USB-TYPE-C-16P", 3.0),
        ("PH2.0-2P", 4.0),
        ("HDR-M-2.54_1x4", 6.0),
        ("SOT-23-5", 1.0),
    ],
)
def test_package_height_estimation_covers_common_parts(pkg: str, min_h: float) -> None:
    h, src = estimate_package_height_mm(pkg)
    assert src == "package_table"
    assert h >= min_h


def test_corrupted_non_zip_archive_fails_loudly(tmp_path: Path) -> None:
    bad_file = tmp_path / "broken.epro2"
    bad_file.write_text("not a zip archive", encoding="utf-8")
    with pytest.raises(LcedaCliError):
        extract_from_eprj3(bad_file)


def test_epcb_stream_and_rotated_roundrect_outline(tmp_path: Path) -> None:
    # 构造最小合法 .epro 压缩包，验证多行 .epcb 流、旋转 R 圆角板框与 PAD_NET 解析
    pcb_lines = [
        '["DOCTYPE","PCB","1.0"]',
        '["POLY","o1",0,"",11,10,["R",0,0,1000,800,180,50],0]',
        '["PAD","p1",0,"VCC",12,"1",-100,100,0,["ROUND",30],["ELLIPSE",60,60]]',
        '["PAD","p2",0,"GND",12,"2",-300,100,0,["ROUND",30],["ELLIPSE",60,60]]',
    ]
    zpath = tmp_path / "mini_epcb.epro"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("project.json", json.dumps({"name": "mini_epcb"}))
        zf.writestr("PCB/pcb1.epcb", "\n".join(pcb_lines))

    dut = extract_from_eprj3(zpath)
    assert dut.project_name == "mini_epcb"
    assert len(dut.pads) == 2
    nets = {p.net for p in dut.pads}
    assert {"VCC", "GND"}.issubset(nets)
    assert dut.outline.width_mm > 20.0
    assert dut.outline.height_mm > 15.0


def test_deterministic_repeatability_and_speed_on_64_pad_board(tmp_path: Path) -> None:
    pads: list[PadRecord] = []
    nets: list[str] = []
    for i in range(64):
        row, col = divmod(i, 8)
        net = f"NET_{i:02d}"
        if i < 24:
            nets.append(net)
        pads.append(
            PadRecord(
                primitive_id=f"P{i}",
                net=net,
                layer_id=2,
                side="bottom",
                x_mm=5.0 + col * 5.0,
                y_mm=5.0 + row * 5.0,
                width_mm=1.2,
                height_mm=1.2,
                shape="RECT",
                is_exposed_bottom=True,
            )
        )

    dut = DutIR(
        project_name="dense_64_stress",
        source_mode="eprj3_offline",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (50.0, 0.0), (50.0, 50.0), (0.0, 50.0)],
            bbox_mm=(0.0, 0.0, 50.0, 50.0),
            width_mm=50.0,
            height_mm=50.0,
        ),
        pads=pads,
        components=[
            ComponentRecord(
                primitive_id="U1",
                designator="U1",
                footprint="QFN64",
                layer_id=1,
                side="top",
                x_mm=25.0,
                y_mm=25.0,
                bbox_mm=(18.0, 18.0, 32.0, 32.0),
                height_mm=1.2,
            )
        ],
        nets={n: [f"P{i}"] for i, n in enumerate(nets)},
    )

    t0 = time.perf_counter()
    p1 = plan_probes(dut, target_nets=nets, probe_type="P75")
    t1 = time.perf_counter() - t0
    p2 = plan_probes(dut, target_nets=nets, probe_type="P75")

    assert p1.ok is True
    assert len(p1.probes) == 24
    assert t1 < 1.5
    assert p1.model_dump_json(indent=2) == p2.model_dump_json(indent=2)

    svg1 = render_overlay_svg(dut, p1, tmp_path / "o1.svg")
    svg2 = render_overlay_svg(dut, p2, tmp_path / "o2.svg")
    assert svg1 == svg2


def test_stitch_outline_prefers_outer_boundary_over_small_closed_slot() -> None:
    # 模拟 epro2kicad 暴露的真实边界：存在一个闭合小槽孔，而外框有一处 0.08mm 微小缝隙
    small_slot = [
        [(10.0, 10.0), (13.0, 10.0)],
        [(13.0, 10.0), (13.0, 13.0)],
        [(13.0, 13.0), (10.0, 13.0)],
        [(10.0, 13.0), (10.0, 10.0)],
    ]
    outer_with_gap = [
        [(0.0, 0.0), (80.0, 0.0)],
        [(80.0, 0.0), (80.0, 60.0)],
        [(80.0, 60.0), (0.08, 60.0)],
        [(0.0, 60.0), (0.0, 0.0)],
    ]
    ring = _stitch_outline_segments_mm(small_slot + outer_with_gap)
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    assert max(xs) - min(xs) >= 79.0
    assert max(ys) - min(ys) >= 59.0
