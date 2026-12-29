"""eprj3-jigcraft 标准 stdio MCP Server。

基于 mcp 2.x (MCPServer) 暴露 13 个面向 AI 编程助手的工具：
- extract_dut
- plan_probes_tool
- generate_carrier_pcb_tool
- generate_3d_jig_tool
- generate_native_shell_tool
- generate_form_shell_tool
- generate_ai_shell_tool
- generate_panel_dft_tool
- parse_recipe_tool
- sync_dxf_tool
- build_report_tool
- run_build123d_sandbox_tool
- generate_ai_codegen_shell_tool
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from jigcraft.ai.mesh_providers import MeshGenerationRequest, run_ai_prompt_to_enclosure

from jigcraft.cad.builder_b123d import CadBuildResult, JigParams, export_cad_outputs
from jigcraft.cad.custom_recipe import CustomShellRecipe, parse_prompt_to_recipe
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.interference import InterferenceReport, check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.carrier_pcb import CarrierPcbResult, generate_carrier_pcb
from jigcraft.eda.dxf_sync import sync_dxf_to_lceda
from jigcraft.eda.extractor import extract_from_cli, extract_from_eprj3
from jigcraft.eda.lceda_client import LcedaClient
from jigcraft.eda.native_shell import export_native_shell_epcb2
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg

mcp = MCPServer("eprj3-jigcraft")


def _open_or_reuse_session(client: LcedaClient) -> tuple[str, bool]:
    sessions = [s for s in client.session_list() if s.get("status") != "closed"]
    if sessions:
        return str(sessions[0]["sessionId"]), False
    return client.open_session(headless=False), True


@mcp.tool()
def extract_dut(
    source: str,
    output_path: str,
    project_uuid: str | None = None,
    pcb_uuid: str | None = None,
    fetch_3d_heights: bool = True,
) -> dict[str, Any]:
    """从嘉立创EDA在线会话 ('live') 或离线 .eprj3 文件提取标准化 DutIR JSON。"""
    if source.lower() == "live":
        client = LcedaClient.auto_detect()
        sid, opened = _open_or_reuse_session(client)
        try:
            dut = extract_from_cli(
                client,
                sid,
                project_uuid=project_uuid,
                pcb_uuid=pcb_uuid,
                fetch_3d_heights=fetch_3d_heights,
            )
        finally:
            if opened:
                client.close_session(sid, destroy=True)
    else:
        dut = extract_from_eprj3(source)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dut.model_dump_json(indent=2), encoding="utf-8")
    return {
        "dut_ir_path": str(out),
        "project_name": dut.project_name,
        "width_mm": dut.outline.width_mm,
        "height_mm": dut.outline.height_mm,
        "pad_count": len(dut.pads),
        "net_count": len(dut.nets),
        "mounting_hole_count": len(dut.mounting_holes),
    }


@mcp.tool()
def plan_probes_tool(
    dut_ir_path: str,
    output_path: str,
    probe_type: str = "P75",
    nets: list[str] | None = None,
    allow_vias: bool = False,
    allow_downgrade: bool = False,
    svg_path: str | None = None,
) -> dict[str, Any]:
    """根据 DutIR 规划确定性 DFT 弹簧探针布局并可选输出 2D 镜像叠加 SVG。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    plan = plan_probes(
        dut,
        target_nets=nets,
        probe_type=probe_type,
        allow_vias=allow_vias,
        allow_downgrade=allow_downgrade,
    )
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    svg_written: str | None = None
    if svg_path:
        svg_file = Path(svg_path)
        render_overlay_svg(dut, plan, svg_file)
        svg_written = str(svg_file)

    return {
        "probe_plan_path": str(out),
        "svg_path": svg_written,
        "ok": plan.ok,
        "coverage_ratio": plan.coverage_ratio,
        "probe_count": len(plan.probes),
        "issue_count": len(plan.issues),
        "alignment_strategy": plan.alignment_strategy,
    }


