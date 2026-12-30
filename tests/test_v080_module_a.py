"""v0.8.0 Module A 回归测试：版本握手/426 门禁、JobManager (SSE/取消/持久化)、器件高度覆写。"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from jigcraft.bridge_server import create_bridge_server
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.extractor import apply_component_overrides, extract_from_snapshot_json
from jigcraft.job_manager import JobManager


def _make_snapshot() -> dict:
    return {
        "projectName": "ModA_TestBoard",
        "projectUuid": "proj-moda-001",
        "thickness_mm": 1.6,
        "outlines": [["R", 0, 1600, 2000, 1600, 0, 0]],
        "components": [
            {
                "primitiveId": "c1",
                "designator": "U1",
                "name": "MysteryChip",
                "footprint": "CUSTOM_UNKNOWN",
                "layer": 1,
                "x": 1000,
                "y": 800,
                "rotation": 0,
            },
            {
                "primitiveId": "c2",
                "designator": "J1",
                "name": "PinHeader 1x4",
                "footprint": "HDR-1X4-2.54",
                "layer": 1,
                "x": 400,
                "y": 800,
                "rotation": 0,
            },
        ],
        "pads": [
            {"primitiveId": "p1", "componentId": "c1", "designator": "U1", "padNumber": "1", "net": "GND", "layer": 1, "x": 960, "y": 800, "pad": ["RECT", 40, 40], "hole": None, "metallization": True},
            {"primitiveId": "p2", "componentId": "c1", "designator": "U1", "padNumber": "2", "net": "3V3", "layer": 1, "x": 1040, "y": 800, "pad": ["RECT", 40, 40], "hole": None, "metallization": True},
            {"primitiveId": "mh1", "designator": "MH1", "padNumber": "1", "net": "", "layer": 11, "x": 160, "y": 160, "pad": ["ELLIPSE", 140, 140], "hole": ["ROUND", 118], "metallization": False},
            {"primitiveId": "mh2", "designator": "MH2", "padNumber": "1", "net": "", "layer": 11, "x": 1840, "y": 160, "pad": ["ELLIPSE", 140, 140], "hole": ["ROUND", 118], "metallization": False},
            {"primitiveId": "mh3", "designator": "MH3", "padNumber": "1", "net": "", "layer": 11, "x": 1840, "y": 1440, "pad": ["ELLIPSE", 140, 140], "hole": ["ROUND", 118], "metallization": False},
            {"primitiveId": "mh4", "designator": "MH4", "padNumber": "1", "net": "", "layer": 11, "x": 160, "y": 1440, "pad": ["ELLIPSE", 140, 140], "hole": ["ROUND", 118], "metallization": False},
        ],
        "vias": [],
    }


def test_version_handshake_and_426_gate(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/ui/meta", timeout=5) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        assert meta["bridge_version"] == __import__("jigcraft").__version__
        assert meta["api_version"] == 2
        assert meta["min_extension_version"] == "0.7.1"

        with urllib.request.urlopen(f"{base}/health", timeout=5) as resp:
            h = json.loads(resp.read().decode("utf-8"))
        assert h["version"] == __import__("jigcraft").__version__
        assert h["api_version"] == 2

        # 旧版 0.3.0 请求必须返回 426 UPGRADE_REQUIRED
        req_old = urllib.request.Request(
            f"{base}/api/audit",
            data=json.dumps({"snapshot": _make_snapshot()}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "X-JigCraft-Ext-Version": "0.3.0"},
        )
        try:
            urllib.request.urlopen(req_old, timeout=5)
            raise AssertionError("expected HTTP 426 for old extension version")
        except urllib.error.HTTPError as exc:
            assert exc.code == 426
            body = json.loads(exc.read().decode("utf-8"))
            assert body["code"] == "UPGRADE_REQUIRED"

        # 0.7.1 和 0.8.0 正常放行
        for ver in ("0.7.1", "0.8.0"):
            req_ok = urllib.request.Request(
                f"{base}/api/audit",
                data=json.dumps({"snapshot": _make_snapshot()}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json", "X-JigCraft-Ext-Version": ver},
            )
            with urllib.request.urlopen(req_ok, timeout=10) as resp:
                assert resp.status == 200
                data = json.loads(resp.read().decode("utf-8"))
                assert "uncertain_components" in data
    finally:
        srv.shutdown()
        srv.server_close()


def test_job_manager_concurrency_sse_cancel_and_persistence(tmp_path: Path) -> None:
    jm = JobManager(tmp_path, max_workers=2)
    active = 0
    max_seen = 0
    lock = threading.Lock()

    def _quick_job(_jid, cancel_ev, progress_cb, _reg, _unreg):
        nonlocal active, max_seen
        with lock:
            active += 1
            max_seen = max(max_seen, active)
        try:
            progress_cb("step1", 40, "running step 1")
            time.sleep(0.15)
            progress_cb("step2", 80, "running step 2")
            return {"ok": True, "project_name": "P_Job", "output_dir": str(tmp_path)}
        finally:
            with lock:
                active -= 1

    r1 = jm.submit("gen_form", _quick_job, project_name="J1")
    r2 = jm.submit("gen_form", _quick_job, project_name="J2")
    r3 = jm.submit("gen_form", _quick_job, project_name="J3")
    sub_q = jm.subscribe(r1["job_id"])
    assert sub_q is not None
    events = []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        pkt = sub_q.get(timeout=2.0)
        if pkt is None:
            break
        events.append(pkt["event"])
    assert "progress" in events
    assert "done" in events

    # 等待其余完成
    for jid in (r2["job_id"], r3["job_id"]):
        t0 = time.monotonic()
        while time.monotonic() - t0 < 5.0:
            j = jm.get_job(jid)
            if j and j["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.05)
    assert max_seen <= 2

    # 子进程取消测试
    def _sleep_proc_job(_jid, cancel_ev, progress_cb, reg_proc, unreg_proc):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        reg_proc(proc)
        try:
            while proc.poll() is None:
                if cancel_ev.is_set():
                    break
                time.sleep(0.05)
            if cancel_ev.is_set():
                from jigcraft.job_manager import JobCancelledError

                raise JobCancelledError("cancelled")
            return {"ok": True}
        finally:
            unreg_proc(proc)

    rc = jm.submit("ai_codegen", _sleep_proc_job, project_name="CancelMe")
    time.sleep(0.2)
    t_cancel = time.monotonic()
    jm.cancel(rc["job_id"])
    while time.monotonic() - t_cancel < 3.0:
        jc = jm.get_job(rc["job_id"])
        if jc and jc["status"] == "cancelled":
            break
        time.sleep(0.05)
    assert jm.get_job(rc["job_id"])["status"] == "cancelled"
    assert (time.monotonic() - t_cancel) < 2.5

    # 重启后加载 jobs_index.json 历史
    jm.shutdown()
    jm2 = JobManager(tmp_path, max_workers=2)
    ids = {j["job_id"] for j in jm2.list_jobs()}
    assert r1["job_id"] in ids
    assert rc["job_id"] in ids
    jm2.shutdown()


def test_uncertain_component_override_and_cavity_impact(tmp_path: Path) -> None:
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps(_make_snapshot()), encoding="utf-8")
    dut_base = extract_from_snapshot_json(snap_path)
    rep = audit_dut(dut_base)
    des_set = {c["designator"] for c in rep.uncertain_components}
    assert "U1" in des_set  # default_fallback
    assert "J1" in des_set  # header role

    # 覆写 U1 高度到 18mm 并对比外壳高度变化
    res_base = generate_form_enclosure(
        dut_base, tmp_path / "base_shell", FormShellParams(draft_analysis=False, optimize_print_orientation=False)
    )
    dut_ov = extract_from_snapshot_json(snap_path)
    cnt = apply_component_overrides(dut_ov, [{"designator": "U1", "height_mm": 18.0, "keepout_action": "avoid"}])
    assert cnt == 1
    u1 = next(c for c in dut_ov.components if c.designator == "U1")
    assert u1.height_source == "user_override"
    assert u1.height_mm == 18.0
    res_ov = generate_form_enclosure(
        dut_ov, tmp_path / "ov_shell", FormShellParams(draft_analysis=False, optimize_print_orientation=False)
    )
    assert res_ov.outer_extents_mm[2] > res_base.outer_extents_mm[2] + 6.0

    # 桥接持久化 API 验证
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        req_save = urllib.request.Request(
            f"{base}/api/component-overrides",
            data=json.dumps(
                {"project": "proj-moda-001", "overrides": [{"designator": "U1", "height_mm": 14.5, "keepout_action": "top_cutout"}]}
            ).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req_save, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["ok"] is True
        with urllib.request.urlopen(f"{base}/api/component-overrides?project=proj-moda-001", timeout=5) as resp:
            loaded = json.loads(resp.read().decode("utf-8"))["overrides"]
        assert len(loaded) == 1
        assert loaded[0]["height_mm"] == 14.5
        assert loaded[0]["keepout_action"] == "top_cutout"
    finally:
        srv.shutdown()
        srv.server_close()
