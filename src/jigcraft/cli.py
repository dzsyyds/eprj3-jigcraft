"""eprj3-jigcraft 命令行入口。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.interference import InterferenceReport, check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.carrier_pcb import CarrierPcbResult, generate_carrier_pcb
from jigcraft.eda.dxf_sync import DxfSyncResult, sync_dxf_to_lceda
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.extractor import (
    apply_obj_3d_heights,
    extract_from_cli,
    extract_from_eprj3,
    extract_from_snapshot_json,
)
from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError, detect_eda_cli
from jigcraft.eda.native_shell import embed_native_shell_into_epcb2, export_native_shell_epcb2
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script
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
@click.option("--eprj3", "eprj3_path", default=None, help="离线 .eprj3 目录、.epcb2 文件或 .eext 快照 .json 路径")
@click.option("--project-uuid", default=None, help="通过 lceda-pro CLI 抽取的工程 UUID")
@click.option("--pcb-uuid", default=None, help="指定 PCB 文档 UUID（可选）")
@click.option("--session-id", default=None, help="指定运行中的 lceda-pro 会话 ID（可选）")
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro 可执行文件路径")
@click.option("--headless", is_flag=True, default=False, help="无头模式启动 CLI 会话")
@click.option("--obj-3d", default=None, type=click.Path(exists=True, dir_okay=False), help="可选本地 Wavefront OBJ 3D 文件用于提取真实器件高度")
@click.option("--no-3d-heights", is_flag=True, default=False, help="在线抽取时跳过 get3DFile 真实高度提取")
@click.option("-o", "--output", default="dut_ir.json", show_default=True, help="输出 dut_ir.json 路径")
def extract(
    eprj3_path: str | None,
    project_uuid: str | None,
    pcb_uuid: str | None,
    session_id: str | None,
    eda_cli: str | None,
    headless: bool,
    obj_3d: str | None,
    no_3d_heights: bool,
    output: str,
) -> None:
    """从嘉立创EDA CLI、离线 .eprj3 或 .eext 快照 JSON 抽取标准化 dut_ir.json。"""
    if eprj3_path:
        if eprj3_path.lower().endswith(".json"):
            dut_ir = extract_from_snapshot_json(eprj3_path)
        else:
            dut_ir = extract_from_eprj3(eprj3_path)
    else:
        client = LcedaClient.auto_detect(eda_cli)
        opened_new = False
        if session_id:
            target_sid = session_id
        else:
            sessions = [s for s in client.session_list() if s.get("status") != "closed"]
            if sessions:
                target_sid = str(sessions[0]["sessionId"])
            else:
                target_sid = client.open_session(headless=headless)
                opened_new = True
        try:
            dut_ir = extract_from_cli(
                client,
                target_sid,
                project_uuid=project_uuid,
                pcb_uuid=pcb_uuid,
                fetch_3d_heights=not no_3d_heights,
            )
        finally:
            if opened_new:
                client.close_session(target_sid, destroy=True)

    if obj_3d:
        apply_obj_3d_heights(dut_ir, Path(obj_3d).read_text(encoding="utf-8", errors="replace"))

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


@main.command("gen-pcb")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.argument("probe_plan_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--carrier-name", default=None, help="生成的针床底板 PCB 名称")
@click.option("--margin-mm", type=float, default=8.0, show_default=True, help="底板外扩边距 (mm)")
@click.option("--outline-mode", type=click.Choice(["polygon", "rect"]), default="polygon", show_default=True, help="底板板框模式：polygon 异形外扩 / rect 矩形")
@click.option("--no-autoroute", is_flag=True, default=False, help="跳过自动布线（仅放置焊盘）")
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro 可执行文件路径")
@click.option("-o", "--output", default="carrier_report.json", show_default=True, help="输出 carrier_report.json 路径")
def gen_pcb(
    dut_ir_path: str,
    probe_plan_path: str,
    carrier_name: str | None,
    margin_mm: float,
    outline_mode: str,
    no_autoroute: bool,
    eda_cli: str | None,
    output: str,
) -> None:
    """在嘉立创EDA中自动生成 1:1 镜像针床测试底板 PCB 并校验 0 DRC。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    probe_plan = ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))

    client = LcedaClient.auto_detect(eda_cli)
    sessions = [s for s in client.session_list() if s.get("status") != "closed"]
    opened_new = False
    if sessions:
        session_id = str(sessions[0]["sessionId"])
    else:
        session_id = client.open_session(headless=False)
        opened_new = True
    try:
        res = generate_carrier_pcb(
            client,
            session_id,
            dut_ir,
            probe_plan,
            carrier_name=carrier_name,
            margin_mm=margin_mm,
            run_autoroute=not no_autoroute,
            outline_mode=outline_mode,  # type: ignore[arg-type]
        )
    finally:
        if opened_new:
            client.close_session(session_id, destroy=True)

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
    click.echo(
        f"针床底板 PCB 已生成: {res.carrier_name} (UUID={res.pcb_uuid}), "
        f"布通率={res.routed_nets}/{res.total_nets} ({res.routing_rate:.0%}), "
        f"DRC通过={res.drc_passed} (违规={res.drc_violations}), "
        f"最大镜像误差={res.max_mirror_error_mm:.4f} mm -> {out_path}"
    )
    if not res.drc_passed or res.routing_rate < 1.0:
        sys.exit(2)