@mcp.tool()
def generate_carrier_pcb_tool(
    dut_ir_path: str,
    probe_plan_path: str,
    output_path: str,
    carrier_name: str | None = None,
    margin_mm: float = 8.0,
    run_autoroute: bool = True,
    outline_mode: str = "polygon",
    breakout_template: str = "header_254",
    enable_gnd_pour: bool = True,
) -> dict[str, Any]:
    """在嘉立创EDA中生成 1:1 镜像针床测试底板 PCB 并执行严格模式 PCB_Drc 校验。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
    client = LcedaClient.auto_detect()
    sid, opened = _open_or_reuse_session(client)
    try:
        res = generate_carrier_pcb(
            client,
            sid,
            dut,
            plan,
            carrier_name=carrier_name,
            margin_mm=margin_mm,
            run_autoroute=run_autoroute,
            outline_mode="rect" if outline_mode == "rect" else "polygon",
            breakout_template=breakout_template if breakout_template in {"header_254", "xh_254", "typec_debug", "bnc_banana"} else "header_254",  # type: ignore[arg-type]
            enable_gnd_pour=enable_gnd_pour,
        )
    finally:
        if opened:
            client.close_session(sid, destroy=True)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(res.model_dump_json(indent=2), encoding="utf-8")
    return res.model_dump()


@mcp.tool()
def generate_3d_jig_tool(
    dut_ir_path: str,
    probe_plan_path: str,
    output_dir: str,
    margin_mm: float = 8.0,
    enclosure_mode: bool = False,
    enclosure_inner_height_mm: float | None = None,
) -> dict[str, Any]:
    """生成参数化 3D 治具/外壳 (STEP/STL/3MF + SolidWorks 协同包) 并执行布尔干涉门禁。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
    params = JigParams(
        margin_mm=margin_mm,
        enclosure_mode=enclosure_mode,
        enclosure_inner_height_mm=enclosure_inner_height_mm,
    )
    out_dir = Path(output_dir)
    # 防止 build123d / ezdxf 调试日志污染 stdio JSON-RPC 通道
    with contextlib.redirect_stdout(sys.stderr):
        cad_res = export_cad_outputs(dut, plan, out_dir, params)
        report = check_interference(
            dut,
            plan,
            cad_res,
            params=params,
            render_png_path=out_dir / "preview_views.png",
        )
        sw_files = export_solidworks_bundle(dut, plan, cad_res, out_dir, params)
    (out_dir / "cad_build.json").write_text(cad_res.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "interference_report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return {
        "ok": report.ok,
        "output_dir": str(out_dir),
        "total_interference_volume_mm3": report.total_interference_volume_mm3,
        "clashes": [c.model_dump() for c in report.clashes],
        "warnings": report.warnings,
        "preview_png": report.preview_png,
        "solidworks": sw_files,
    }


@mcp.tool()
def sync_dxf_tool(
    dut_ir_path: str,
    dxf_path: str,
    output_dir: str,
    live_sync: bool = False,
    clone_name: str | None = None,
    regenerate_3d: bool = True,
) -> dict[str, Any]:
    """执行 ECAD <-> MCAD DXF 反向同步、净距校验与可选 lceda-pro PCB 同步。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    with contextlib.redirect_stdout(sys.stderr):
        if live_sync:
            client = LcedaClient.auto_detect()
            sid, opened = _open_or_reuse_session(client)
            try:
                res = sync_dxf_to_lceda(
                    client,
                    sid,
                    dut,
                    dxf_path,
                    output_dir,
                    clone_name=clone_name,
                    regenerate_3d=regenerate_3d,
                )
            finally:
                if opened:
                    client.close_session(sid, destroy=True)
        else:
            res = sync_dxf_to_lceda(
                None,
                None,
                dut,
                dxf_path,
                output_dir,
                clone_name=clone_name,
                regenerate_3d=regenerate_3d,
            )
    return res.model_dump()


@mcp.tool()
def build_report_tool(
    dut_ir_path: str,
    probe_plan_path: str,
    output_dir: str,
    carrier_report_path: str | None = None,
    cad_dir: str | None = None,
    overlay_svg_path: str | None = None,
) -> dict[str, Any]:
    """生成独立交互式 report.html、pinout.json 与产线测试模板 test_runner.py。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    carrier_res = (
        CarrierPcbResult.model_validate_json(Path(carrier_report_path).read_text(encoding="utf-8"))
        if carrier_report_path and Path(carrier_report_path).exists()
        else None
    )
    cad_res = None
    intf_res = None
    preview_png = None
    if cad_dir:
        cd = Path(cad_dir)
        if (cd / "cad_build.json").exists():
            cad_res = CadBuildResult.model_validate_json((cd / "cad_build.json").read_text(encoding="utf-8"))
        if (cd / "interference_report.json").exists():
            intf_res = InterferenceReport.model_validate_json(
                (cd / "interference_report.json").read_text(encoding="utf-8")
            )
        if (cd / "preview_views.png").exists():
            preview_png = cd / "preview_views.png"

    pinout = export_pinout_json(plan, out_dir / "pinout.json")
    runner = generate_test_script(dut, plan, out_dir / "test_runner.py")
    html_path = generate_html_report(
        dut,
        plan,
        out_dir / "report.html",
        carrier_result=carrier_res,
        cad_result=cad_res,
        interference_report=intf_res,
        overlay_svg_path=overlay_svg_path,
        preview_png_path=preview_png,
        pinout_data=pinout,
    )
    return {
        "report_html": str(html_path),
        "pinout_json": str(out_dir / "pinout.json"),
        "test_runner_py": str(runner),
    }


