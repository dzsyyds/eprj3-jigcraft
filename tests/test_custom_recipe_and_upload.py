"""方案 C (MVP v0.5.0) 自由定制配方解析、参数化真 CAD 积木与本地网格 Base64 上传测试。"""

from __future__ import annotations

import base64
import json
import threading
import urllib.request
from pathlib import Path

from jigcraft.bridge_server import create_bridge_server
from jigcraft.cad.custom_recipe import CustomShellRecipe, TopCutoutSpec, parse_prompt_to_recipe
from jigcraft.cad.form_shell import FormShellParams, build_parametric_form_shell
from jigcraft.ir.models import DutIR

ROOT = Path(__file__).resolve().parents[1]
TC01_IR = ROOT / "examples" / "tc01_555_breathing_led" / "dut_ir.json"
TC02_IR = ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"
REPLAY_GLB = ROOT / "examples" / "tc06_ai_prompt_enclosure" / "raw_ai_shell.glb"


def _http_json(url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _sample_snapshot() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "projectName": "CustomRecipeBoard",
        "outlines": [[0, 0, 1800, 0, 1800, 1200, 0, 1200]],
        "components": [
            {
                "primitiveId": "c1",
                "designator": "U1",
                "name": "MCU",
                "footprint": "SOIC-8",
                "layer": 1,
                "x": 900,
                "y": 600,
                "rotation": 0,
            }
        ],
        "pads": [
            {
                "primitiveId": "p1",
                "componentId": "c1",
                "designator": "U1",
                "padNumber": "1",
                "net": "VCC",
                "layer": 2,
                "x": 850,
                "y": 600,
                "rotation": 0,
                "pad": ["RECT", 40, 40],
                "hole": None,
                "metallization": True,
                "padType": 1,
            }
        ],
        "vias": [],
    }


def test_parse_prompt_to_recipe_rules_zh_and_en() -> None:
    zh = parse_prompt_to_recipe("八角形桌面壳，壁挂耳，防滑条纹，刻字 '555-LED'，屏幕窗 22x14，M2热熔螺母，加散热")
    assert zh.source == "rules"
    assert zh.recipe.body_shape == "octagon"
    assert zh.recipe.mount_feature == "wall_ears"
    assert zh.recipe.ornament == "ribbed_sides"
    assert zh.recipe.top_engrave_text == "555-LED"
    assert len(zh.recipe.top_cutouts) == 1
    assert zh.recipe.top_cutouts[0].width_mm == 22.0
    assert zh.recipe.top_cutouts[0].height_mm == 14.0
    assert zh.fastener_type == "m2_insert"
    assert zh.vent_grille is True

    en = parse_prompt_to_recipe("sloped console 22 deg with desk feet and cat ears, snap fit")
    assert en.recipe.body_shape == "sloped_console"
    assert en.recipe.slope_deg == 22.0
    assert en.recipe.mount_feature == "desk_feet"
    assert en.recipe.ornament == "cat_ears"
    assert en.fastener_type == "snap_fit"


def test_custom_recipe_parametric_variants(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json(TC01_IR.read_text(encoding="utf-8"))

    # 1. 八角工业盒 + 壁挂耳 + 顶盖凹刻文字
    oct_res = build_parametric_form_shell(
        dut,
        tmp_path / "oct",
        FormShellParams(
            style="custom",
            fastener_type="m2_insert",
            custom_recipe=CustomShellRecipe(
                body_shape="octagon",
                mount_feature="wall_ears",
                ornament="ribbed_sides",
                top_engrave_text="JIG-555",
            ),
        ),
    )
    assert oct_res.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in oct_res.parts)
    assert Path(oct_res.assembly_step).exists()

    # 2. 斜面桌面控制台 + 四角脚垫 + 矩形屏幕窗
    slope_res = build_parametric_form_shell(
        dut,
        tmp_path / "slope",
        FormShellParams(
            style="custom",
            fastener_type="pin",
            custom_recipe=CustomShellRecipe(
                body_shape="sloped_console",
                slope_deg=18.0,
                mount_feature="desk_feet",
                top_cutouts=[TopCutoutSpec(shape="rect", width_mm=18.0, height_mm=10.0)],
            ),
        ),
    )
    assert slope_res.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in slope_res.parts)

    # 3. 跑道胶囊 + 双猫耳 + 挂绳孔
    cap_res = build_parametric_form_shell(
        dut,
        tmp_path / "capsule",
        FormShellParams(
            style="custom",
            fastener_type="pin",
            custom_recipe=CustomShellRecipe(
                body_shape="capsule",
                mount_feature="lanyard_loop",
                ornament="cat_ears",
            ),
        ),
    )
    assert cap_res.total_interference_volume_mm3 == 0.0
    assert all(p.is_watertight for p in cap_res.parts)


def test_bridge_v050_parse_custom_and_mesh_upload(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, h = _http_json(f"{base}/health")
        assert st == 200
        assert h["version"] == __import__("jigcraft").__version__
        assert "/api/parse-recipe" in h["endpoints"]

        st, parsed = _http_json(f"{base}/api/parse-recipe", {"prompt": "八角形，壁挂耳，刻字 TEST"})
        assert st == 200
        assert parsed["ok"] is True
        assert parsed["recipe"]["body_shape"] == "octagon"

        st, form = _http_json(
            f"{base}/api/gen-form",
            {
                "snapshot": _sample_snapshot(),
                "style": "custom",
                "custom_recipe": parsed["recipe"],
                "output_dir": str(tmp_path / "custom_form"),
            },
        )
        assert st == 200
        assert form["ok"] is True
        assert form["interference_mm3"] == 0.0

        glb_b64 = base64.b64encode(REPLAY_GLB.read_bytes()).decode("ascii")
        st, up = _http_json(
            f"{base}/api/ai-shell",
            {
                "snapshot": _sample_snapshot(),
                "mesh_file_b64": glb_b64,
                "mesh_filename": "my_custom_cat.glb",
                "rotate_z_deg": 90,
                "auto_parting_z": True,
                "output_dir": str(tmp_path / "uploaded_ai"),
            },
        )
        assert st == 200
        assert up["provider"] == "file"
        assert up["interference_mm3"] == 0.0
        assert len(up["preview_png_b64"]) > 1000
        assert (tmp_path / "uploaded_ai" / "upload_my_custom_cat.glb").exists()
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_mcp_v05_parse_and_custom_form_tools(tmp_path: Path) -> None:
    import asyncio

    from jigcraft import mcp_server

    tools = asyncio.run(mcp_server.mcp.list_tools())
    tool_names = {t.name for t in tools}
    assert "parse_recipe_tool" in tool_names
    assert len(tool_names) >= 11

    parsed = mcp_server.parse_recipe_tool("20度斜面控制台，带猫耳和壁挂耳，刻字 TEST")
    assert parsed["recipe"]["body_shape"] == "sloped_console"
    assert parsed["recipe"]["slope_deg"] == 20.0
    assert parsed["recipe"]["ornament"] == "cat_ears"
    assert parsed["recipe"]["mount_feature"] == "wall_ears"
    assert parsed["recipe"]["top_engrave_text"] == "TEST"

    form_res = mcp_server.generate_form_shell_tool(
        dut_ir_path=str(TC02_IR),
        output_dir=str(tmp_path / "mcp_custom_form"),
        style="custom",
        custom_recipe=parsed["recipe"],
        optimize_print_orientation=False,
    )
    assert form_res["ok"] is True, form_res["warnings"]
    assert form_res["total_interference_volume_mm3"] == 0.0
