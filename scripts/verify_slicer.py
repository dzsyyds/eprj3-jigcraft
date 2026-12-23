"""使用 PrusaSlicer CLI 对导出的外壳与模具 STL/3MF 进行真实切片校验。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def find_slicer(explicit: str | None = None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    for name in ("prusa-slicer-console", "prusa-slicer-console.exe", "prusa-slicer"):
        found = shutil.which(name)
        if found:
            return Path(found)
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"
    if local.exists():
        for exe in sorted(local.glob("PrusaSlicer*/**/prusa-slicer-console.exe")):
            return exe
    for base in (Path("C:/Program Files/Prusa3D/PrusaSlicer"), Path("C:/Program Files (x86)/Prusa3D/PrusaSlicer")):
        cand = base / "prusa-slicer-console.exe"
        if cand.exists():
            return cand
    return None


def _parse_gcode_stats(gcode_path: Path) -> dict[str, Any]:
    layers = 0
    filament_mm = None
    filament_g = None
    est_time = None
    text = gcode_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.startswith(";LAYER_CHANGE"):
            layers += 1
        elif filament_mm is None and line.startswith("; filament used [mm]"):
            m = re.search(r"=\s*([0-9.]+)", line)
            if m:
                filament_mm = float(m.group(1))
        elif filament_g is None and line.startswith("; filament used [g]"):
            m = re.search(r"=\s*([0-9.]+)", line)
            if m:
                filament_g = float(m.group(1))
        elif est_time is None and line.startswith("; estimated printing time (normal mode)"):
            m = re.search(r"=\s*(.+)$", line)
            if m:
                est_time = m.group(1).strip()
    return {
        "layers": layers,
        "filament_mm": filament_mm,
        "filament_g": filament_g,
        "estimated_time": est_time,
    }


def slice_one(
    slicer: Path,
    model_path: Path,
    layer_height: float,
    nozzle_diameter: float,
    tmp_dir: Path,
) -> dict[str, Any]:
    out_gcode = tmp_dir / f"{model_path.parent.name}_{model_path.stem}.gcode"
    cmd = [
        str(slicer),
        "--export-gcode",
        "--layer-height",
        str(layer_height),
        "--nozzle-diameter",
        str(nozzle_diameter),
        "--perimeters",
        "2",
        "--fill-density",
        "15%",
        "--output",
        str(out_gcode),
        str(model_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    repaired = bool(re.search(r"auto[- ]?repaired|non[- ]?manifold|open edges|degenerate", combined, re.I))
    gcode_bytes = out_gcode.stat().st_size if out_gcode.exists() else 0
    stats = _parse_gcode_stats(out_gcode) if gcode_bytes > 0 else {"layers": 0, "filament_mm": None, "filament_g": None, "estimated_time": None}
    ok = proc.returncode == 0 and gcode_bytes > 0 and not repaired
    return {
        "model": str(model_path),
        "exit_code": proc.returncode,
        "gcode_bytes": gcode_bytes,
        "auto_repaired": repaired,
        "ok": ok,
        "stderr_tail": combined[-300:] if not ok else "",
        **stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="使用 PrusaSlicer CLI 对导出的 STL/3MF 执行真实切片校验")
    parser.add_argument("targets", nargs="+", help="STL/3MF 文件或包含它们的目录")
    parser.add_argument("--slicer", default=None, help="prusa-slicer-console.exe 路径")
    parser.add_argument("--layer-height", type=float, default=0.2)
    parser.add_argument("--nozzle-diameter", type=float, default=0.4)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    slicer = find_slicer(args.slicer)
    if slicer is None:
        print("ERROR: 未找到 prusa-slicer-console.exe，请安装 PrusaSlicer 或通过 --slicer 指定路径", file=sys.stderr)
        return 2

    files: list[Path] = []
    for raw in args.targets:
        p = Path(raw)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            files.extend(sorted(p.rglob("*.stl")))
        else:
            print(f"ERROR: 路径不存在: {p}", file=sys.stderr)
            return 2

    if not files:
        print("ERROR: 未找到任何可切片的模型文件", file=sys.stderr)
        return 2

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="jigcraft_slice_") as td:
        tmp_dir = Path(td)
        for f in files:
            r = slice_one(slicer, f, args.layer_height, args.nozzle_diameter, tmp_dir)
            results.append(r)
            tag = "PASS" if r["ok"] else "FAIL"
            print(
                f"{tag:4s} | {f.parent.name}/{f.name:18s} | layers={r['layers']:3d} | "
                f"fil={r['filament_g']}g | time={r['estimated_time']} | repaired={r['auto_repaired']}",
                flush=True,
            )

    if args.json_out:
        Path(args.json_out).write_text(json.dumps({"slicer": str(slicer), "results": results}, indent=2, ensure_ascii=False), encoding="utf-8")

    bad = [r for r in results if not r["ok"]]
    print(f"TOTAL {len(results)}  FAIL {len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