@mcp.tool()
def generate_native_shell_tool(
    dut_ir_path: str,
    output_path: str,
    probe_plan_path: str | None = None,
    shell_type: str = "T&B",
    margin_mm: float = 8.0,
    enclosure_inner_height_mm: float | None = None,
    validate: bool = True,
) -> dict[str, Any]:
    """生成嘉立创EDA原生 .epcb2 3D 外壳 (SHELL + CREASE + SHELL_ENTITY) 并可选执行 format validate 校验。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    plan = (
        ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
        if probe_plan_path
        else None
    )
    params = JigParams(
        margin_mm=margin_mm,
        enclosure_mode=True,
        enclosure_inner_height_mm=enclosure_inner_height_mm,
    )
    res = export_native_shell_epcb2(
        dut,
        output_path,
        probe_plan=plan,
        params=params,
        shell_type="DRAWER" if shell_type == "DRAWER" else "T&B",
        validate=validate,
        eda_cli=None,
    )
    return res.model_dump()


@mcp.tool()
def parse_recipe_tool(prompt: str) -> dict[str, Any]:
    """将一句中英文自然语言描述解析为受限声明式外壳配方 (CustomShellRecipe)。"""
    return parse_prompt_to_recipe(prompt).model_dump()


@mcp.tool()
def generate_form_shell_tool(
    dut_ir_path: str,
    output_dir: str,
    style: str = "robot",
    mesh_path: str | None = None,
    mesh_up_axis: str = "z",
    auto_repair_mesh: bool = False,
    wall_thickness_mm: float = 2.2,
    clearance_mm: float = 0.6,
    scale: float | None = None,
    generate_mold: bool = False,
    mold_target: str = "outer",
    mold_mode: str = "solid",
    led_windows: bool = True,
    mold_type: str = "silicone",
    allow_misaligned_ports: bool = False,
    optimize_print_orientation: bool = True,
    fastener_type: str = "pin",
    vent_grille: bool = False,
    auto_parting_z: bool = False,
    export_hybrid_step: bool = False,
    custom_recipe: dict[str, Any] | None = None,
    mesh_rotate_z_deg: float = 0.0,
) -> dict[str, Any]:
    """生成参数化主题外壳 (robot/handheld/puck/custom) 或任意外部 3D 网格壳，及可选两片式翻模模具并执行 3D 干涉校验。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    custom_recipe_obj = CustomShellRecipe.model_validate(custom_recipe) if custom_recipe is not None else None
    params = FormShellParams(
        style=style.lower(),  # type: ignore[arg-type]
        custom_recipe=custom_recipe_obj,
        mesh_path=mesh_path,
        mesh_up_axis=mesh_up_axis.lower(),  # type: ignore[arg-type]
        mesh_rotate_z_deg=mesh_rotate_z_deg,
        auto_repair_mesh=auto_repair_mesh,
        wall_thickness_mm=wall_thickness_mm,
        clearance_mm=clearance_mm,
        scale=scale,
        generate_mold=generate_mold,
        mold_target=mold_target.lower(),  # type: ignore[arg-type]
        mold_mode=mold_mode.lower(),  # type: ignore[arg-type]
        led_windows=led_windows,
        mold_type=mold_type.lower(),  # type: ignore[arg-type]
        allow_misaligned_ports=allow_misaligned_ports,
        optimize_print_orientation=optimize_print_orientation,
        fastener_type=fastener_type.lower(),  # type: ignore[arg-type]
        vent_grille=vent_grille,
        auto_parting_z=auto_parting_z,
        export_hybrid_step=export_hybrid_step,
    )
    with contextlib.redirect_stdout(sys.stderr):
        res = generate_form_enclosure(dut, output_dir, params)
    return res.model_dump()


