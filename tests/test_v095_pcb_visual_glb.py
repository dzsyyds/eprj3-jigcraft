"""v0.9.5 测试：彩色 PCB 分色 GLB、真实 3D OBJ+MTL → GLB、缓存与多板叠层视口。"""

from __future__ import annotations

import base64
import io
import json
import threading
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pytest
import trimesh

from jigcraft.bridge_server import _OBJ3D_CACHE, _VIEWER_LOCK, _build_demo_single_board, create_bridge_server
from jigcraft.cad.multiboard import (
    AssemblyIR,
    BoardLayerSpec,
    BoardPose,
    MultiBoardShellParams,
    build_demo_multiboard_payload,
    build_transformed_board_meshes,
    generate_multiboard_enclosure,
)
from jigcraft.cad.pcb_visual import (
    _apply_board_pose_matrix,
    build_colored_pcb_glb,
    build_pcb_viewer_parts,
    build_real_pcb_glb_from_obj_payload,
)
from jigcraft.ir.models import BoardOutline, ComponentRecord, DutIR


def _make_box_obj_mtl_zip_b64(*, y_up: bool = False, scale: float = 1.0) -> str:
    """构造带真实 MTL 材质配色的多部件 OBJ+MTL ZIP（含 PCB、U1、J1、C1、D1）。"""
    mtl = "\n".join(
        [
            "newmtl mat_pcb",
            "Kd 0.08 0.42 0.26",
            "Ks 0.10 0.10 0.10",
            "Ns 32",
            "newmtl mat_ic",
            "Kd 0.14 0.16 0.20",
            "Ks 0.15 0.15 0.15",
            "Ns 28",
            "newmtl mat_usb",
            "Kd 0.80 0.84 0.88",
            "Ks 0.85 0.85 0.85",
            "Ns 96",
            "newmtl mat_cap",
            "Kd 0.25 0.50 0.85",
            "Ks 0.70 0.70 0.70",
            "Ns 80",
            "newmtl mat_led",
            "Kd 0.98 0.86 0.25",
            "Ks 0.20 0.20 0.20",
            "Ns 64",
        ]
    )

    verts: list[tuple[float, float, float]] = []
    obj_lines = ["mtllib board.mtl"]

    def _add_box(name: str, mat_name: str, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> None:
        base = len(verts) + 1
        pts = [
            (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
        ]
        obj_lines.append(f"o {name}")
        obj_lines.append(f"usemtl {mat_name}")
        for x, y, z in pts:
            if y_up:
                # Inverse of (x, y, z) -> (x, -z, y): (x, z, -y)
                px, py, pz = x * scale, z * scale, -y * scale
            else:
                px, py, pz = x * scale, y * scale, z * scale
            verts.append((px, py, pz))
            obj_lines.append(f"v {px:.4f} {py:.4f} {pz:.4f}")
        faces = [
            (0, 2, 1), (0, 3, 2),  # bottom
            (4, 5, 6), (4, 6, 7),  # top
            (0, 1, 5), (0, 5, 4),  # front
            (2, 3, 7), (2, 7, 6),  # back
            (0, 4, 7), (0, 7, 3),  # left
            (1, 2, 6), (1, 6, 5),  # right
        ]
        for a, b, c in faces:
            obj_lines.append(f"f {base + a} {base + b} {base + c}")

    _add_box("Board_PCB", "mat_pcb", 0.0, 0.0, 0.0, 60.0, 40.0, 1.6)
    _add_box("U1_ESP32", "mat_ic", 23.0, 13.0, 1.6, 37.0, 27.0, 4.8)
    _add_box("J1_TYPEC", "mat_usb", 0.0, 15.5, 1.6, 6.5, 24.5, 4.9)
    _add_box("C1_ELEC", "mat_cap", 12.0, 22.0, 1.6, 20.0, 30.0, 7.8)
    _add_box("D1_LED", "mat_led", 48.5, 19.0, 1.6, 51.5, 21.0, 2.7)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("board.mtl", mtl)
        zf.writestr("board.obj", "\n".join(obj_lines))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _http_json(url: str, payload: dict | None = None, timeout: int = 90) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _http_raw(url: str, timeout: int = 30) -> tuple[int, bytes, str]:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.status, resp.read(), resp.headers.get("Content-Type", "")


def test_colored_pcb_glb_materials_and_axes(tmp_path: Path) -> None:
    dut = _build_demo_single_board()
    out = tmp_path / "pcb_colored.glb"
    res = build_colored_pcb_glb(dut, out)
    assert res is not None and res.exists()
    raw = res.read_bytes()
    assert raw[:4] == b"glTF"

    scene = trimesh.load(str(res), force="scene", process=False)
    assert isinstance(scene, trimesh.Scene)
    assert len(scene.geometry) >= 5  # board, pads, ic, electrolytic, connector, led

    # 验证 PBR 材质色彩各不相同（非单色全绿）
    colors = set()
    for g in scene.geometry.values():
        mat = getattr(g.visual, "material", None)
        if mat is not None and getattr(mat, "baseColorFactor", None) is not None:
            rgba = tuple(int(v) for v in np.asarray(mat.baseColorFactor).flatten()[:3])
            colors.add(rgba)
    assert len(colors) >= 5

    # 验证 Z 轴范围与 DutIR 一致（无 Y-up/Z-up 轴交换）
    b0, b1 = scene.bounds
    assert abs(b0[0] - 0.0) < 0.2 and abs(b1[0] - 60.0) < 0.2
    assert abs(b0[1] - 0.0) < 0.2 and abs(b1[1] - 40.0) < 0.2
    assert b0[2] <= 0.1 and abs(b1[2] - (1.6 + 6.2)) < 0.25


@pytest.mark.parametrize("y_up,scale", [(False, 1.0), (True, 1.0 / 0.0254)])
def test_real_pcb_glb_from_obj_mtl_zip(tmp_path: Path, y_up: bool, scale: float) -> None:
    dut = _build_demo_single_board()
    zip_b64 = _make_box_obj_mtl_zip_b64(y_up=y_up, scale=scale)
    parts, has_real = build_pcb_viewer_parts(dut, tmp_path, obj_zip_b64=zip_b64)
    assert has_real is True
    assert len(parts) == 2

    pcb_part = parts[0]
    env_part = parts[1]
    assert pcb_part[0] == "pcb" and pcb_part[7] == "glb" and pcb_part[8] is True
    assert env_part[0] == "pcb_env" and env_part[7] == "glb" and env_part[8] is False

    scene = trimesh.load(str(pcb_part[4]), force="scene", process=False)
    b0, b1 = scene.bounds
    assert abs((b1[0] - b0[0]) - 60.0) < 0.4
    assert abs((b1[1] - b0[1]) - 40.0) < 0.4
    assert abs(b0[2] - 0.0) < 0.2
    assert abs(b1[2] - (1.6 + 6.2)) < 0.4

    # 验证保留了多种 MTL 颜色（绿色 PCB、深灰 IC、银色 USB、蓝色电容、黄色 LED）
    colors = set()
    for g in scene.geometry.values():
        mat = getattr(g.visual, "material", None)
        if mat is not None and getattr(mat, "baseColorFactor", None) is not None:
            rgb = tuple(int(round(v / 16)) for v in np.asarray(mat.baseColorFactor).flatten()[:3])
            colors.add(rgb)
    assert len(colors) >= 4


def test_real_pcb_glb_plain_obj_and_corrupt_fallback(tmp_path: Path) -> None:
    dut = _build_demo_single_board()
    plain_obj = "\n".join(
        [
            "o U1_MCU",
            "v 23 13 1.6",
            "v 37 13 1.6",
            "v 37 27 1.6",
            "v 23 27 1.6",
            "v 23 13 4.8",
            "v 37 13 4.8",
            "v 37 27 4.8",
            "v 23 27 4.8",
            "f 1 3 2",
            "f 1 4 3",
            "f 5 6 7",
            "f 5 7 8",
            "f 1 2 6",
            "f 1 6 5",
        ]
    )
    out_plain = tmp_path / "plain.glb"
    res_plain = build_real_pcb_glb_from_obj_payload(dut, out_plain, obj_text=plain_obj)
    assert res_plain is not None and res_plain.exists()
    sc = trimesh.load(str(res_plain), force="scene", process=False)
    assert len(sc.geometry) >= 2  # 自动补了基板 + U1

    # 损坏 OBJ 优雅回退为分色 GLB
    parts, has_real = build_pcb_viewer_parts(dut, tmp_path / "bad", obj_text="not a valid obj file")
    assert has_real is False
    assert len(parts) == 1 and parts[0][7] == "glb" and parts[0][4].read_bytes()[:4] == b"glTF"


def test_apply_board_pose_matrix_matches_multiboard() -> None:
    dut = _build_demo_single_board()
    pose = BoardPose(dx_mm=12.5, dy_mm=-4.0, z_offset_mm=10.2, rot_z_deg=90.0, flip_180=True)
    _, comp_ms, _ = build_transformed_board_meshes(dut, pose)
    u1_ref = next(m for nm, _, m in comp_ms if nm == "U1")

    u1_comp = next(c for c in dut.components if c.designator == "U1")
    from jigcraft.cad.interference import _build_component_mesh

    local_m = _build_component_mesh(u1_comp.bbox_mm, u1_comp.side, float(dut.outline.thickness_mm), u1_comp.height_mm)
    local_m.apply_transform(_apply_board_pose_matrix(dut, pose))

    assert np.allclose(local_m.bounds, u1_ref.bounds, atol=1e-2)


def test_bridge_gen_form_glb_cache_and_multiboard_glb(tmp_path: Path) -> None:
    with _VIEWER_LOCK:
        _OBJ3D_CACHE.clear()

    server = create_bridge_server(host="127.0.0.1", port=0, base_out_dir=tmp_path)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        dut = _build_demo_single_board()
        zip_b64 = _make_box_obj_mtl_zip_b64()
        snap_with_obj = dut.model_dump()
        snap_with_obj["pcbUuid"] = "pcb-v095-cache-test"
        snap_with_obj["obj3DZipBase64"] = zip_b64

        st, res1 = _http_json(
            f"{base}/api/gen-form",
            {
                "snapshot": snap_with_obj,
                "style": "robot",
                "optimize_print_orientation": False,
                "output_dir": str(tmp_path / "f1"),
            },
        )
        assert st == 200
        vb1 = res1["viewer_bundle"]
        assert vb1["has_real_3d"] is True
        by_key = {p["key"]: p for p in vb1["parts"]}
        assert by_key["pcb"]["format"] == "glb"
        assert by_key["pcb"]["default_visible"] is True
        assert by_key["pcb_env"]["format"] == "glb"
        assert by_key["pcb_env"]["default_visible"] is False

        st_m, raw_glb, ctype = _http_raw(f"{base}/api/viewer-mesh?token={vb1['token']}&part=pcb")
        assert st_m == 200 and raw_glb[:4] == b"glTF" and "gltf" in ctype

        # 第二次不传 obj3DZipBase64（同 pcbUuid）应命中后端缓存
        snap_cached = dut.model_dump()
        snap_cached["pcbUuid"] = "pcb-v095-cache-test"
        st2, res2 = _http_json(
            f"{base}/api/gen-form",
            {
                "snapshot": snap_cached,
                "style": "robot",
                "optimize_print_orientation": False,
                "output_dir": str(tmp_path / "f2"),
            },
        )
        assert st2 == 200 and res2["viewer_bundle"]["has_real_3d"] is True

        # 多板叠层返回 board_0/board_1 为 GLB，且总数保持 4
        demo = build_demo_multiboard_payload()
        demo["auto_fix_standoff"] = True
        st_mb, mb = _http_json(f"{base}/api/multiboard/generate", demo)
        assert st_mb == 200 and mb["ok"] is True
        vb_mb = mb["viewer_bundle"]
        assert len(vb_mb["parts"]) == 4
        b0 = next(p for p in vb_mb["parts"] if p["key"] == "board_0")
        assert b0["format"] == "glb"
        st_b0, raw_b0, _ = _http_raw(f"{base}/api/viewer-mesh?token={vb_mb['token']}&part=board_0")
        assert st_b0 == 200 and raw_b0[:4] == b"glTF"
    finally:
        server.shutdown()
        server.server_close()
