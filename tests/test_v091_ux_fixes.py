"""v0.9.1 Bug fixes & UX upgrades verification tests."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from jigcraft.bridge_server import BRIDGE_VERSION, create_bridge_server


def _get_json(url: str) -> tuple[int, dict[str, Any]]:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_json(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-JigCraft-Ext-Version": BRIDGE_VERSION},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _poll_job(base: str, job_id: str, timeout_s: float = 90.0) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        st, body = _get_json(f"{base}/api/jobs/{job_id}")
        assert st == 200
        job = body["job"]
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.35)
    raise AssertionError(f"job {job_id} did not finish within {timeout_s}s")


def test_v091_demo_board_audit_open_dir_and_async_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIGCRAFT_DISABLE_OS_OPEN", "1")
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        st, health = _get_json(f"{base}/health")
        assert st == 200
        assert health["version"] == __import__("jigcraft").__version__
        assert "/api/demo-board" in health["endpoints"]
        assert "/api/open-dir" in health["endpoints"]

        # 1) Demo single board
        st, demo = _get_json(f"{base}/api/demo-board")
        assert st == 200 and demo["ok"] is True
        dut_ir = demo["dut_ir"]
        assert demo["board"]["project_name"] == "Demo_MainBoard"
        assert demo["board"]["width_mm"] == 60.0
        assert demo["board"]["pad_count"] >= 6
        assert demo["board"]["mounting_hole_count"] == 4

        # 2) Direct DutIR accepted by /api/audit
        st, audit = _post_json(f"{base}/api/audit", {"snapshot": dut_ir})
        assert st == 200 and audit["ok"] is True

        # 3) /api/open-dir security confinement
        inside_dir = tmp_path / "sample_out"
        inside_dir.mkdir()
        st, ok_open = _post_json(f"{base}/api/open-dir", {"path": str(inside_dir)})
        assert st == 200 and ok_open["ok"] is True and ok_open["dry_run"] is True

        outside_dir = tmp_path.parent
        st, err_out = _post_json(f"{base}/api/open-dir", {"path": str(outside_dir)})
        assert st == 403 and err_out["ok"] is False

        st, err_missing = _post_json(f"{base}/api/open-dir", {"path": str(tmp_path / "does_not_exist")})
        assert st == 404 and err_missing["ok"] is False

        # 4) Async /api/jobs plan_jig (generate_3d=True) regression test for render_png_path fix
        st, sub_jig = _post_json(
            f"{base}/api/jobs",
            {"kind": "plan_jig", "snapshot": dut_ir, "generate_3d": True, "build_report": True},
        )
        assert st == 202 and sub_jig["job_id"]
        job_jig = _poll_job(base, sub_jig["job_id"])
        assert job_jig["status"] == "completed", job_jig.get("error")
        res_jig = job_jig["result"]
        assert res_jig["board"]["project_name"] == "Demo_MainBoard"
        assert res_jig["overlay_svg_b64"]
        assert res_jig["preview_png_b64"]
        assert res_jig["viewer_bundle"] is not None

        # 5) Async /api/jobs gen_form returns full result including board & viewer_bundle
        st, sub_form = _post_json(
            f"{base}/api/jobs",
            {"kind": "gen_form", "snapshot": dut_ir, "style": "handheld", "fastener_type": "pin"},
        )
        assert st == 202 and sub_form["job_id"]
        job_form = _poll_job(base, sub_form["job_id"])
        assert job_form["status"] == "completed", job_form.get("error")
        res_form = job_form["result"]
        assert res_form["board"]["project_name"] == "Demo_MainBoard"
        assert res_form["preview_png_b64"]
        assert res_form["viewer_bundle"] is not None
    finally:
        srv.shutdown()
        srv.job_manager.shutdown()
        srv.server_close()