@main.command("gen-3d")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.argument("probe_plan_path", type=click.Path(exists=True, dir_okay=False))
@click.option("-o", "--output-dir", default="cad_out", show_default=True, help="3D CAD 与干涉报告输出目录")
@click.option("--margin-mm", type=float, default=8.0, show_default=True, help="托盘外扩边距 (mm)")
@click.option("--enclosure-mode", is_flag=True, default=False, help="启用板壳协同外壳模式")
@click.option("--enclosure-inner-height", type=float, default=None, help="强制指定上盖内腔高度 (mm)")
def gen_3d(
    dut_ir_path: str,
    probe_plan_path: str,
    output_dir: str,
    margin_mm: float,
    enclosure_mode: bool,
    enclosure_inner_height: float | None,
) -> None:
    """生成参数化 3D 治具/外壳 (STEP/STL/3MF + SolidWorks 包) 并执行布尔干涉门禁。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    probe_plan = ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
    params = JigParams(
        margin_mm=margin_mm,
        enclosure_mode=enclosure_mode,
        enclosure_inner_height_mm=enclosure_inner_height,
    )

    out_dir = Path(output_dir)
    cad_res = export_cad_outputs(dut_ir, probe_plan, out_dir, params)
    report = check_interference(
        dut_ir,
        probe_plan,
        cad_res,
        params=params,
        render_png_path=out_dir / "preview_views.png",
    )
    sw_files = export_solidworks_bundle(dut_ir, probe_plan, cad_res, out_dir, params)

    (out_dir / "cad_build.json").write_text(cad_res.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "interference_report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "solidworks_bundle.json").write_text(json.dumps(sw_files, ensure_ascii=False, indent=2), encoding="utf-8")

    wt_str = ", ".join(f"{pq.name}:{'水密' if pq.is_watertight else '破损'}" for pq in report.parts)
    click.echo(
        f"3D 夹具/外壳生成完成 ({wt_str}), 总干涉体积={report.total_interference_volume_mm3:.3f} mm3, "
        f"ok={report.ok} -> {out_dir}"
    )
    for w in report.warnings:
        click.echo(f"  [WARN] {w}")
    for cl in report.clashes:
        click.echo(f"  [CLASH] {cl.part} <-> {cl.target_designator}: {cl.volume_mm3:.2f} mm3 | {cl.suggestion}")
    if not report.ok:
        sys.exit(2)


@main.command("sync-dxf")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.argument("dxf_path", type=click.Path(exists=True, dir_okay=False))
@click.option("-o", "--output-dir", default="sync_out", show_default=True, help="DXF 同步结果与更新后 3D 输出目录")
@click.option("--live", is_flag=True, default=False, help="在线同步到嘉立创EDA并执行真实 PCB_Drc")
@click.option("--clone-name", default=None, help="在线同步时新建测试 PCB 名称（不修改原 DUT PCB）")
@click.option("--target-pcb-uuid", default=None, help="直接更新指定 PCB UUID（慎用）")
@click.option("--no-regen-3d", is_flag=True, default=False, help="跳过 3D 治具重生成")
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro 路径")
def sync_dxf(
    dut_ir_path: str,
    dxf_path: str,
    output_dir: str,
    live: bool,
    clone_name: str | None,
    target_pcb_uuid: str | None,
    no_regen_3d: bool,
    eda_cli: str | None,
) -> None:
    """ECAD <-> MCAD DXF 反向同步：解析改版 DXF、检查净距、可选同步 EDA 并重生成 3D 治具。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    if live:
        client = LcedaClient.auto_detect(eda_cli)
        sessions = [s for s in client.session_list() if s.get("status") != "closed"]
        opened_new = False
        if sessions:
            session_id = str(sessions[0]["sessionId"])
        else:
            session_id = client.open_session(headless=False)
            opened_new = True
        try:
            res = sync_dxf_to_lceda(
                client,
                session_id,
                dut_ir,
                dxf_path,
                output_dir,
                clone_name=clone_name,
                target_pcb_uuid=target_pcb_uuid,
                regenerate_3d=not no_regen_3d,
            )
        finally:
            if opened_new:
                client.close_session(session_id, destroy=True)
    else:
        res = sync_dxf_to_lceda(
            None,
            None,
            dut_ir,
            dxf_path,
            output_dir,
            clone_name=clone_name,
            target_pcb_uuid=target_pcb_uuid,
            regenerate_3d=not no_regen_3d,
        )

    click.echo(
        f"DXF 反向同步完成: outline_changed={res.diff.outline_changed}, "
        f"ΔW={res.diff.delta_width_mm:+.2f}mm, ΔH={res.diff.delta_height_mm:+.2f}mm, "
        f"孔变更={len(res.diff.hole_changes)}, 净距违规={len(res.diff.clearance_violations)}, ok={res.ok}"
    )
    for cv in res.diff.clearance_violations:
        click.echo(f"  [CLEARANCE] {cv.message}")
    if res.live_pcb_uuid:
        click.echo(
            f"  [EDA_LIVE] PCB={res.live_pcb_name} ({res.live_pcb_uuid}), "
            f"DRC通过={res.drc_passed}, 违规={res.drc_violations}"
        )


