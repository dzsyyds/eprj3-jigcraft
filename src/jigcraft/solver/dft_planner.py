"""确定性 DFT Pogo-Pin 探针规划器。

根据 DUT 的底面裸露焊盘/通孔与网表，在严格满足探针最小中心距约束下求解最优探针布局，
计算镜像底板坐标，并在遇到无露铜或间距冲突时输出结构化错误码与可执行修复建议。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable

from shapely.geometry import Point, Polygon

from jigcraft.ir.models import (
    PROBE_SPECS,
    DutIR,
    PadRecord,
    ProbeAssignment,
    ProbeIssue,
    ProbePlan,
)

_PRIORITY_NET_RE = re.compile(
    r"^(VBUS|VCC|VBAT|VDD|V33|3V3|5V|GND|AGND|DGND|SWDIO|SWCLK|SWO|NRST|RST|BOOT|TX|RX|SDA|SCL|NE555_OUT|BREATH_RC)",
    re.I,
)


@dataclass
class _Candidate:
    primitive_id: str
    kind: str  # "pad" | "via"
    designator: str
    pad_number: str
    x_mm: float
    y_mm: float
    score: float
    notes: list[str]


def _dist(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(x1 - x2, y1 - y2)


def _select_target_nets(
    dut_ir: DutIR,
    requested_nets: Iterable[str] | None,
    allow_vias: bool = False,
) -> list[str]:
    if requested_nets:
        return [n.strip() for n in requested_nets if n.strip()]

    exposed_nets = {p.net for p in dut_ir.pads if p.net and p.is_exposed_bottom}
    if allow_vias:
        exposed_nets |= {v.net for v in dut_ir.vias if v.net and not v.tented_bottom}

    named = [n for n in dut_ir.nets.keys() if n and not n.startswith("$")]
    pool = [n for n in named if n in exposed_nets] if exposed_nets else named
    priority = [n for n in pool if _PRIORITY_NET_RE.match(n)]
    others = [n for n in pool if n not in priority]
    selected = priority + others
    if not selected:
        selected = list(dut_ir.nets.keys())
    return selected[:16]


def _determine_alignment(dut_ir: DutIR) -> str:
    holes = dut_ir.mounting_holes
    if len(holes) < 2:
        return "corner_l_recess"
    max_d = 0.0
    for i in range(len(holes)):
        for j in range(i + 1, len(holes)):
            max_d = max(max_d, _dist(holes[i].x_mm, holes[i].y_mm, holes[j].x_mm, holes[j].y_mm))
    return "mounting_holes" if max_d >= 10.0 else "corner_l_recess"


def _score_pad_candidate(
    pad: PadRecord,
    outline_poly: Polygon,
    bottom_boxes: list[tuple[float, float, float, float]],
) -> _Candidate:
    score = 0.0
    notes: list[str] = []

    if pad.pad_type == 1:
        score += 100.0
        notes.append("专用测试焊盘(+100)")
    if pad.side == "through":
        score += 50.0
        notes.append("通孔焊盘(+50)")
    elif pad.side == "bottom":
        score += 25.0
        notes.append("底面贴片焊盘(+25)")

    min_dim = min(pad.width_mm, pad.height_mm)
    if min_dim >= 1.0:
        score += 20.0
    else:
        score += round(10.0 * min_dim, 2)

    pt = Point(pad.x_mm, pad.y_mm)
    edge_dist = outline_poly.exterior.distance(pt) if outline_poly.contains(pt) else 0.0
    if edge_dist >= 2.0:
        score += 15.0
    elif edge_dist < 1.0:
        score -= 30.0
        notes.append(f"距板边过近({edge_dist:.2f}mm)")

    if bottom_boxes:
        min_comp_d = min(
            max(bx0 - pad.x_mm, 0.0, pad.x_mm - bx1) ** 2 + max(by0 - pad.y_mm, 0.0, pad.y_mm - by1) ** 2
            for bx0, by0, bx1, by1 in bottom_boxes
        ) ** 0.5
        if min_comp_d >= 1.5:
            score += 15.0
        elif min_comp_d < 0.5:
            score -= 20.0
            notes.append("邻近底面器件")

    return _Candidate(
        primitive_id=pad.primitive_id,
        kind="pad",
        designator=pad.designator,
        pad_number=pad.pad_number,
        x_mm=pad.x_mm,
        y_mm=pad.y_mm,
        score=round(score, 2),
        notes=notes,
    )


def _suggest_testpoint(
    net: str,
    dut_ir: DutIR,
    outline_poly: Polygon,
    placed: list[tuple[str, float, float]],
    min_pitch_mm: float,
) -> tuple[float, float] | None:
    """在底面空闲安全区域为无露铜网络建议测试点坐标。"""
    net_pads = [p for p in dut_ir.pads if p.net == net]
    if net_pads:
        cx = sum(p.x_mm for p in net_pads) / len(net_pads)
        cy = sum(p.y_mm for p in net_pads) / len(net_pads)
    else:
        min_x, min_y, max_x, max_y = dut_ir.outline.bbox_mm
        cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0

    safe_poly = outline_poly.buffer(-2.0)
    if safe_poly.is_empty:
        safe_poly = outline_poly.buffer(-0.8)
    if safe_poly.is_empty:
        return None

    min_x, min_y, max_x, max_y = safe_poly.bounds
    best_pt: tuple[float, float] | None = None
    best_d = float("inf")
    step = 1.5
    x = min_x
    while x <= max_x + 1e-6:
        y = min_y
        while y <= max_y + 1e-6:
            if safe_poly.contains(Point(x, y)):
                if all(_dist(x, y, px, py) >= min_pitch_mm for _, px, py in placed):
                    d = _dist(x, y, cx, cy)
                    if d < best_d:
                        best_d = d
                        best_pt = (round(x, 2), round(y, 2))
            y += step
        x += step
    return best_pt


def plan_probes(
    dut_ir: DutIR,
    target_nets: Iterable[str] | None = None,
    probe_type: str = "P75",
    allow_vias: bool = False,
    allow_downgrade: bool = False,
) -> ProbePlan:
    """确定性求解 DFT 探针布局与镜像底板坐标。"""
    if probe_type not in PROBE_SPECS:
        raise ValueError(f"不支持的探针规格: {probe_type}，可选: {list(PROBE_SPECS.keys())}")

    default_spec = PROBE_SPECS[probe_type]
    nets = _select_target_nets(dut_ir, target_nets, allow_vias=allow_vias)
    outline_poly = Polygon(dut_ir.outline.points_mm)
    if not outline_poly.is_valid:
        outline_poly = outline_poly.buffer(0)

    bottom_boxes = [c.bbox_mm for c in dut_ir.components if c.side == "bottom" and c.bbox_mm is not None]

    # 收集每个目标网络的底面可探测候选点
    candidates_by_net: dict[str, list[_Candidate]] = {}
    issues: list[ProbeIssue] = []
    solvable_nets: list[str] = []

    for net in nets:
        if net not in dut_ir.nets:
            issues.append(
                ProbeIssue(
                    net=net,
                    code="NET_NOT_FOUND",
                    severity="error",
                    message=f"网表中不存在目标网络 '{net}'。",
                    suggested_action="请核对原理图/PCB 网络名称。",
                )
            )
            continue

        cands: list[_Candidate] = []
        for p in dut_ir.pads:
            if p.net == net and p.is_exposed_bottom:
                cands.append(_score_pad_candidate(p, outline_poly, bottom_boxes))

        if allow_vias:
            for v in dut_ir.vias:
                if v.net == net and not v.tented_bottom:
                    cands.append(
                        _Candidate(
                            primitive_id=v.primitive_id,
                            kind="via",
                            designator="VIA",
                            pad_number="",
                            x_mm=v.x_mm,
                            y_mm=v.y_mm,
                            score=10.0,
                            notes=["底面开窗过孔(+10)"],
                        )
                    )

        cands.sort(key=lambda c: c.score, reverse=True)
        candidates_by_net[net] = cands
        if not cands:
            issues.append(
                ProbeIssue(
                    net=net,
                    code="NO_EXPOSED_BOTTOM_PAD",
                    severity="error",
                    message=f"网络 '{net}' 在底面无任何裸露焊盘或通孔，无法从底面针床探测。",
                    suggested_action="请在底面添加测试焊盘 (Test Pad) 或取消过孔底面盖油。",
                    suggested_testpoint_mm=None,
                )
            )
        else:
            solvable_nets.append(net)

    # MRV 启发式：候选点越少的网络越先分配
    ordered_nets = sorted(solvable_nets, key=lambda n: len(candidates_by_net[n]))

    # 回溯求解全集（带步数上限防极端退化）
    solution: dict[str, _Candidate] = {}
    states_visited = 0
    max_states = 5000

    def _backtrack(idx: int, current: dict[str, _Candidate], min_pitch: float) -> bool:
        nonlocal states_visited
        if idx == len(ordered_nets):
            solution.update(current)
            return True
        if states_visited >= max_states:
            return False
        states_visited += 1

        net = ordered_nets[idx]
        for cand in candidates_by_net[net]:
            if all(_dist(cand.x_mm, cand.y_mm, other.x_mm, other.y_mm) >= min_pitch for other in current.values()):
                current[net] = cand
                if _backtrack(idx + 1, current, min_pitch):
                    return True
                del current[net]
        return False

    probe_types_by_net: dict[str, str] = {n: probe_type for n in ordered_nets}
    placed_coords: list[tuple[str, float, float]] = []

    if ordered_nets and _backtrack(0, {}, default_spec.min_pitch_mm):
        placed_coords = [(n, c.x_mm, c.y_mm) for n, c in solution.items()]
    else:
        # 回溯无法全部满足默认针距：逐个贪心分配并精确诊断冲突或按策略降级
        for net in ordered_nets:
            cands = candidates_by_net[net]
            assigned = False
            for cand in cands:
                if all(_dist(cand.x_mm, cand.y_mm, px, py) >= default_spec.min_pitch_mm for _, px, py in placed_coords):
                    solution[net] = cand
                    placed_coords.append((net, cand.x_mm, cand.y_mm))
                    assigned = True
                    break

            if assigned:
                continue

            # 找出最佳候选点及其最严重的间距冲突对象
            best_cand = cands[0]
            min_d = float("inf")
            conflict_net: str | None = None
            for pn, px, py in placed_coords:
                d = _dist(best_cand.x_mm, best_cand.y_mm, px, py)
                if d < min_d:
                    min_d = d
                    conflict_net = pn

            # 若允许降级，检查是否可降级为更细探针
            downgraded_type: str | None = None
            if allow_downgrade:
                downgrade_order = [t for t in ("P100", "P75", "P50") if PROBE_SPECS[t].min_pitch_mm < default_spec.min_pitch_mm]
                for dt in downgrade_order:
                    dt_pitch = PROBE_SPECS[dt].min_pitch_mm
                    for cand in cands:
                        if all(_dist(cand.x_mm, cand.y_mm, px, py) >= dt_pitch for _, px, py in placed_coords):
                            downgraded_type = dt
                            solution[net] = cand
                            probe_types_by_net[net] = dt
                            placed_coords.append((net, cand.x_mm, cand.y_mm))
                            issues.append(
                                ProbeIssue(
                                    net=net,
                                    code="DOWNGRADED_PROBE_TYPE",
                                    severity="warning",
                                    message=f"网络 '{net}' 因与 '{conflict_net}' 距离 ({min_d:.2f}mm < {default_spec.min_pitch_mm}mm) 冲突，已自动降级为 {dt} ({dt_pitch}mm)。",
                                    conflicting_net=conflict_net,
                                    min_distance_mm=round(min_d, 3),
                                    suggested_action=f"已自动降级为 {dt} 探针；如需统一针型请拉大焊盘间距。",
                                )
                            )
                            assigned = True
                            break
                    if assigned:
                        break

            if not assigned:
                hint = (
                    "建议降级为 P50 (1.27mm) 或错层探测。"
                    if min_d >= PROBE_SPECS["P50"].min_pitch_mm
                    else f"最小间距仅 {min_d:.2f}mm（低于 P50 极限 1.27mm），建议错层探测或另引测试点。"
                )
                issues.append(
                    ProbeIssue(
                        net=net,
                        code="PITCH_CONFLICT",
                        severity="error",
                        message=f"网络 '{net}' 与 '{conflict_net}' 间距仅 {min_d:.2f}mm，违反 {probe_type} 最小间距 {default_spec.min_pitch_mm}mm 约束。",
                        conflicting_net=conflict_net,
                        min_distance_mm=round(min_d, 3),
                        suggested_action=hint,
                    )
                )

    # 为无露铜错误补齐建议测试点坐标（避开已分配探针）
    for issue in issues:
        if issue.code == "NO_EXPOSED_BOTTOM_PAD":
            issue.suggested_testpoint_mm = _suggest_testpoint(
                issue.net, dut_ir, outline_poly, placed_coords, default_spec.min_pitch_mm
            )

    # 镜像坐标计算 (沿板框中心 X 轴左右镜像，Y 轴保持不变)
    min_x, _, max_x, _ = dut_ir.outline.bbox_mm
    mirror_axis_x = round((min_x + max_x) / 2.0, 4)

    probes: list[ProbeAssignment] = []
    # 按原始目标网络顺序输出，便于对照
    idx_counter = 1
    for net in nets:
        if net not in solution:
            continue
        cand = solution[net]
        carrier_x = round(2.0 * mirror_axis_x - cand.x_mm, 4)
        carrier_y = round(cand.y_mm, 4)
        probes.append(
            ProbeAssignment(
                probe_index=idx_counter,
                net=net,
                probe_type=probe_types_by_net.get(net, probe_type),
                source_primitive_id=cand.primitive_id,
                source_kind=cand.kind,  # type: ignore[arg-type]
                designator=cand.designator,
                pad_number=cand.pad_number,
                dut_x_mm=cand.x_mm,
                dut_y_mm=cand.y_mm,
                carrier_x_mm=carrier_x,
                carrier_y_mm=carrier_y,
                score=cand.score,
                notes=cand.notes,
            )
        )
        idx_counter += 1

    min_inter_dist: float | None = None
    if len(probes) >= 2:
        dists = [
            _dist(probes[i].dut_x_mm, probes[i].dut_y_mm, probes[j].dut_x_mm, probes[j].dut_y_mm)
            for i in range(len(probes))
            for j in range(i + 1, len(probes))
        ]
        min_inter_dist = round(min(dists), 4)

    coverage = round(len(probes) / len(nets), 4) if nets else 1.0
    has_errors = any(i.severity == "error" for i in issues)

    return ProbePlan(
        project_name=dut_ir.project_name,
        default_probe_type=probe_type,
        mirror_axis_x_mm=mirror_axis_x,
        alignment_strategy=_determine_alignment(dut_ir),  # type: ignore[arg-type]
        target_nets=nets,
        probes=probes,
        issues=issues,
        coverage_ratio=coverage,
        min_inter_probe_distance_mm=min_inter_dist,
        ok=not has_errors,
    )
