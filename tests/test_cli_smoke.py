"""CLI 端到端冒烟测试。"""

from pathlib import Path
from click.testing import CliRunner

from jigcraft.cli import main

FIXTURE_TC04 = Path(__file__).resolve().parent.parent / "examples" / "tc04_dense_conflict" / "dut_ir.json"


def test_cli_plan_smoke(tmp_path: Path):
    runner = CliRunner()
    out_json = tmp_path / "probe_plan.json"
    out_svg = tmp_path / "overlay.svg"
    res = runner.invoke(
        main,
        [
            "plan",
            str(FIXTURE_TC04),
            "--nets",
            "GND,VCC_3V3",
            "--probe-type",
            "P75",
            "-o",
            str(out_json),
            "--svg",
            str(out_svg),
        ],
    )
    assert res.exit_code == 0, res.output
    assert out_json.is_file()
    assert out_svg.is_file()
    assert "<svg" in out_svg.read_text(encoding="utf-8")