@main.command()
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.argument("probe_plan_path", type=click.Path(exists=True, dir_okay=False))
@click.option("-o", "--output-dir", default="report_out", show_default=True, help="报告与产线测试脚本输出目录")
@click.option("--carrier-report", default=None, help="carrier_report.json 路径")
@click.option("--cad-dir", default=None, help="3D CAD 输出目录（含 cad_build.json / interference_report.json / preview_views.png）")
@click.option("--overlay-svg", default=None, help="2D 镜像叠加 overlay.svg 路径")
@click.option("--dxf-sync", default=None, help="dxf_sync_result.json 路径")
def report(
    dut_ir_path: str,
    probe_plan_path: str,
    output_dir: str,
    carrier_report: str | None,
    cad_dir: str | None,
    overlay_svg: str | None,
    dxf_sync: str | None,
) -> None:
    """生成独立单文件交互式 HTML 工程报告、pinout.json 与产线测试模板 test_runner.py。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    probe_plan = ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    carrier_res = (
        CarrierPcbResult.model_validate_json(Path(carrier_report).read_text(encoding="utf-8"))
        if carrier_report and Path(carrier_report).exists()
        else None
    )
    dxf_res = (
        DxfSyncResult.model_validate_json(Path(dxf_sync).read_text(encoding="utf-8"))
        if dxf_sync and Path(dxf_sync).exists()
        else None
    )
    cad_res = None
    intf_res = None
    preview_png = None
    if cad_dir:
        cd = Path(cad_dir)
        if (cd / "cad_build.json").exists():
            cad_res = (cd / "cad_build.json").read_text(encoding="utf-8")
            from jigcraft.cad.builder_b123d import CadBuildResult

            cad_res = CadBuildResult.model_validate_json(cad_res)
        if (cd / "interference_report.json").exists():
            intf_res = InterferenceReport.model_validate_json(
                (cd / "interference_report.json").read_text(encoding="utf-8")
            )
        if (cd / "preview_views.png").exists():
            preview_png = cd / "preview_views.png"

    pinout = export_pinout_json(probe_plan, out_dir / "pinout.json")
    runner_path = generate_test_script(dut_ir, probe_plan, out_dir / "test_runner.py")
    html_path = generate_html_report(
        dut_ir,
        probe_plan,
        out_dir / "report.html",
        carrier_result=carrier_res,
        cad_result=cad_res,
        interference_report=intf_res,
        dxf_sync_result=dxf_res,
        overlay_svg_path=overlay_svg,
        preview_png_path=preview_png,
        pinout_data=pinout,
    )
    click.echo(f"验收报告已生成: {html_path} | pinout: {out_dir / 'pinout.json'} | 测试脚本: {runner_path}")


@main.command("run-all")
@click.argument("source")
@click.option("-o", "--output-dir", default="jigcraft_out", show_default=True, help="全流程输出目录")
@click.option("--probe-type", default="P75", show_default=True, type=click.Choice(["P100", "P75", "P50"], case_sensitive=False))
@click.option("--nets", default="", help="逗号分隔目标网络列表（留空自动规划所有底面裸露网络）")
@click.option("--allow-downgrade", is_flag=True, default=True, help="自动降级探针规格以消除间距冲突")
@click.option("--enclosure-mode", is_flag=True, default=False, help="启用板壳协同外壳模式")
@click.option("--live-pcb", is_flag=True, default=False, help="调用 lceda-pro 生成真实 1:1 镜像底板 PCB")
@click.option("--carrier-name", default=None, help="新建镜像底板 PCB 名称")
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro 路径")
def run_all(
    source: str,
    output_dir: str,
    probe_type: str,
    nets: str,
    allow_downgrade: bool,
    enclosure_mode: bool,
    live_pcb: bool,
    carrier_name: str | None,
    eda_cli: str | None,
) -> None:
    """一键端到端执行：提取/加载 IR -> DFT 规划 -> SVG -> (可选)镜像底板 PCB -> 3D/SW -> HTML 报告。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. IR 获取
    if source.lower() == "live":
        client = LcedaClient.auto_detect(eda_cli)
        sessions = [s for s in client.session_list() if s.get("status") != "closed"]
        opened = False
        if sessions:
            sid = str(sessions[0]["sessionId"])
        else:
            sid = client.open_session(headless=False)
            opened = True
        try:
            dut_ir = extract_from_cli(client, sid)
        finally:
            if opened:
                client.close_session(sid, destroy=True)
    elif source.lower().endswith(".json"):
        dut_ir = DutIR.model_validate_json(Path(source).read_text(encoding="utf-8"))
    else:
        dut_ir = extract_from_eprj3(source, eda_cli_path=eda_cli)

    ir_path = out_dir / "dut_ir.json"
    ir_path.write_text(dut_ir.model_dump_json(indent=2), encoding="utf-8")

    # 2. DFT 规划 + 2D SVG
    target_nets = [n.strip() for n in nets.split(",") if n.strip()] if nets else None
    probe_plan = plan_probes(
        dut_ir,
        target_nets=target_nets,
        probe_type=probe_type.upper(),
        allow_downgrade=allow_downgrade,
    )
    plan_path = out_dir / "probe_plan.json"
    plan_path.write_text(probe_plan.model_dump_json(indent=2), encoding="utf-8")
    svg_path = out_dir / "overlay.svg"
    render_overlay_svg(dut_ir, probe_plan, svg_path)

    # 3. 可选生成 1:1 镜像底板 PCB
    carrier_res = None
    if live_pcb:
        client = LcedaClient.auto_detect(eda_cli)
        sessions = [s for s in client.session_list() if s.get("status") != "closed"]
        opened = False
        if sessions:
            sid = str(sessions[0]["sessionId"])
        else:
            sid = client.open_session(headless=False)
            opened = True
        try:
            carrier_res = generate_carrier_pcb(client, sid, dut_ir, probe_plan, carrier_name=carrier_name)
        finally:
            if opened:
                client.close_session(sid, destroy=True)
        (out_dir / "carrier_report.json").write_text(carrier_res.model_dump_json(indent=2), encoding="utf-8")

    # 4. 3D CAD + 布尔干涉 + SolidWorks 包
    cad_dir = out_dir / "cad_out"
    params = JigParams(enclosure_mode=enclosure_mode)
    cad_res = export_cad_outputs(dut_ir, probe_plan, cad_dir, params)
    intf_res = check_interference(
        dut_ir,
        probe_plan,
        cad_res,
        params=params,
        render_png_path=cad_dir / "preview_views.png",
    )
    export_solidworks_bundle(dut_ir, probe_plan, cad_res, cad_dir, params)
    (cad_dir / "cad_build.json").write_text(cad_res.model_dump_json(indent=2), encoding="utf-8")
    (cad_dir / "interference_report.json").write_text(intf_res.model_dump_json(indent=2), encoding="utf-8")

    # 5. HTML 报告 + pinout.json + test_runner.py
    report_dir = out_dir / "report_out"
    report_dir.mkdir(parents=True, exist_ok=True)
    pinout = export_pinout_json(probe_plan, report_dir / "pinout.json")
    generate_test_script(dut_ir, probe_plan, report_dir / "test_runner.py")
    html_path = generate_html_report(
        dut_ir,
        probe_plan,
        report_dir / "report.html",
        carrier_result=carrier_res,
        cad_result=cad_res,
        interference_report=intf_res,
        overlay_svg_path=svg_path,
        preview_png_path=cad_dir / "preview_views.png",
        pinout_data=pinout,
    )

    click.echo(
        f"[run-all] {dut_ir.project_name} 完成: 探针={len(probe_plan.probes)}/{len(probe_plan.target_nets)}, "
        f"定位={probe_plan.alignment_strategy}, 3D干涉={intf_res.total_interference_volume_mm3:.3f}mm3, "
        f"报告={html_path}"
    )
    if not probe_plan.ok or not intf_res.ok:
        sys.exit(2)


