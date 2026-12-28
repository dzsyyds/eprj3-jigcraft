"""AI 自然语言/概念图 -> 外部 3D 网格 -> 工程化外壳端到端管线测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest import mock

import numpy as np
import pytest
import trimesh
from click.testing import CliRunner

from jigcraft import mcp_server
from jigcraft.ai.mesh_providers import MeshGenerationRequest, fetch_ai_mesh, run_ai_prompt_to_enclosure
from jigcraft.cli import main as cli_main
from jigcraft.ir.models import DutIR

ROOT = Path(__file__).resolve().parent.parent
TC02_IR = ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"
TC06_GLB = ROOT / "examples" / "tc06_ai_prompt_enclosure" / "raw_ai_shell.glb"
COLAB_NB = ROOT / "notebooks" / "ai_prompt_to_enclosure_colab.ipynb"


def _make_yup_glb_bytes() -> bytes:
    box = trimesh.creation.box(extents=[60.0, 52.0, 50.0])
    rot = trimesh.transformations.rotation_matrix(-np.pi / 2.0, [1.0, 0.0, 0.0])
    box.apply_transform(rot)
    return bytes(box.export(file_type="glb"))


def test_fetch_ai_mesh_fail_loudly_without_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIPO_API_KEY", raising=False)
    monkeypatch.delenv("MESHY_API_KEY", raising=False)
    monkeypatch.delenv("JIGCRAFT_HUNYUAN_URL", raising=False)

    with pytest.raises(RuntimeError, match="TRIPO_API_KEY"):
        fetch_ai_mesh(MeshGenerationRequest(provider="tripo", prompt="robot"), tmp_path / "t")

    with pytest.raises(RuntimeError, match="MESHY_API_KEY"):
        fetch_ai_mesh(MeshGenerationRequest(provider="meshy", prompt="robot"), tmp_path / "m")

    with pytest.raises(RuntimeError, match="JIGCRAFT_HUNYUAN_URL"):
        fetch_ai_mesh(MeshGenerationRequest(provider="hunyuan_http", prompt="robot"), tmp_path / "h")


def test_fetch_ai_mesh_mocked_providers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    glb_bytes = _make_yup_glb_bytes()

    class _FakeResp:
        def __init__(self, payload: bytes, ctype: str = "application/json") -> None:
            self._payload = payload
            self.headers = {"Content-Type": ctype}

        def read(self) -> bytes:
            return self._payload

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    import ipaddress

    # 1) hunyuan_http returning raw binary .glb
    with mock.patch("urllib.request.OpenerDirector.open", return_value=_FakeResp(glb_bytes, "model/gltf-binary")):
        res_h = fetch_ai_mesh(
            MeshGenerationRequest(
                provider="hunyuan_http",
                prompt="robot",
                endpoint_url="http://127.0.0.1:9999/gen",
            ),
            tmp_path / "hunyuan",
        )
        assert Path(res_h.mesh_path).exists()
        assert res_h.watertight_raw is True

    fake_public_ips = [ipaddress.ip_address("93.184.216.34")]
    # 2) tripo create -> poll -> download
    monkeypatch.setenv("TRIPO_API_KEY", "dummy-tripo")
    tripo_seq = [
        _FakeResp(json.dumps({"data": {"task_id": "t-1"}}).encode("utf-8")),
        _FakeResp(json.dumps({"data": {"status": "success", "output": {"model": "https://cdn.example/m.glb"}}}).encode("utf-8")),
        _FakeResp(glb_bytes, "model/gltf-binary"),
    ]
    with (
        mock.patch("jigcraft.net_guard._resolve_host_ips", return_value=fake_public_ips),
        mock.patch("urllib.request.OpenerDirector.open", side_effect=tripo_seq),
    ):
        res_t = fetch_ai_mesh(MeshGenerationRequest(provider="tripo", prompt="robot"), tmp_path / "tripo")
        assert res_t.provider == "tripo"
        assert res_t.faces_raw > 0

    # 3) meshy create -> poll -> download
    monkeypatch.setenv("MESHY_API_KEY", "dummy-meshy")
    meshy_seq = [
        _FakeResp(json.dumps({"result": "m-1"}).encode("utf-8")),
        _FakeResp(json.dumps({"status": "SUCCEEDED", "model_urls": {"glb": "https://cdn.example/m2.glb"}}).encode("utf-8")),
        _FakeResp(glb_bytes, "model/gltf-binary"),
    ]
    with (
        mock.patch("jigcraft.net_guard._resolve_host_ips", return_value=fake_public_ips),
        mock.patch("urllib.request.OpenerDirector.open", side_effect=meshy_seq),
    ):
        res_m = fetch_ai_mesh(MeshGenerationRequest(provider="meshy", prompt="robot"), tmp_path / "meshy")
        assert res_m.provider == "meshy"
        assert res_m.faces_raw > 0


def test_tc06_replay_cli_and_mcp_pipeline(tmp_path: Path) -> None:
    assert TC06_GLB.exists(), f"Missing replay fixture: {TC06_GLB}"

    # Direct Python pipeline
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    out_py = tmp_path / "py_out"
    res = run_ai_prompt_to_enclosure(
        dut,
        out_py,
        MeshGenerationRequest(provider="replay", mesh_path=str(TC06_GLB), up_axis="y"),
    )
    assert isinstance(res.mesh_generation.watertight_raw, bool)
    assert res.form_result.ok is True
    assert res.form_result.total_interference_volume_mm3 == 0.0
    assert Path(res.summary_json).exists()
    assert (out_py / "top_shell_printable.stl").exists()
    assert (out_py / "bottom_shell_printable.stl").exists()

    # CLI `jigcraft ai-shell`
    out_cli = tmp_path / "cli_out"
    runner = CliRunner()
    cli_res = runner.invoke(
        cli_main,
        [
            "ai-shell",
            str(TC02_IR),
            "--provider",
            "replay",
            "--mesh",
            str(TC06_GLB),
            "--mesh-up-axis",
            "y",
            "--auto-repair-mesh",
            "-o",
            str(out_cli),
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    assert (out_cli / "ai_enclosure_summary.json").exists()

    # MCP `generate_ai_shell_tool` registered and callable
    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert "generate_ai_shell_tool" in {t.name for t in tools}
    out_mcp = tmp_path / "mcp_out"
    mcp_res = mcp_server.generate_ai_shell_tool(
        dut_ir_path=str(TC02_IR),
        output_dir=str(out_mcp),
        provider="replay",
        mesh_path=str(TC06_GLB),
    )
    assert mcp_res["form_result"]["ok"] is True
    assert Path(mcp_res["summary_json"]).exists()


def test_colab_notebook_valid_structure() -> None:
    nb = json.loads(COLAB_NB.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    cells = nb.get("cells", [])
    assert len(cells) >= 6
    code_cells = [c for c in cells if c.get("cell_type") == "code"]
    assert any("Hunyuan3DDiTFlowMatchingPipeline" in "".join(c.get("source", [])) for c in code_cells)
    assert any("jigcraft ai-shell" in "".join(c.get("source", [])) for c in code_cells)
