"""eprj3-jigcraft 命令行入口。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from jigcraft.eda.extractor import extract_from_cli, extract_from_eprj3
from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError, detect_eda_cli
from jigcraft.ir.models import DutIR
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.svg_overlay import render_overlay_svg


@click.group()
@click.version_option(package_name="eprj3-jigcraft")
def main() -> None:
    """eprj3-jigcraft: 嘉立创 .eprj3 DFT 针床测试治具与板壳机电协同引擎。"""


@main.command()
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro / easyeda-pro 可执行文件路径")
def doctor(eda_cli: str | None) -> None:
    """检查嘉立创EDA CLI 与本地 Python CAD/几何栈状态。"""
    report: dict[str, object] = {"eda": {}, "python_stack": {}}

    try:
        inst = detect_eda_cli(eda_cli)
        client = LcedaClient(installation=inst)
        doc_info = client.doctor()
        mode = client.mode_query()
        report["eda"] = {
            "ok": True,
            "edition": inst.edition,
            "executable": inst.executable,
            "version": inst.version,
            "mode": mode,
            "connected": doc_info.get("connected"),
            "versionMatch": doc_info.get("versionMatch"),
        }
    except LcedaCliError as exc:
        report["eda"] = {"ok": False, "code": exc.code, "message": exc.message}

    stack: dict[str, str] = {}
    for pkg in ("shapely", "ezdxf", "pydantic", "trimesh", "manifold3d", "build123d", "mcp", "pytest"):
        try:
            mod = __import__(pkg)
            stack[pkg] = getattr(mod, "__version__", "installed")
        except Exception as exc:  # pragma: no cover
            stack[pkg] = f"MISSING ({exc})"
    report["python_stack"] = stack

    click.echo(json.dumps(report, ensure_ascii=False, indent=2))


@main.command()
@click.option("--eprj3", "eprj3_path", default=None, help="离线 .eprj3 目录或 .epcb2 文件路径")
@click.option("--project-uuid", default=None, help="通过 lceda-pro CLI 抽取的工程 UUID")
@click.option("--pcb-uuid", default=None, help="指定 PCB 文档 UUID（可选）")
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro 可执行文件路径")
@click.option("--headless", is_flag=True, default=False, help="无头模式启动 CLI 会话")
@click.option("-o", "--output", default="dut_ir.json", show_default=True, help="输出 dut_ir.json 路径")
def extract(
    eprj3_path: str | None,
    project_uuid: str | None,
    pcb_uuid: str | None,
    eda_cli: str | None,
    headless: bool,
    output: str,
) -> None:
    """从嘉立创EDA CLI 或离线 .eprj3 抽取标准化 dut_ir.json。"""
    if eprj3_path:
        dut_ir = extract_from_eprj3(eprj3_path)
    else:
        client = LcedaClient.auto_detect(eda_cli)
        sessions = [s for s in client.session_list() if s.get("status") != "closed"]
        opened_new = False
        if sessions:
            session_id = str(sessions[0]["sessionId"])
        else:
            session_id = client.open_session(headless=headless)
            opened_new = True
        try:
            dut_ir = extract_from_cli(client, session_id, project_uuid=project_uuid, pcb_uuid=pcb_uuid)
        finally:
            if opened_new:
                client.close_session(session_id, destroy=True)

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(dut_ir.model_dump_json(indent=2), encoding="utf-8")
    click.echo(
        f"已抽取 {dut_ir.project_name}: 板框 {dut_ir.outline.width_mm}x{dut_ir.outline.height_mm}mm, "
        f"{len(dut_ir.components)} 器件, {len(dut_ir.pads)} 焊盘, {len(dut_ir.nets)} 网络 -> {out_path}"
    )


@main.command()
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--nets", default=None, help="逗号分隔的目标测试网络列表，例如 VBUS,VBAT,GND")
@click.option("--probe-type", type=click.Choice(["P100", "P75", "P50"]), default="P75", show_default=True)
@click.option("--allow-vias", is_flag=True, default=False, help="允许探测底面开窗过孔")
@click.option("--allow-downgrade", is_flag=True, default=False, help="遇到间距冲突时允许自动降级探针型号")
@click.option("-o", "--output", default="probe_plan.json", show_default=True, help="输出 probe_plan.json 路径")
@click.option("--svg", "svg_path", default="overlay_verify.svg", show_default=True, help="输出 2D 镜像核验 SVG 路径")
def plan(
    dut_ir_path: str,
    nets: str | None,
    probe_type: str,
    allow_vias: bool,
    allow_downgrade: bool,
    output: str,
    svg_path: str,
) -> None:
    """根据 dut_ir.json 求解 DFT 探针布局并生成 2D 镜像核验 SVG。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    net_list = [n.strip() for n in nets.split(",") if n.strip()] if nets else None
    probe_plan = plan_probes(
        dut_ir,
        target_nets=net_list,
        probe_type=probe_type,
        allow_vias=allow_vias,
        allow_downgrade=allow_downgrade,
    )

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(probe_plan.model_dump_json(indent=2), encoding="utf-8")
    render_overlay_svg(dut_ir, probe_plan, svg_path)

    click.echo(
        f"探针规划完成: 命中 {len(probe_plan.probes)}/{len(probe_plan.target_nets)} "
        f"(覆盖率 {probe_plan.coverage_ratio:.0%}), 定位方式={probe_plan.alignment_strategy}, "
        f"ok={probe_plan.ok} -> {out_path}, {svg_path}"
    )
    if probe_plan.issues:
        for iss in probe_plan.issues:
            click.echo(f"  [{iss.severity.upper()}] {iss.code} ({iss.net}): {iss.message} | {iss.suggested_action}")
    if not probe_plan.ok:
        sys.exit(2)


if __name__ == "__main__":
    main()