@main.command("audit-dut")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--strict/--no-strict", default=True, show_default=True, help="存在 error 时返回非零退出码")
@click.option("-o", "--output", default=None, help="可选输出 audit_report.json 路径")
def audit_dut_cmd(dut_ir_path: str, strict: bool, output: str | None) -> None:
    """对标准化 dut_ir.json 执行机械与可制造性前置审计 (板框/重叠/接口朝向/定位孔)。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    report = audit_dut(dut_ir)
    if output:
        out_p = Path(output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    click.echo(
        f"[audit-dut] {report.project_name}: passed={report.passed}, "
        f"errors={report.error_count}, warnings={report.warning_count}"
    )
    for f in report.findings:
        click.echo(f"  [{f.severity.upper()}] {f.category} ({f.designator or '-'}): {f.message}")
    if strict and not report.passed:
        sys.exit(2)


@main.command("gen-shell")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--probe-plan", "probe_plan_path", default=None, type=click.Path(exists=True, dir_okay=False), help="可选 probe_plan.json 路径（生成底面探针导孔挖槽）")
@click.option("--source-epcb2", "source_epcb2_path", default=None, type=click.Path(exists=True, dir_okay=False), help="可选原版 .epcb2 路径（将 3D 外壳直接嵌入原板，完整保留器件与走线）")
@click.option("-o", "--output", default="native_shell.epcb2", show_default=True, help="输出原生 .epcb2 3D 外壳文件路径")
@click.option("--shell-type", type=click.Choice(["T&B", "DRAWER"]), default="T&B", show_default=True, help="外壳类型：T&B 上下壳 / DRAWER 推盖")
@click.option("--margin-mm", type=float, default=None, help="外壳外扩边距 (mm)；不传时保护壳模式自动取 间隙+壁厚 (约 2.4mm)")
@click.option("--enclosure-inner-height", type=float, default=None, help="强制指定上壳内腔高度 (mm)")
@click.option("--validate/--no-validate", default=True, show_default=True, help="是否调用 lceda-pro format validate 校验")
@click.option("--eda-cli", default=None, help="手动指定 lceda-pro 可执行文件路径")
def gen_shell(
    dut_ir_path: str,
    probe_plan_path: str | None,
    source_epcb2_path: str | None,
    output: str,
    shell_type: str,
    margin_mm: float | None,
    enclosure_inner_height: float | None,
    validate: bool,
    eda_cli: str | None,
) -> None:
    """生成符合嘉立创EDA规范的原生 .epcb2 3D 外壳 (SHELL + CREASE + SHELL_ENTITY)。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    probe_plan = (
        ProbePlan.model_validate_json(Path(probe_plan_path).read_text(encoding="utf-8"))
        if probe_plan_path
        else None
    )
    params = JigParams(
        margin_mm=margin_mm if margin_mm is not None else 8.0,
        enclosure_mode=margin_mm is None,
        enclosure_inner_height_mm=enclosure_inner_height,
    )
    if source_epcb2_path:
        res = embed_native_shell_into_epcb2(
            source_epcb2_path,
            dut_ir,
            output,
            probe_plan=probe_plan,
            params=params,
            shell_type="DRAWER" if shell_type == "DRAWER" else "T&B",
            validate=validate,
            eda_cli=eda_cli,
        )
    else:
        res = export_native_shell_epcb2(
            dut_ir,
            output,
            probe_plan=probe_plan,
            params=params,
            shell_type="DRAWER" if shell_type == "DRAWER" else "T&B",
            validate=validate,
            eda_cli=eda_cli,
        )
    click.echo(
        f"原生 3D 外壳已生成: {res.epcb2_path} (类型={res.shell_type}, 基准线={res.crease_count}, "
        f"挖槽={res.slot_count}, 下压实体={res.entity_count}, 校验={res.validation_ok})"
    )
    if validate and res.validation_ok is not True:
        sys.exit(2)


