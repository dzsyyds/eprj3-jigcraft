"""One-click reproduction runner for pytest, 11-board OSHW benchmark,
interactive 3D/2D demo showcase, and 1080p competition demo video.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str]) -> None:
    print(f"\n>>> {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def main() -> int:
    py = sys.executable
    _run([py, "-m", "pytest", "-v", "--junitxml=demo/pytest_results.xml"])
    _run([py, "benchmarks/run_oshw_benchmark.py"])
    _run([py, "scripts/build_demo_showcase.py"])
    _run([py, "scripts/render_demo_video.py"])
    print("\nALL DEMO ARTIFACTS REBUILT AND VERIFIED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
