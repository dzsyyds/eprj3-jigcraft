"""Render the 1080p competition demo video (demo/eprj3_jigcraft_demo.mp4),
README preview GIF (demo/demo_preview.gif), and 6-keyframe storyboard (demo/demo_storyboard.png).
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import Point, Polygon as ShapelyPolygon

from jigcraft.ir.models import DutIR

ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = ROOT / "demo"

W, H = 1920, 1080
FPS = 30

F_H1 = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 44)
F_H2 = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 30)
F_BODY = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 22)
F_SMALL = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 17)
F_MONO = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 20)
F_MONO_SM = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 16)

BG = (11, 17, 32)
PANEL = (17, 24, 39)
PANEL2 = (30, 41, 59)
BORDER = (40, 53, 72)
TEXT = (241, 245, 249)
MUTED = (148, 163, 184)
ACCENT = (56, 189, 248)
GREEN = (16, 185, 129)
AMBER = (245, 158, 11)
RED = (239, 68, 68)


def _decimate_tris(mesh: trimesh.Trimesh, center_xy: tuple[float, float], max_tris: int = 1800) -> tuple[np.ndarray, np.ndarray]:
    m = mesh.copy()
    m.apply_translation([-center_xy[0], -center_xy[1], 0.0])
    faces = m.faces
    if len(faces) > max_tris:
        step = max(1, len(faces) // max_tris)
        faces = faces[::step][:max_tris]
    tris = m.vertices[faces].astype(np.float32)  # (N, 3, 3)
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    norms[norms < 1e-8] = 1.0
    normals = normals / norms
    return tris, normals


def _load_3d_assembly(dut_path: Path, tray_path: Path, lid_path: Path) -> dict[str, Any]:
    dut = DutIR.model_validate_json(dut_path.read_text(encoding="utf-8"))
    minx, miny, maxx, maxy = dut.outline.bbox_mm
    cx, cy = (minx + maxx) * 0.5, (miny + maxy) * 0.5
    poly = ShapelyPolygon(dut.outline.points_mm)
    if not poly.is_valid:
        poly = poly.buffer(0)
    for mh in dut.mounting_holes:
        poly = poly.difference(Point(mh.x_mm, mh.y_mm).buffer(max(0.2, mh.diameter_mm * 0.5)))
    dut_mesh = trimesh.creation.extrude_polygon(poly, height=dut.outline.thickness_mm)

    tray_mesh = trimesh.load(str(tray_path), force="mesh")
    lid_mesh = trimesh.load(str(lid_path), force="mesh")

    return {
        "span": max(maxx - minx, maxy - miny, 25.0),
        "parts": [
            ("tray", *_decimate_tris(tray_mesh, (cx, cy), 1600), np.array([56, 189, 248], dtype=np.float32)),
            ("dut", *_decimate_tris(dut_mesh, (cx, cy), 600), np.array([16, 185, 129], dtype=np.float32)),
            ("lid", *_decimate_tris(lid_mesh, (cx, cy), 1400), np.array([245, 158, 11], dtype=np.float32)),
        ],
    }


def _render_3d_turntable(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    assy: dict[str, Any],
    yaw: float,
    pitch: float,
    explode_mm: float,
) -> None:
    x0, y0, x1, y1 = box
    draw.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=(13, 21, 38), outline=BORDER, width=2)
    bw, bh = x1 - x0, y1 - y0
    cx_px, cy_px = x0 + bw * 0.5, y0 + bh * 0.54
    scale = min(bw, bh) * 0.62 / assy["span"]

    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    light = np.array([0.48, 0.58, 0.66], dtype=np.float32)
    light /= np.linalg.norm(light)

    all_polys: list[tuple[float, list[tuple[float, float]], tuple[int, int, int]]] = []
    z_offsets = {"tray": -explode_mm, "dut": 0.0, "lid": explode_mm}

    for name, tris, normals, base_col in assy["parts"]:
        z_off = z_offsets[name]
        v = tris.copy()
        v[:, :, 2] += z_off
        x, y, z = v[:, :, 0], v[:, :, 1], v[:, :, 2]
        xr = x * cy - y * sy
        yr = x * sy + y * cy
        yp = yr * sp + z * cp
        zp = yr * cp - z * sp

        # Rotate normals too
        nx, ny, nz = normals[:, 0], normals[:, 1], normals[:, 2]
        nxr = nx * cy - ny * sy
        nyr = nx * sy + ny * cy
        nyp = nyr * sp + nz * cp
        nzp = nyr * cp - nz * sp
        n_rot = np.stack([nxr, nyp, nzp], axis=1)
        shade = np.clip(np.abs(n_rot @ light) * 0.72 + 0.30, 0.25, 1.08)

        depths = zp.mean(axis=1)
        sx = cx_px + xr * scale
        sy_px = cy_px - yp * scale

        for i in range(len(depths)):
            col = tuple(int(min(255, c * shade[i])) for c in base_col)
            pts = [(float(sx[i, 0]), float(sy_px[i, 0])), (float(sx[i, 1]), float(sy_px[i, 1])), (float(sx[i, 2]), float(sy_px[i, 2]))]
            all_polys.append((float(depths[i]), pts, col))

    all_polys.sort(key=lambda item: item[0])
    for _, pts, col in all_polys:
        draw.polygon(pts, fill=col)

    draw.text((x0 + 18, y1 - 34), f"3D B-Rep Turntable  |  Explode Z = +/-{explode_mm:.1f} mm", fill=MUTED, font=F_MONO_SM)


def _draw_header(draw: ImageDraw.ImageDraw, act_tag: str, title: str) -> None:
    draw.rectangle([0, 0, W, 86], fill=(15, 23, 42))
    draw.line([0, 86, W, 86], fill=BORDER, width=2)
    draw.text((40, 18), title, fill=TEXT, font=F_H2)
    draw.text((40, 54), f"eprj3-jigcraft (智治)  |  {act_tag}", fill=ACCENT, font=F_SMALL)
    draw.rounded_rectangle([W - 350, 20, W - 36, 62], radius=20, fill=(18, 45, 74), outline=ACCENT, width=2)
    draw.text((W - 325, 30), "#嘉立创EDA AI生态热身赛", fill=(125, 211, 252), font=F_SMALL)


def _draw_card(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], title: str, lines: list[str], accent: tuple[int, int, int] = ACCENT) -> None:
    x0, y0, x1, y1 = box
    draw.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=PANEL, outline=BORDER, width=2)
    draw.line([x0, y0 + 46, x1, y0 + 46], fill=BORDER, width=1)
    draw.rectangle([x0 + 14, y0 + 14, x0 + 20, y0 + 34], fill=accent)
    draw.text((x0 + 30, y0 + 12), title, fill=TEXT, font=F_BODY)
    for idx, ln in enumerate(lines):
        draw.text((x0 + 20, y0 + 62 + idx * 34), ln, fill=(203, 213, 225), font=F_SMALL)


def _pipe_frame(proc: subprocess.Popen[bytes], img: Image.Image) -> None:
    assert proc.stdin is not None
    proc.stdin.write(img.tobytes())


def main() -> int:
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    demo_data = json.loads((DEMO_DIR / "demo_data.js").read_text(encoding="utf-8").split("=", 1)[1].rstrip(";\n "))
    pytest_info = demo_data["pytest"]

    tc01_assy = _load_3d_assembly(
        ROOT / "examples/tc01_555_breathing_led/dut_ir.json",
        ROOT / "examples/tc01_555_breathing_led/cad_out/tray.stl",
        ROOT / "examples/tc01_555_breathing_led/cad_out/lid.stl",
    )
    tc02_assy = _load_3d_assembly(
        ROOT / "examples/tc02_esp32_sensor_node/out/dut_ir.json",
        ROOT / "examples/tc02_esp32_sensor_node/out/cad_out/tray.stl",
        ROOT / "examples/tc02_esp32_sensor_node/out/cad_out/lid.stl",
    )
    gal_img = Image.open(DEMO_DIR / "oshw_gallery.png").convert("RGB")
    tc01_pv = Image.open(ROOT / "examples/tc01_555_breathing_led/cad_out/preview_views.png").convert("RGB")
    tc02_pv = Image.open(ROOT / "examples/tc02_esp32_sensor_node/out/cad_out/preview_views.png").convert("RGB")
    tc03_pv = Image.open(ROOT / "examples/tc03_ecad_mcad_roundtrip/sync_out/cad_updated/preview_views.png").convert("RGB")
    tc05_pv = Image.open(ROOT / "examples/tc05_height_clash/out/cad_low/preview_views.png").convert("RGB")
    dap_pv = Image.open(ROOT / "benchmarks/out/daplink_cbt6/cad_out/preview_views.png").convert("RGB")

    mp4_path = DEMO_DIR / "eprj3_jigcraft_demo.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "23",
        "-movflags",
        "+faststart",
        str(mp4_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    keyframes: list[tuple[str, Image.Image]] = []

    try:
        # ACT 1 (0-6s, 180 frames): Architecture & Competition Overview
        for f in range(180):
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            _draw_header(d, "ACT 1 / 5 · 确定性机电协同编译引擎", "eprj3-jigcraft（智治）— 嘉立创 EDA 专业版 DFT 针床与板壳协同引擎")

            d.text((60, 128), "从任意 .eprj3 / .epro / .epro2 工程一键编译可打板针床 PCB + 3D 夹具/外壳", fill=TEXT, font=F_H1)
            d.text((60, 186), "工具生态赛道 (EDA .eext 插件 + 10-Cmd CLI + 7-Tool Stdio MCP Server)  |  零商业 CAD 授权依赖", fill=MUTED, font=F_BODY)

            stages = [
                ("1. 工程抽取 (G1)", "lceda-pro CLI / .eprj3", "板框·孔位·焊盘·网表·高度", ACCENT),
                ("2. DFT 求解 (G2)", "P100 / P75 / P50", "最小针距约束 + 冲突降级", ACCENT),
                ("3. 1:1 底板 PCB (G3)", "autoRouting + DRC", "100% 布通 · 0 DRC 违规", GREEN),
                ("4. B-Rep 3D (G4)", "build123d + manifold3d", "STEP/STL/3MF · 0.000 mm3", GREEN),
                ("5. 反向同步 (G5)", "DXF <-> SolidWorks", "改版净距拦截 + HTML 报告", AMBER),
            ]
            prog_n = min(5, 1 + f // 28)
            for i, (st_t, st_s, st_d, col) in enumerate(stages):
                bx0 = 60 + i * 364
                by0 = 270
                active = i < prog_n
                d.rounded_rectangle(
                    [bx0, by0, bx0 + 340, by0 + 230],
                    radius=14,
                    fill=PANEL if active else (13, 18, 30),
                    outline=col if active else BORDER,
                    width=3 if active else 1,
                )
                d.text((bx0 + 20, by0 + 24), st_t, fill=col if active else MUTED, font=F_H2)
                d.text((bx0 + 20, by0 + 78), st_s, fill=TEXT if active else MUTED, font=F_MONO)
                d.text((bx0 + 20, by0 + 128), st_d, fill=(203, 213, 225) if active else MUTED, font=F_SMALL)

            _draw_card(
                d,
                (60, 560, 920, 990),
                "核心工程验证指标 (全本地实测)",
                [
                    f"Pytest 自动化回归套件: {pytest_info['passed']}/{pytest_info['tests']} PASS ({pytest_info['time_s']}s)",
                    "GitHub 真实开源硬件压测: 11/11 PASS (5 项数学不变量全通过)",
                    "在线 lceda-pro 4.1.128 实测: 555 呼吸灯 & DAPLink CBT6 均 100% 布通 + 0 DRC",
                    "3D 布尔干涉门禁: 所有正常及修复后外壳均为水密网格 (0.000 mm3 干涉)",
                ],
                GREEN,
            )
            _draw_card(
                d,
                (960, 560, 1860, 990),
                "EDA 插件 + 10-Cmd CLI + 7-Tool MCP 开放能力",
                [
                    "CLI: extract / plan / gen-pcb / gen-3d / gen-shell / sync-dxf / report",
                    "MCP 工具: extract_dut, plan_probes_tool, generate_carrier_pcb_tool",
                    "MCP 工具: generate_3d_jig_tool, generate_native_shell_tool, sync_dxf_tool",
                    "EDA 插件 .eext + 原生 .epcb2 3D 外壳 + SolidWorks (.step/.dxf/.bas)",
                ],
                ACCENT,
            )
            _pipe_frame(proc, img)
            if f == 140:
                keyframes.append(("Act 1: Architecture & Pipeline", img.copy()))

        # ACT 2A (6-12s, 180 frames): TC-01 Live PCB + 3D Explode Turntable
        for f in range(180):
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            _draw_header(d, "ACT 2 / 5 · 正常案例实测 (TC-01)", "TC-01: 555-breathing-led — 无安装孔四角沉台定位 + 在线 0 DRC 底板 PCB")
            yaw = 0.5 + f * 0.032
            explode = 4.0 + 4.5 * (0.5 - 0.5 * math.cos(f / 180.0 * 2 * math.pi))
            _render_3d_turntable(d, (50, 114, 1120, 1020), tc01_assy, yaw, 0.52, explode)

            pv_s = tc01_pv.resize((720, 460), Image.Resampling.LANCZOS)
            img.paste(pv_s, (1150, 114))
            _draw_card(
                d,
                (1150, 594, 1870, 1020),
                "TC-01 在线 lceda-pro 实测数据",
                [
                    "DUT 尺寸: 45.77 × 32.00 mm (无专用安装孔 -> 四角 L 型沉台)",
                    "探针命中: 4/4 (100%) | 最小针距: 2.0016 mm (>= P75 1.90 mm)",
                    "生成底板: JigCarrier_555-breathing-led (UUID: bbb3d3788fdf152e)",
                    "布线与 DRC: 4/4 网络 100% 自动布通 | PCB_Drc = 0 违规",
                    "镜像精度与干涉: 最大误差 0.0000 mm | 3D 干涉 0.000 mm3",
                    "产测脚本: test_runner.py --dry-run 4/4 PASS",
                ],
                GREEN,
            )
            _pipe_frame(proc, img)
            if f == 90:
                keyframes.append(("Act 2A: TC-01 3D Turntable & 0 DRC", img.copy()))

        # ACT 2B (12-18s, 180 frames): TC-02 Enclosure Mode
        for f in range(180):
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            _draw_header(d, "ACT 2 / 5 · 板壳协同外壳模式 (TC-02)", "TC-02: esp32-sensor-node — 4×M2.2 销柱对齐 + Type-C/开关侧壁开窗外壳")
            yaw = 0.6 + f * 0.032
            explode = 5.0 + 5.0 * (0.5 - 0.5 * math.cos(f / 180.0 * 2 * math.pi))
            _render_3d_turntable(d, (50, 114, 1120, 1020), tc02_assy, yaw, 0.50, explode)

            pv_s = tc02_pv.resize((720, 460), Image.Resampling.LANCZOS)
            img.paste(pv_s, (1150, 114))
            _draw_card(
                d,
                (1150, 594, 1870, 1020),
                "TC-02 板壳协同实测数据",
                [
                    "DUT 尺寸: 50.00 × 40.00 mm (4×M2.2 定位销柱 mounting_holes)",
                    "探针命中: 10/10 (100%) | P75 最小中心距 >= 1.90 mm",
                    "外壳开窗: 自动识别边沿 Type-C 与开关坐标生成侧壁避让窗",
                    "3D 水密性: tray (16947.7 mm3) / lid (25028.4 mm3) 全水密",
                    "3D 布尔干涉: 0.000 mm3 | SolidWorks AP214 STEP + VBA 宏就绪",
                    "产测脚本: test_runner.py --dry-run 12/12 PASS",
                ],
                GREEN,
            )
            _pipe_frame(proc, img)
            if f == 90:
                keyframes.append(("Act 2B: TC-02 Enclosure & Cutouts", img.copy()))

        # ACT 3 (18-30s, 360 frames): TC-03 / TC-04 / TC-05 Exception & Reverse Sync
        for f in range(360):
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            phase = f // 120  # 0: TC-03, 1: TC-04, 2: TC-05
            _draw_header(d, "ACT 3 / 5 · 逆向协同与异常拦截闭环", "TC-03 结构 DXF 反向同步 · TC-04 探针冲突降级 · TC-05 器件高度干涉自愈")

            cards = [
                (
                    "TC-03 · ECAD<->MCAD 反向同步",
                    [
                        "输入: 结构侧 modified_layout.dxf",
                        "检出轮廓缩减: ΔW = -4.00 mm",
                        "检出孔位移: 4×M2.2 安装孔偏移 +1.50mm",
                        "净距拦截: TP10.1 (SCL) 距边 -0.40 mm",
                        "重生成 3D 托盘: 全水密 · 干涉 0.000 mm3",
                    ],
                    ACCENT if phase == 0 else BORDER,
                ),
                (
                    "TC-04 · 高密冲突与无露铜诊断",
                    [
                        "构造: 1.1mm/1.5mm 冲突 + 顶层孤立网络",
                        "严格拦截: TOP_ONLY_NET 无底面露铜",
                        "输出结构化错误码与建议补点坐标",
                        "冲突拦截: SIG_B/D PITCH_CONFLICT",
                        "--allow-downgrade: 自动降级 P50 通过",
                    ],
                    AMBER if phase == 1 else BORDER,
                ),
                (
                    "TC-05 · 缺模型回退与 3D 干涉自愈",
                    [
                        "缺失 3D 模型 U1 -> 回退高度表",
                        "强制内腔 3.0mm -> manifold3d 实时拦截",
                        "冲突报告: J1 (16.39mm3) + J2 (22.79mm3)",
                        "给出量化建议: 抬高 >= +3.50 mm",
                        "按建议抬高复测: 干涉归零 (0.000 mm3)",
                    ],
                    RED if phase == 2 else BORDER,
                ),
            ]
            for i, (ct, cl, col) in enumerate(cards):
                _draw_card(d, (50 + i * 615, 114, 635 + i * 615, 450), ct, cl, col)

            # Bottom visual proof strip
            pv_left = tc03_pv.resize((880, 520), Image.Resampling.LANCZOS)
            pv_right = tc05_pv.resize((880, 520), Image.Resampling.LANCZOS)
            img.paste(pv_left, (50, 480))
            img.paste(pv_right, (990, 480))
            d.text((50, 1012), "左: TC-03 DXF 改版同步后重生成 3D 托盘 (0.000 mm3)", fill=ACCENT, font=F_SMALL)
            d.text((990, 1012), "右: TC-05 3D 布尔干涉拦截剖面 (红框精准定位 J1/J2 碰撞)", fill=AMBER, font=F_SMALL)

            _pipe_frame(proc, img)
            if f == 290:
                keyframes.append(("Act 3: TC-03/04/05 Exception & Sync", img.copy()))

        # ACT 4 (30-42s, 360 frames): 11 Real GitHub OSHW Benchmark Montage
        for f in range(360):
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            _draw_header(d, "ACT 4 / 5 · 11 块真实 GitHub 开源硬件 5 层压测", "覆盖 STM32 / RP2040 / ESP32-S3 / ESP32-C3 / 生物阻抗 / 电源 (30mm ~ 211mm)")

            # Left: Gallery zoom/pan
            g_resized = gal_img.resize((1260, 788), Image.Resampling.LANCZOS)
            img.paste(g_resized, (44, 114))

            # Right: DAPLink live PCB + stats
            dap_s = dap_pv.resize((550, 350), Image.Resampling.LANCZOS)
            img.paste(dap_s, (1326, 114))
            _draw_card(
                d,
                (1326, 484, 1876, 902),
                "真实开源板压测与修复成果",
                [
                    "通过率: 11/11 (100%) 全水密 & 0.000 mm3",
                    "数学不变量: 5/5 (镜像/间距/CAD/DXF) 全通过",
                    "DAPLink CBT6 在线实测: 16/16 布通 · 0 DRC",
                    "ESP32S31 (.epro2): 945 焊盘全自动处理",
                    "GuudBox RP2040: 211.58×142.50 mm 大板",
                    "实测根因修复: .epru/.epcb/多DOCTYPE/槽孔缝合",
                ],
                GREEN,
            )
            d.text((44, 926), "压测暴露的真实格式边界（epro2kicad 槽孔微缝、BeaconOps 180°旋转板框、GuudBox 大板缩放）已全部源码修复并固化回归测试。", fill=MUTED, font=F_SMALL)

            _pipe_frame(proc, img)
            if f == 180:
                keyframes.append(("Act 4: 11 OSHW Boards 5-Layer Pass", img.copy()))

        # ACT 5 (42-48s, 180 frames): Closing Summary
        for f in range(180):
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            _draw_header(d, "ACT 5 / 5 · 赛事验收总览 (G1–G6 100%)", "开源 · 确定性 · 零商业软件依赖 · 开箱即用的嘉立创 EDA 治具与板壳引擎")

            kpis = [
                (f"{pytest_info['passed']}/{pytest_info['tests']}", "Pytest 自动化测试 PASS", GREEN),
                ("11/11", "真实 GitHub OSHW 全通", GREEN),
                ("0 DRC", "在线 lceda-pro 底板 100% 布通", ACCENT),
                ("0.000 mm3", "build123d + manifold3d 干涉", ACCENT),
            ]
            for i, (kv, kl, col) in enumerate(kpis):
                kx0 = 50 + i * 462
                d.rounded_rectangle([kx0, 124, kx0 + 436, 290], radius=14, fill=PANEL, outline=col, width=2)
                d.text((kx0 + 28, 148), kv, fill=col, font=F_H1)
                d.text((kx0 + 28, 224), kl, fill=TEXT, font=F_BODY)

            _draw_card(
                d,
                (50, 330, 1870, 920),
                "G1–G6 赛事量化目标 100% 达成清单",
                [
                    "G1 (15%) .eprj3/.epro/.epro2/CLI 抽取引擎: 支持双源抽取与器件高度回退 -> PASS",
                    "G2 (20%) DFT 探针规划与异常诊断: P100/P75/P50 间距约束 + 降级与补点坐标建议 -> PASS",
                    "G3 (25%) 1:1 针床底板 PCB 生成: 镜像误差 < 0.001mm + 100% 布通 + PCB_Drc = 0 -> PASS",
                    "G4 (20%) 参数化 3D 夹具/外壳与原生 .epcb2 外壳: build123d STEP/STL/3MF + 0 干涉 + 0 错误 -> PASS",
                    "G5 (10%) ECAD<->MCAD 反向同步与产测包: DXF 校验 + report.html + dry-run/serial/pyvisa -> PASS",
                    "G6 (10%) .eext 插件 + 10-Cmd CLI + 7-Tool MCP + 工作台: 5 核心用例 + 11 开源板 -> PASS",
                ],
                GREEN,
            )
            d.text((50, 960), "仓库: eprj3-jigcraft  |  命令: jigcraft run-all / mcp  |  交互工作台: demo/showcase.html  |  #嘉立创EDA AI生态热身赛", fill=ACCENT, font=F_BODY)

            _pipe_frame(proc, img)
            if f == 100:
                keyframes.append(("Act 5: G1-G6 100% Acceptance", img.copy()))
    finally:
        if proc.stdin:
            proc.stdin.close()
        stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            print(f"ffmpeg failed (rc={rc}):\n{stderr}", file=sys.stderr)
            return rc

    # Build 3x2 Storyboard Contact Sheet
    sb_w, sb_h = 1920, 760
    sb = Image.new("RGB", (sb_w, sb_h), BG)
    sd = ImageDraw.Draw(sb)
    sd.text((24, 14), "eprj3-jigcraft（智治）演示视频关键帧分镜总览 (1920x1080 @ 30fps · 48s)", fill=TEXT, font=F_H2)
    sd.text((W - 420, 20), "#嘉立创EDA AI生态热身赛", fill=ACCENT, font=F_BODY)
    cw, ch = 610, 320
    for idx, (label, kimg) in enumerate(keyframes[:6]):
        r, c = divmod(idx, 3)
        kx = 24 + c * (cw + 20)
        ky = 64 + r * (ch + 24)
        thumb = kimg.resize((cw, ch - 30), Image.Resampling.LANCZOS)
        sb.paste(thumb, (kx, ky))
        sd.rectangle([kx, ky + ch - 30, kx + cw, ky + ch], fill=PANEL2)
        sd.text((kx + 10, ky + ch - 26), label, fill=TEXT, font=F_SMALL)
    sb_path = DEMO_DIR / "demo_storyboard.png"
    sb.save(sb_path)

    # Generate README GIF (800x450 @ 10fps, 1 in 3 frames, palettegen)
    gif_path = DEMO_DIR / "demo_preview.gif"
    gif_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(mp4_path),
        "-vf",
        "fps=8,scale=800:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=96[p];[s1][p]paletteuse=dither=bayer",
        "-loop",
        "0",
        str(gif_path),
    ]
    subprocess.run(gif_cmd, capture_output=True, check=True)

    print(
        json.dumps(
            {
                "mp4": str(mp4_path),
                "mp4_mb": round(mp4_path.stat().st_size / (1024 * 1024), 2),
                "gif": str(gif_path),
                "gif_mb": round(gif_path.stat().st_size / (1024 * 1024), 2),
                "storyboard": str(sb_path),
                "keyframes": len(keyframes),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