@main.command("gen-form")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("-o", "--output-dir", default="form_out", show_default=True, help="异形外壳与翻模模具输出目录")
@click.option(
    "--style",
    type=click.Choice(["robot", "handheld", "puck", "custom"], case_sensitive=False),
    default="robot",
    show_default=True,
    help="内置参数化外观主题或 custom 自由积木（未传 --mesh 时生效）",
)
@click.option("--mesh", "mesh_path", default=None, type=click.Path(exists=True, dir_okay=False), help="可选任意外部 3D 模型 (.stl/.obj/.glb/.gltf/.3mf) 用于自动掏空装板与分壳")
@click.option("--mesh-up-axis", type=click.Choice(["z", "y"], case_sensitive=False), default="z", show_default=True, help="外部网格朝上轴（glTF/AIGC 常用 y）")
@click.option("--auto-repair-mesh", is_flag=True, default=False, help="对非水密外部网格启用自动补洞/体素重网格化")
@click.option("--wall-thickness", type=float, default=2.2, show_default=True, help="外壳壁厚 (mm)")
@click.option("--clearance", type=float, default=0.6, show_default=True, help="器件顶部/底部安全间隙 (mm)")
@click.option("--scale", type=float, default=None, help="外部 3D 模型缩放倍数（留空按 PCB 尺寸自动等比缩放）")
@click.option("--mold/--no-mold", default=False, show_default=True, help="是否同时生成两片式硅胶/树脂翻模模具")
@click.option(
    "--mold-target",
    type=click.Choice(["outer", "top", "bottom"], case_sensitive=False),
    default="outer",
    show_default=True,
    help="翻模母模目标：outer=整体外观 / top=上壳 / bottom=下壳",
)
@click.option(
    "--mold-mode",
    type=click.Choice(["solid", "hollow"], case_sensitive=False),
    default="solid",
    show_default=True,
    help="模具类型：solid=实心外型母模 / hollow=带型芯+型腔的空心壳模",
)
@click.option(
    "--mold-type",
    type=click.Choice(["silicone", "rigid"], case_sensitive=False),
    default="silicone",
    show_default=True,
    help="模具材质类型：silicone=软模(容忍轻微倒扣) / rigid=刚性模(倒扣零容忍)",
)
@click.option("--led-windows/--no-led-windows", default=True, show_default=True, help="是否为板载 LED 自动打通导光窗")
@click.option("--allow-misaligned-ports", is_flag=True, default=False, help="允许侧插接口与板边朝向不一致时仅警告而非阻断")
@click.option("--optimize-print-orientation/--no-optimize-print-orientation", default=True, show_default=True, help="是否导出 DFAM 最小悬垂打印摆盘 STL (*_printable.stl)")
@click.option("--fastener", type=click.Choice(["pin", "m2_insert", "m3_screw", "snap_fit"], case_sensitive=False), default="pin", show_default=True, help="上下壳紧固类型")
@click.option("--vent-grille/--no-vent-grille", default=False, show_default=True, help="是否在上壳顶部生成散热栅格")
@click.option("--auto-parting-z/--no-auto-parting-z", default=False, show_default=True, help="是否自动搜索最小倒扣分型面高度 Z")
@click.option("--hybrid-step/--no-hybrid-step", default=False, show_default=True, help="为自定义网格外壳导出混合 B-Rep STEP (assembly_hybrid.step)")
def gen_form(
    dut_ir_path: str,
    output_dir: str,
    style: str,
    mesh_path: str | None,
    mesh_up_axis: str,
    auto_repair_mesh: bool,
    wall_thickness: float,
    clearance: float,
    scale: float | None,
    mold: bool,
    mold_target: str,
    mold_mode: str,
    mold_type: str,
    led_windows: bool,
    allow_misaligned_ports: bool,
    optimize_print_orientation: bool,
    fastener: str,
    vent_grille: bool,
    auto_parting_z: bool,
    hybrid_step: bool,
) -> None:
    """根据 DutIR 生成主题异形外壳（机器人/掌机/圆饼）或任意外部 3D 网格壳，及可选两片式翻模模具。"""
    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    params = FormShellParams(
        style=style.lower(),  # type: ignore[arg-type]
        mesh_path=mesh_path,
        mesh_up_axis=mesh_up_axis.lower(),  # type: ignore[arg-type]
        auto_repair_mesh=auto_repair_mesh,
        wall_thickness_mm=wall_thickness,
        clearance_mm=clearance,
        scale=scale,
        generate_mold=mold,
        mold_target=mold_target.lower(),  # type: ignore[arg-type]
        mold_mode=mold_mode.lower(),  # type: ignore[arg-type]
        mold_type=mold_type.lower(),  # type: ignore[arg-type]
        led_windows=led_windows,
        allow_misaligned_ports=allow_misaligned_ports,
        optimize_print_orientation=optimize_print_orientation,
        fastener_type=fastener.lower(),  # type: ignore[arg-type]
        vent_grille=vent_grille,
        auto_parting_z=auto_parting_z,
        export_hybrid_step=hybrid_step,
    )
    res = generate_form_enclosure(dut_ir, output_dir, params)
    wt_str = ", ".join(f"{pq.name}:{'水密' if pq.is_watertight else '破损'}" for pq in res.parts)
    mold_info = (
        f", 模具({res.mold.target}/{res.mold.mold_mode}):bot={res.mold.mold_bottom_watertight}/top={res.mold.mold_top_watertight}"
        if res.mold
        else ""
    )
    click.echo(
        f"[gen-form] {res.mode}:{res.style_or_mesh} 完成 ({wt_str}), 干涉={res.total_interference_volume_mm3:.4f}mm3, "
        f"开孔={len(res.ports)}, 导光窗={len(res.leds)}{mold_info}, 预览={res.preview_png}"
    )
    if not res.ok:
        for w in res.warnings:
            click.echo(f"  [WARN] {w}")
        for cl in res.clashes:
            click.echo(f"  [CLASH] {cl.part} <-> {cl.target_designator}: {cl.volume_mm3:.3f}mm3")
        if res.verification:
            for chk in res.verification.get("checks", []):
                if not chk.get("passed") and chk.get("severity") == "error":
                    click.echo(f"  [VERIFY FAIL] {chk.get('name')}: {chk.get('detail')}")
        sys.exit(2)


