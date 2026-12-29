"""v0.9.0 多板叠层装配 MVP（平行叠层 / 错位子板 / 上下盖分装 / 防撞检测 / Bridge API）测试。"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from jigcraft.bridge_server import BRIDGE_VERSION, create_bridge_server
from jigcraft.cad.multiboard import (
    MultiBoardShellParams,
    build_demo_multiboard_payload,
    check_stackup_clearance,
    generate_multiboard_enclosure,
)
from jigcraft.ir.models import (
    AssemblyIR,
    BoardLayerSpec,
    BoardMateRule,
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
)


def _make_board(
    name: str,
    w: float,
    h: float,
    holes: list[tuple[str, float, float, float]],
    comps: list[tuple[str, str, float, float, float, float, float]],
    thickness: float = 1.6,
) -> DutIR:
    """快速构造带安装孔与器件包络的 DutIR。

    comps item: (designator, side, x0, y0, x1, y1, height_mm)
    """
    return DutIR(
        project_name=name,
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)],
            bbox_mm=(0.0, 0.0, w, h),
            width_mm=w,
            height_mm=h,
            thickness_mm=thickness,
        ),
        mounting_holes=[
            MountingHole(id=hid, x_mm=hx, y_mm=hy, diameter_mm=hd)
            for hid, hx, hy, hd in holes
        ],
        components=[
            ComponentRecord(
                primitive_id=f"c_{des}",
                designator=des,
                name=des,
                footprint="USB-C" if "J" in des else ("OLED-128X64" if "OLED" in des else "SMD"),
                side=side,  # type: ignore[arg-type]
                x_mm=(x0 + x1) * 0.5,
                y_mm=(y0 + y1) * 0.5,
                bbox_mm=(x0, y0, x1, y1),
                height_mm=ch,
                height_source="package_table",
            )
            for des, side, x0, y0, x1, y1, ch in comps
        ],
    )


def test_coaxial_sandwich_auto_hole_match_and_clash_detection(tmp_path: Path) -> None:
    """1. 同轴叠层：自动孔匹配（含旋转 180°）+ 低铜柱检出碰撞 + 推荐标准铜柱通过。"""
    holes = [("H1", 4.0, 4.0, 3.2), ("H2", 56.0, 4.0, 3.2), ("H3", 56.0, 36.0, 3.2), ("H4", 4.0, 36.0, 3.2)]
    main = _make_board(
        "Main",
        60.0,
        40.0,
        holes,
        [("C1", "top", 12.0, 20.0, 20.0, 28.0, 6.2), ("J1", "top", 0.0, 15.5, 6.0, 24.5, 3.2)],
    )
    top = _make_board(
        "Top",
        60.0,
        40.0,
        [(f"T{i+1}", hx, hy, hd) for i, (_, hx, hy, hd) in enumerate(holes)],
        [("OLED1", "top", 16.0, 12.0, 44.0, 32.0, 2.2)],
    )

    asm_clash = AssemblyIR(
        assembly_name="Sandwich_Clash",
        boards=[
            BoardLayerSpec(board_id="main", role="main", mount_target="bottom_shell", dut=main),
            BoardLayerSpec(
                board_id="top",
                role="display_top",
                mount_target="standoff_stack",
                dut=top,
                mate=BoardMateRule(kind="auto_hole_match", standoff_mm=4.0, rot_z_deg=180.0),
            ),
        ],
    )
    rep = check_stackup_clearance(asm_clash, safety_margin_mm=1.0)
    assert not rep.ok
    assert len(rep.clashes) >= 1
    assert rep.layer_gaps[0].matched_hole_count == 4
    assert rep.layer_gaps[0].alignment_mode_used == "auto_hole_match"
    rec = rep.layer_gaps[0].recommended_commercial_standoff_mm
    assert rec >= 8.0
    assert any(st.kind == "coaxial_brass_standoff" for st in rep.standoffs)

    res = generate_multiboard_enclosure(
        asm_clash,
        tmp_path / "sandwich_autofix",
        MultiBoardShellParams(style="box_rounded", auto_fix_standoff=True),
    )
    assert res.ok
    assert res.total_interference_volume_mm3 == 0.0
    assert all(mq.is_watertight for mq in res.mesh_qualities)
    assert Path(res.exploded_view_png).stat().st_size > 2000
    assert Path(res.preview_png).stat().st_size > 2000


def test_offset_mezzanine_daughterboard_stepped_boss(tmp_path: Path) -> None:
    """2. 错位阶梯子板：非匹配孔位自动回退中心偏移并生成阶梯底柱、0 干涉水密外壳。"""
    main = _make_board(
        "MainWide",
        72.0,
        46.0,
        [("H1", 4.0, 4.0, 3.2), ("H2", 68.0, 4.0, 3.2), ("H3", 68.0, 42.0, 3.2), ("H4", 4.0, 42.0, 3.2)],
        [("U1", "top", 10.0, 12.0, 24.0, 26.0, 3.0)],
    )
    sub = _make_board(
        "SmallSub",
        30.0,
        24.0,
        [("SH1", 3.0, 3.0, 2.5), ("SH2", 27.0, 21.0, 2.5)],
        [("U2", "top", 8.0, 6.0, 22.0, 18.0, 2.5)],
    )
    asm = AssemblyIR(
        assembly_name="Mezzanine",
        boards=[
            BoardLayerSpec(board_id="main", role="main", mount_target="bottom_shell", dut=main),
            BoardLayerSpec(
                board_id="sub",
                role="daughter",
                mount_target="standoff_stack",
                dut=sub,
                mate=BoardMateRule(kind="auto_hole_match", standoff_mm=8.0, dx_mm=14.0, dy_mm=0.0),
            ),
        ],
    )
    res = generate_multiboard_enclosure(asm, tmp_path / "mezz", MultiBoardShellParams(style="handheld"))
    assert res.ok
    assert any(st.kind == "stepped_floor_boss" for st in res.stackup_report.standoffs)
    assert res.total_interference_volume_mm3 == 0.0
    assert all(mq.is_watertight for mq in res.mesh_qualities)


def test_clamshell_top_shell_and_flipped_board(tmp_path: Path) -> None:
    """3. 上下盖分装 + flip_180 翻转子板：顶盖压柱、翻转后高器件向下干涉检出。"""
    holes = [("H1", 4.0, 4.0, 3.2), ("H2", 52.0, 4.0, 3.2), ("H3", 52.0, 34.0, 3.2), ("H4", 4.0, 34.0, 3.2)]
    main = _make_board("Base", 56.0, 38.0, holes, [("U1", "top", 18.0, 12.0, 34.0, 26.0, 3.0)])
    # top_side 有高器件 5.0mm，flip_180=True 后会朝下伸入层间
    lid_pcb = _make_board("LidPanel", 56.0, 38.0, holes, [("P_TALL", "top", 20.0, 14.0, 30.0, 24.0, 5.0)])

    asm_flip_clash = AssemblyIR(
        assembly_name="Clamshell_Flip",
        boards=[
            BoardLayerSpec(board_id="base", role="main", mount_target="bottom_shell", dut=main),
            BoardLayerSpec(
                board_id="lid_pcb",
                role="display_top",
                mount_target="top_shell",
                dut=lid_pcb,
                mate=BoardMateRule(kind="center_offset", standoff_mm=6.0, flip_180=True),
            ),
        ],
    )
    rep = check_stackup_clearance(asm_flip_clash, safety_margin_mm=1.0)
    assert not rep.ok
    assert any(c.upper_designator == "P_TALL" for c in rep.clashes)
    assert any(st.kind == "top_lid_boss" for st in rep.standoffs)

    res = generate_multiboard_enclosure(
        asm_flip_clash,
        tmp_path / "clamshell",
        MultiBoardShellParams(style="robot", auto_fix_standoff=True),
    )
    assert res.ok
    assert res.total_interference_volume_mm3 == 0.0
    assert all(mq.is_watertight for mq in res.mesh_qualities)


def test_mechanical_bom_and_bridge_multiboard_api(tmp_path: Path) -> None:
    """4. 机械 BOM（含铜柱数量与单换行符 CSV）+ Bridge HTTP 多板端到端测试。"""
    server = create_bridge_server(host="127.0.0.1", port=0, base_out_dir=tmp_path / "bridge_out")
    port = int(server.server_address[1])
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/ui/meta", timeout=5) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        assert meta["version"] == BRIDGE_VERSION

        with urllib.request.urlopen(f"{base}/api/multiboard/demo", timeout=5) as resp:
            demo = json.loads(resp.read().decode("utf-8"))
        assert demo["ok"] is True
        assert len(demo["boards"]) == 2

        req_chk = urllib.request.Request(
            f"{base}/api/multiboard/check",
            data=json.dumps(demo).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_chk, timeout=30) as resp:
            chk = json.loads(resp.read().decode("utf-8"))
        assert chk["ok"] is False  # Demo 故意设 5mm 演示 C1(6.2mm) 碰撞

        demo["auto_fix_standoff"] = True
        req_gen = urllib.request.Request(
            f"{base}/api/multiboard/generate",
            data=json.dumps(demo).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_gen, timeout=90) as resp:
            gen = json.loads(resp.read().decode("utf-8"))
        assert gen["ok"] is True
        vb = gen["viewer_bundle"]
        assert vb and len(vb["parts"]) == 4  # bottom, board_0, board_1, top
        assert any("铜柱" in r["item"] for r in gen["mechanical_bom_rows"])

        csv_bytes = Path(gen["result"]["mechanical_bom_csv"]).read_bytes()
        assert b"\r\r\n" not in csv_bytes

        # 校验 viewer-mesh 能取回 board_0 STL
        with urllib.request.urlopen(
            f"{base}/api/viewer-mesh?token={vb['token']}&part=board_0", timeout=10
        ) as resp:
            stl_bytes = resp.read()
        assert len(stl_bytes) > 500

        # 校验异步 /api/jobs multiboard_shell (回归保护 progress_cb 3 参数签名)
        import time

        job_req = urllib.request.Request(
            f"{base}/api/jobs",
            data=json.dumps({**demo, "kind": "multiboard_shell"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(job_req, timeout=15) as resp:
            assert resp.status == 202
            job_sub = json.loads(resp.read().decode("utf-8"))
        jid = job_sub["job"]["job_id"]
        final_job = None
        for _ in range(120):
            with urllib.request.urlopen(f"{base}/api/jobs/{jid}", timeout=10) as resp:
                jdata = json.loads(resp.read().decode("utf-8"))["job"]
            if jdata["status"] in ("completed", "failed", "cancelled"):
                final_job = jdata
                break
            time.sleep(0.5)
        assert final_job is not None and final_job["status"] == "completed", final_job
        assert final_job["result"]["ok"] is True
    finally:
        server.shutdown()
        server.server_close()