@mcp.tool()
def generate_ai_shell_tool(
    dut_ir_path: str,
    output_dir: str,
    prompt: str = "极简圆润桌面小机器人外壳，带双耳装饰与正面凹槽",
    provider: str = "replay",
    image_path: str | None = None,
    mesh_path: str | None = None,
    endpoint_url: str | None = None,
    mesh_up_axis: str = "y",
    auto_repair_mesh: bool = True,
    wall_thickness_mm: float = 2.2,
    clearance_mm: float = 0.6,
    generate_mold: bool = False,
    mold_target: str = "outer",
    mold_mode: str = "solid",
    mold_type: str = "silicone",
    allow_misaligned_ports: bool = False,
    optimize_print_orientation: bool = True,
    fastener_type: str = "pin",
    vent_grille: bool = False,
    auto_parting_z: bool = False,
    export_hybrid_step: bool = False,
    scale: float | None = None,
    mesh_rotate_z_deg: float = 0.0,
) -> dict[str, Any]:
    """AI 自然语言/概念图 -> 外部 3D 网格 -> 工程化外壳与模具一键端到端编译。"""
    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    req = MeshGenerationRequest(
        provider=provider.lower(),  # type: ignore[arg-type]
        prompt=prompt,
        image_path=image_path,
        mesh_path=mesh_path,
        endpoint_url=endpoint_url,
        up_axis=mesh_up_axis.lower(),  # type: ignore[arg-type]
    )
    params = FormShellParams(
        auto_repair_mesh=auto_repair_mesh,
        wall_thickness_mm=wall_thickness_mm,
        clearance_mm=clearance_mm,
        scale=scale,
        mesh_rotate_z_deg=mesh_rotate_z_deg,
        generate_mold=generate_mold,
        mold_target=mold_target.lower(),  # type: ignore[arg-type]
        mold_mode=mold_mode.lower(),  # type: ignore[arg-type]
        mold_type=mold_type.lower(),  # type: ignore[arg-type]
        allow_misaligned_ports=allow_misaligned_ports,
        optimize_print_orientation=optimize_print_orientation,
        fastener_type=fastener_type.lower(),  # type: ignore[arg-type]
        vent_grille=vent_grille,
        auto_parting_z=auto_parting_z,
        export_hybrid_step=export_hybrid_step,
    )
    with contextlib.redirect_stdout(sys.stderr):
        res = run_ai_prompt_to_enclosure(dut, output_dir, req, params)
    return res.model_dump()


@mcp.tool()
def generate_panel_dft_tool(
    dut_ir_path: str,
    output_dir: str,
    cols: int = 2,
    rows: int = 2,
    gap_x_mm: float = 3.0,
    gap_y_mm: float = 3.0,
    rail_y_mm: float = 5.0,
    probe_type: str = "P75",
    generate_3d: bool = False,
) -> dict[str, Any]:
    """多联拼板 (Panelized) DFT 针床规划、镜像 SVG、分槽产测脚本与可选一体式 3D 治具。"""
    from jigcraft.solver.panel_dft import build_panel_dft_bundle

    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    with contextlib.redirect_stdout(sys.stderr):
        res = build_panel_dft_bundle(
            dut,
            output_dir,
            cols=cols,
            rows=rows,
            gap_x_mm=gap_x_mm,
            gap_y_mm=gap_y_mm,
            rail_y_mm=rail_y_mm,
            probe_type=probe_type.upper(),  # type: ignore[arg-type]
            generate_3d=generate_3d,
        )
    return res.model_dump()