@main.command("ai-shell")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--prompt", default="极简圆润桌面小机器人外壳，带双耳装饰与正面凹槽", show_default=True, help="自然语言外壳描述 Prompt")
@click.option("--image", "image_path", default=None, type=click.Path(exists=True, dir_okay=False), help="可选概念图路径 (.png/.jpg)")
@click.option("--mesh", "mesh_path", default=None, type=click.Path(exists=True, dir_okay=False), help="本地 AI 生成 3D 网格路径 (.glb/.obj/.stl)")
@click.option(
    "--provider",
    type=click.Choice(["replay", "file", "hunyuan_http", "tripo", "meshy"], case_sensitive=False),
    default="replay",
    show_default=True,
    help="AI 3D 网格来源",
)
@click.option("--endpoint-url", default=None, help="hunyuan_http 自托管/Colab 桥接端点 URL")
@click.option("--mesh-up-axis", type=click.Choice(["y", "z"], case_sensitive=False), default="y", show_default=True, help="AI 网格朝上轴")
@click.option("--auto-repair-mesh/--no-auto-repair-mesh", default=True, show_default=True, help="自动修补非水密 AI 网格")
@click.option("-o", "--output-dir", default="ai_shell_out", show_default=True, help="工程化外壳与摘要输出目录")
@click.option("--wall-thickness", type=float, default=2.2, show_default=True, help="外壳壁厚 (mm)")
@click.option("--clearance", type=float, default=0.6, show_default=True, help="器件安全间隙 (mm)")
@click.option("--mold/--no-mold", default=False, show_default=True, help="是否同时生成两片式翻模模具")
@click.option("--mold-target", type=click.Choice(["outer", "top", "bottom"], case_sensitive=False), default="outer", show_default=True)
@click.option("--mold-mode", type=click.Choice(["solid", "hollow"], case_sensitive=False), default="solid", show_default=True)
@click.option("--mold-type", type=click.Choice(["silicone", "rigid"], case_sensitive=False), default="silicone", show_default=True)
@click.option("--allow-misaligned-ports", is_flag=True, default=False)
@click.option("--optimize-print-orientation/--no-optimize-print-orientation", default=True, show_default=True)
@click.option("--fastener", type=click.Choice(["pin", "m2_insert", "m3_screw", "snap_fit"], case_sensitive=False), default="pin", show_default=True, help="上下壳紧固类型")
@click.option("--vent-grille/--no-vent-grille", default=False, show_default=True, help="是否在上壳顶部生成散热栅格")
@click.option("--auto-parting-z/--no-auto-parting-z", default=False, show_default=True, help="是否自动搜索最小倒扣分型面高度 Z")
@click.option("--hybrid-step/--no-hybrid-step", default=False, show_default=True, help="为 AI 网格外壳导出混合 B-Rep STEP (assembly_hybrid.step)")
def ai_shell_cmd(
    dut_ir_path: str,
    prompt: str,
    image_path: str | None,
    mesh_path: str | None,
    provider: str,
    endpoint_url: str | None,
    mesh_up_axis: str,
    auto_repair_mesh: bool,
    output_dir: str,
    wall_thickness: float,
    clearance: float,
    mold: bool,
    mold_target: str,
    mold_mode: str,
    mold_type: str,
    allow_misaligned_ports: bool,
    optimize_print_orientation: bool,
    fastener: str,
    vent_grille: bool,
    auto_parting_z: bool,
    hybrid_step: bool,
) -> None:
    """AI 自然语言/概念图 -> 外部 3D 网格 -> 可制造工程外壳与模具一键端到端编译。"""
    from jigcraft.ai.mesh_providers import MeshGenerationRequest, run_ai_prompt_to_enclosure

    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    req = MeshGenerationRequest(
        provider=provider.lower(),  # type: ignore[arg-type]
        prompt=prompt,
        image_path=image_path,
        mesh_path=mesh_path,
        endpoint_url=endpoint_url,
        up_axis=mesh_up_axis.lower(),  # type: ignore[arg-type]
    )
    form_params = FormShellParams(
        auto_repair_mesh=auto_repair_mesh,
        wall_thickness_mm=wall_thickness,
        clearance_mm=clearance,
        generate_mold=mold,
        mold_target=mold_target.lower(),  # type: ignore[arg-type]
        mold_mode=mold_mode.lower(),  # type: ignore[arg-type]
        mold_type=mold_type.lower(),  # type: ignore[arg-type]
        allow_misaligned_ports=allow_misaligned_ports,
        optimize_print_orientation=optimize_print_orientation,
        fastener_type=fastener.lower(),  # type: ignore[arg-type]
        vent_grille=vent_grille,
        auto_parting_z=auto_parting_z,
        export_hybrid_step=hybrid_step,
    )
    res = run_ai_prompt_to_enclosure(dut_ir, output_dir, req, form_params)
    mg = res.mesh_generation
    fr = res.form_result
    click.echo(
        f"[ai-shell] provider={mg.provider} raw_watertight={mg.watertight_raw} faces={mg.faces_raw} -> "
        f"ok={fr.ok} interf={fr.total_interference_volume_mm3:.4f}mm3 summary={res.summary_json}"
    )
    if not fr.ok:
        sys.exit(2)


@main.command("draft-check")
@click.argument("mesh_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--parting-z", type=float, default=None, help="指定分型面高度 Z (mm)；留空自动搜索最优 Z")
@click.option("--min-draft-deg", type=float, default=2.0, show_default=True, help="最小安全拔模角阈值 (deg)")
@click.option("-o", "--output-dir", default="draft_out", show_default=True, help="报告与热力图输出目录")
def draft_check_cmd(
    mesh_path: str,
    parting_z: float | None,
    min_draft_deg: float,
    output_dir: str,
) -> None:
    """分析任意 STL/GLB/OBJ 网格的拔模角、倒扣面积与推荐分型面高度，并渲染热力图 PNG。"""
    import trimesh

    from jigcraft.cad.draft_analysis import analyze_mesh_draft, render_draft_heatmap_png

    loaded = trimesh.load(mesh_path, force="mesh")
    rep = analyze_mesh_draft(loaded, parting_z_mm=parting_z, min_draft_deg=min_draft_deg)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = render_draft_heatmap_png(loaded, rep, out_dir / "draft_heatmap.png")
    rep.heatmap_png = png_path
    (out_dir / "draft_report.json").write_text(rep.model_dump_json(indent=2), encoding="utf-8")
    click.echo(
        f"[draft-check] severity={rep.severity} parting_z={rep.parting_z_mm:.2f}mm "
        f"rec_z={rep.recommended_parting_z_mm:.2f}mm undercut={rep.undercut_area_ratio*100:.2f}% "
        f"mold={rep.recommended_mold_type} heatmap={png_path}"
    )


@main.command("panel-dft")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--cols", type=int, default=2, show_default=True, help="拼板列数")
@click.option("--rows", type=int, default=2, show_default=True, help="拼板行数")
@click.option("--gap-x", type=float, default=3.0, show_default=True, help="X 方向子板间距 (mm)")
@click.option("--gap-y", type=float, default=3.0, show_default=True, help="Y 方向子板间距 (mm)")
@click.option("--rail-y", type=float, default=5.0, show_default=True, help="上下工艺边宽度 (mm)")
@click.option("--probe-type", type=click.Choice(["P100", "P75", "P50"], case_sensitive=False), default="P75", show_default=True)
@click.option("--generate-3d/--no-generate-3d", default=False, show_default=True, help="是否生成一体式多联板 3D 针床治具")
@click.option("-o", "--output-dir", default="panel_out", show_default=True, help="拼板 DFT 产物输出目录")
def panel_dft_cmd(
    dut_ir_path: str,
    cols: int,
    rows: int,
    gap_x: float,
    gap_y: float,
    rail_y: float,
    probe_type: str,
    generate_3d: bool,
    output_dir: str,
) -> None:
    """多联拼板（Panelized）DFT 针床规划、镜像 SVG 与分槽测试脚本生成。"""
    from jigcraft.solver.panel_dft import build_panel_dft_bundle

    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    res = build_panel_dft_bundle(
        dut_ir,
        output_dir,
        cols=cols,
        rows=rows,
        gap_x_mm=gap_x,
        gap_y_mm=gap_y,
        rail_y_mm=rail_y,
        probe_type=probe_type.upper(),  # type: ignore[arg-type]
        generate_3d=generate_3d,
    )
    click.echo(
        f"[panel-dft] {res.cols}x{res.rows} ({res.slot_count} slots) "
        f"{res.panel_width_mm:.1f}x{res.panel_height_mm:.1f}mm "
        f"probes={res.total_probes} ({res.probes_per_slot}/slot) ok={res.ok} -> {output_dir}"
    )
    if not res.ok:
        sys.exit(2)


@main.command("ai-codegen")
@click.argument("dut_ir_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--prompt", default="圆角工业盒，带顶部视窗", show_default=True, help="自然语言外壳需求描述")
@click.option("--code-file", type=click.Path(exists=True, dir_okay=False), default=None, help="直接传入自定义 build123d Python 脚本文件")
@click.option("--graft-outer/--direct-shell", default=False, show_default=True, help="外廓嫁接模式（脚本仅输出 outer_solid，由工程引擎完成分壳/掏腔/开孔/紧固）")
@click.option("--max-attempts", type=int, default=3, show_default=True, help="最大自愈轮次 (1-5)")
@click.option("--timeout", type=float, default=30.0, show_default=True, help="单轮沙箱硬超时秒数")
@click.option("--simulate-clash/--no-simulate-clash", default=False, show_default=True, help="离线演示首轮干涉触发红区并在次轮自动自愈")
@click.option("--fastener", type=click.Choice(["pin", "m2_insert", "m3_screw", "snap_fit"], case_sensitive=False), default="pin", show_default=True)
@click.option("--mold/--no-mold", default=False, show_default=True, help="外廓嫁接模式下可选同时生成两片式翻模模具")
@click.option("-o", "--output-dir", default="codegen_out", show_default=True, help="沙箱与自愈产物输出目录")
def ai_codegen_cmd(
    dut_ir_path: str,
    prompt: str,
    code_file: str | None,
    graft_outer: bool,
    max_attempts: int,
    timeout: float,
    simulate_clash: bool,
    fastener: str,
    mold: bool,
    output_dir: str,
) -> None:
    """LLM/规则 -> 受限 build123d 沙箱 -> B-Rep/真实 PCB 干涉自愈闭环。"""
    from jigcraft.cad.code_sandbox import run_self_healing_codegen

    dut_ir = DutIR.model_validate_json(Path(dut_ir_path).read_text(encoding="utf-8"))
    init_code = Path(code_file).read_text(encoding="utf-8") if code_file else None
    fp = FormShellParams(
        fastener_type=fastener.lower(),  # type: ignore[arg-type]
        generate_mold=mold,
    )
    res = run_self_healing_codegen(
        dut_ir,
        output_dir,
        prompt=prompt,
        initial_code=init_code,
        graft_outer=graft_outer,
        max_attempts=max_attempts,
        timeout_sec=timeout,
        simulate_clash=simulate_clash,
        form_params=fp,
    )
    final = res.attempts[-1]
    click.echo(
        f"[ai-codegen] ok={res.ok} attempts={len(res.attempts)} source={res.source} "
        f"brep={final.brep_valid} watertight={final.watertight} "
        f"interf={final.interference_mm3:.4f}mm3 script={res.script_path}"
    )
    if not res.ok:
        sys.exit(2)