@mcp.tool()
def run_build123d_sandbox_tool(
    dut_ir_path: str,
    code: str,
    output_dir: str,
    graft_outer: bool = False,
    timeout_sec: float = 30.0,
    fastener_type: str = "pin",
    generate_mold: bool = False,
) -> dict[str, Any]:
    """在 AST 白名单 + 独立子进程硬超时沙箱中执行单份 build123d 代码并返回 B-Rep/拓扑/干涉诊断。"""
    from jigcraft.cad.code_sandbox import run_sandbox_script

    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    fp = FormShellParams(
        fastener_type=fastener_type.lower(),  # type: ignore[arg-type]
        generate_mold=generate_mold,
    )
    with contextlib.redirect_stdout(sys.stderr):
        res = run_sandbox_script(
            dut,
            code,
            output_dir,
            source="mcp_agent",
            graft_outer=graft_outer,
            timeout_sec=timeout_sec,
            form_params=fp,
        )
    return res.model_dump()


@mcp.tool()
def generate_ai_codegen_shell_tool(
    dut_ir_path: str,
    output_dir: str,
    prompt: str = "圆角工业盒，带顶部视窗",
    graft_outer: bool = False,
    max_attempts: int = 3,
    timeout_sec: float = 30.0,
    simulate_clash: bool = False,
    fastener_type: str = "pin",
    generate_mold: bool = False,
) -> dict[str, Any]:
    """运行多轮 LLM/规则 -> build123d 沙箱 -> B-Rep/真实 PCB 干涉自愈闭环，支持外廓嫁接与红区干涉 STL 导出。"""
    from jigcraft.cad.code_sandbox import run_self_healing_codegen

    dut = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    fp = FormShellParams(
        fastener_type=fastener_type.lower(),  # type: ignore[arg-type]
        generate_mold=generate_mold,
    )
    with contextlib.redirect_stdout(sys.stderr):
        res = run_self_healing_codegen(
            dut,
            output_dir,
            prompt=prompt,
            graft_outer=graft_outer,
            max_attempts=max_attempts,
            timeout_sec=timeout_sec,
            simulate_clash=simulate_clash,
            form_params=fp,
        )
    return res.model_dump()


@mcp.tool()
def generate_multiboard_shell_tool(
    board_paths: list[str],
    output_dir: str,
    assembly_name: str = "MultiBoard_Assembly",
    standoff_mm: float = 8.0,
    style: str = "box_rounded",
    fastener_type: str = "m2_insert",
    auto_fix_standoff: bool = True,
) -> dict[str, Any]:
    """执行多板叠层自动对齐、板间防撞校验并生成联合水密外壳、爆炸图与铜柱 BOM。"""
    import json

    from jigcraft.cad.multiboard import MultiBoardShellParams, generate_multiboard_enclosure
    from jigcraft.eda.extractor import extract_from_snapshot_json
    from jigcraft.ir.models import AssemblyIR, BoardLayerSpec, BoardMateRule

    layers: list[BoardLayerSpec] = []
    for idx, bp in enumerate(board_paths):
        p = Path(bp)
        raw = json.loads(p.read_text(encoding="utf-8"))
        dut = DutIR.model_validate(raw) if "outline" in raw else extract_from_snapshot_json(p)
        layers.append(
            BoardLayerSpec(
                board_id=p.stem or f"board_{idx}",
                label=dut.project_name,
                role="main" if idx == 0 else "daughter",
                mount_target="bottom_shell" if idx == 0 else "standoff_stack",
                dut=dut,
                mate=None if idx == 0 else BoardMateRule(standoff_mm=standoff_mm),
            )
        )
    with contextlib.redirect_stdout(sys.stderr):
        res = generate_multiboard_enclosure(
            AssemblyIR(assembly_name=assembly_name, boards=layers),
            output_dir,
            MultiBoardShellParams(
                style=style.lower(),  # type: ignore[arg-type]
                fastener_type=fastener_type.lower(),  # type: ignore[arg-type]
                auto_fix_standoff=auto_fix_standoff,
            ),
        )
    return res.model_dump()


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