@main.command("multiboard-check")
@click.option("--board", "board_paths", multiple=True, required=True, type=click.Path(exists=True, dir_okay=False), help="按从下到上顺序传入多个 dut_ir.json 或快照 JSON")
@click.option("--standoff", type=float, default=8.0, show_default=True, help="相邻板间铜柱高度 (mm)")
@click.option("--safety-margin", type=float, default=1.0, show_default=True, help="安全净空余量 (mm)")
@click.option("--assembly-name", default="MultiBoard_Assembly", show_default=True)
def multiboard_check_cmd(board_paths: tuple[str, ...], standoff: float, safety_margin: float, assembly_name: str) -> None:
    """检查多层叠板对齐、板间器件碰撞与推荐铜柱长度。"""
    from jigcraft.cad.multiboard import check_stackup_clearance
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
                mate=None if idx == 0 else BoardMateRule(standoff_mm=standoff),
            )
        )
    rep = check_stackup_clearance(AssemblyIR(assembly_name=assembly_name, boards=layers), safety_margin_mm=safety_margin)
    click.echo(rep.model_dump_json(indent=2))
    if not rep.ok:
        sys.exit(2)


@main.command("multiboard-shell")
@click.option("--board", "board_paths", multiple=True, required=True, type=click.Path(exists=True, dir_okay=False), help="按从下到上顺序传入多个 dut_ir.json 或快照 JSON")
@click.option("--standoff", type=float, default=8.0, show_default=True, help="默认板间铜柱高度 (mm)")
@click.option("--mount-target", type=click.Choice(["standoff_stack", "top_shell"]), default="standoff_stack", show_default=True, help="上层板固定方式")
@click.option("--style", type=click.Choice(["box_rounded", "handheld", "puck", "robot"]), default="box_rounded", show_default=True)
@click.option("--fastener", type=click.Choice(["pin", "m2_insert", "m3_screw"]), default="m2_insert", show_default=True)
@click.option("--auto-fix-standoff", is_flag=True, default=False, help="发现板间碰撞时自动放大铜柱至标准长度")
@click.option("--assembly-name", default="MultiBoard_Assembly", show_default=True)
@click.option("-o", "--output-dir", default="multiboard_out", show_default=True)
def multiboard_shell_cmd(
    board_paths: tuple[str, ...],
    standoff: float,
    mount_target: str,
    style: str,
    fastener: str,
    auto_fix_standoff: bool,
    assembly_name: str,
    output_dir: str,
) -> None:
    """生成多板平行叠层/错位子板/上下盖分装水密外壳、爆炸图与铜柱 BOM。"""
    from jigcraft.cad.multiboard import MultiBoardShellParams, generate_multiboard_enclosure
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
                role="main" if idx == 0 else ("display_top" if mount_target == "top_shell" else "daughter"),
                mount_target="bottom_shell" if idx == 0 else mount_target,  # type: ignore[arg-type]
                dut=dut,
                mate=None if idx == 0 else BoardMateRule(standoff_mm=standoff),
            )
        )
    res = generate_multiboard_enclosure(
        AssemblyIR(assembly_name=assembly_name, boards=layers),
        output_dir,
        MultiBoardShellParams(
            style=style,  # type: ignore[arg-type]
            fastener_type=fastener,  # type: ignore[arg-type]
            auto_fix_standoff=auto_fix_standoff,
        ),
    )
    click.echo(
        f"[multiboard-shell] ok={res.ok} boards={res.board_count} "
        f"interf={res.total_interference_volume_mm3:.4f}mm3 "
        f"exploded={res.exploded_view_png} bom={res.mechanical_bom_md}"
    )
    if not res.ok:
        sys.exit(2)


@main.command("serve")
@click.option("--host", default="127.0.0.1", show_default=True, help="仅建议绑定本地环回地址")
@click.option("--port", type=int, default=18765, show_default=True, help="本地 HTTP 桥接端口")
def serve_cmd(host: str, port: int) -> None:
    """启动本地 HTTP 桥接服务，供嘉立创EDA .eext 伴侣插件一键调用机械审计与异形外壳编译。"""
    from jigcraft.bridge_server import run_bridge_server

    click.echo(f"[jigcraft serve] listening on http://{host}:{port} (Ctrl+C to stop)")
    run_bridge_server(host=host, port=port)


@main.command("tray")
@click.option("--host", default="127.0.0.1", show_default=True, help="仅建议绑定本地环回地址")
@click.option("--port", type=int, default=18765, show_default=True, help="本地 HTTP 桥接端口")
@click.option("--log-dir", default=None, help="日志与托盘脚本目录（默认 %LOCALAPPDATA%\\JigCraft\\logs）")
@click.option("--open-ui", is_flag=True, default=False, help="启动托盘后自动打开工作台 /ui")
@click.option("--script-out", default=None, help="仅导出托盘 .ps1 启动脚本而不拉起窗口")
def tray_cmd(host: str, port: int, log_dir: str | None, open_ui: bool, script_out: str | None) -> None:
    """启动 Windows 原生系统托盘伴侣进程（零额外 GUI 依赖，自动守护桥接服务）。"""
    from jigcraft.tray import run_tray

    out = run_tray(host=host, port=port, log_dir=log_dir, open_ui=open_ui, script_out=script_out)
    if script_out:
        click.echo(f"[jigcraft tray] script exported -> {out}")
    else:
        click.echo(f"[jigcraft tray] launched tray daemon for http://{host}:{port} ({out})")


@main.command("mcp")
def mcp_cmd() -> None:
    """以标准 stdio 模式启动 eprj3-jigcraft MCP Server。"""
    from jigcraft.mcp_server import main as mcp_main

    mcp_main()


if __name__ == "__main__":
    main()
