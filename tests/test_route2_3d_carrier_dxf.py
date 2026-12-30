"""路线 2 (v0.6.0) 测试：离线 Three.js 视口流服务、0-DRC 测试底板规划与 DXF 双向同步 API。"""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from jigcraft.bridge_server import create_bridge_server

ROOT = Path(__file__).resolve().parents[1]
TC03_DXF = ROOT / "examples" / "tc03_ecad_mcad_roundtrip" / "modified_layout.dxf"
EEXT_V06 = ROOT / "eda-extension" / "build" / "dist" / "eprj3-jigcraft-companion_v0.6.0.eext"


def _http_raw(url: str, payload: dict | None = None) -> tuple[int, bytes, str]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


def _http_json(url: str, payload: dict | None = None) -> tuple[int, dict]:
    st, raw, _ = _http_raw(url, payload)
    return st, json.loads(raw.decode("utf-8"))


def _sample_snapshot() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "projectName": "Route2Board",
        "outlines": [[0, 0, 1968.5, 0, 1968.5, 1574.8, 0, 1574.8]],  # 50x40 mm
        "components": [
            {
                "primitiveId": "c1",
                "designator": "U1",
                "name": "MCU",
                "footprint": "QFN-32",
                "layer": 1,
                "x": 984.25,
                "y": 984.25,
                "rotation": 0,
            }
        ],
        "pads": [
            {
                "primitiveId": "p1",
                "componentId": "c1",
                "designator": "U1",
                "padNumber": "1",
                "net": "VCC",
                "layer": 2,
                "x": 500,
                "y": 500,
                "rotation": 0,
                "pad": ["RECT", 47, 47],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
            {
                "primitiveId": "p2",
                "componentId": "c1",
                "designator": "U1",
                "padNumber": "2",
                "net": "GND",
                "layer": 2,
                "x": 700,
                "y": 500,
                "rotation": 0,
                "pad": ["RECT", 47, 47],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
            {
                "primitiveId": "p3",
                "componentId": "c1",
                "designator": "U1",
                "padNumber": "3",
                "net": "SCL",
                "layer": 2,
                "x": 1820,
                "y": 787,
                "rotation": 0,
                "pad": ["RECT", 47, 47],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
        ],
        "vias": [],
    }


def test_route2_bridge_viewer_carrier_and_dxf(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, h = _http_json(f"{base}/health")
        assert st == 200
        assert h["version"] == __import__("jigcraft").__version__
        for ep in ("/ui/viewer3d.js", "/api/viewer-mesh", "/api/plan-carrier-pcb", "/api/sync-dxf"):
            assert ep in h["endpoints"]

        # 1. /ui/viewer3d.js served if built
        bundle_js = ROOT / "eda-extension" / "iframe" / "viewer3d.bundle.js"
        if bundle_js.exists():
            st, js_bytes, ctype = _http_raw(f"{base}/ui/viewer3d.js")
            assert st == 200
            assert "javascript" in ctype
            assert b"JigCraftViewer3D" in js_bytes

        # 2. /api/gen-form returns viewer_bundle + mesh fetch (binary & base64) + 404 guards
        st, form = _http_json(
            f"{base}/api/gen-form",
            {
                "snapshot": _sample_snapshot(),
                "style": "robot",
                "optimize_print_orientation": False,
                "output_dir": str(tmp_path / "form_v06"),
            },
        )
        assert st == 200
        vb = form.get("viewer_bundle")
        assert vb and vb["token"]
        part_keys = {p["key"] for p in vb["parts"]}
        assert {"bottom", "top", "pcb"}.issubset(part_keys)

        token = vb["token"]
        st, raw_stl, _ = _http_raw(f"{base}/api/viewer-mesh?token={token}&part=top")
        assert st == 200 and len(raw_stl) > 84
        st, b64_resp = _http_json(f"{base}/api/viewer-mesh?token={token}&part=pcb&encoding=base64")
        assert st == 200 and b64_resp["ok"] is True and len(base64.b64decode(b64_resp["b64"])) > 84

        # Security / unknown token guards
        st, _ = _http_json(f"{base}/api/viewer-mesh?token=nope&part=top")
        assert st == 404
        st, _ = _http_json(f"{base}/api/viewer-mesh?token={token}&part=../secret")
        assert st == 404

        # 3. /api/plan-carrier-pcb
        st, carrier = _http_json(
            f"{base}/api/plan-carrier-pcb",
            {
                "snapshot": _sample_snapshot(),
                "probe_type": "P75",
                "margin_mm": 8.0,
                "outline_mode": "polygon",
                "output_dir": str(tmp_path / "carrier_v06"),
            },
        )
        assert st == 200 and carrier["ok"] is True
        assert carrier["probe_count"] >= 2
        assert len(carrier["eda_args"]["mountingHolesMil"]) == 4
        assert len(carrier["eda_args"]["probesMil"]) == carrier["probe_count"]
        assert len(carrier["eda_args"]["headerPadsMil"]) == carrier["probe_count"]
        assert len(carrier["overlay_svg_b64"]) > 200

        # Empty-pad board returns 400
        empty_snap = _sample_snapshot()
        empty_snap["pads"] = []
        st, bad_carrier = _http_json(
            f"{base}/api/plan-carrier-pcb",
            {"snapshot": empty_snap, "output_dir": str(tmp_path / "carrier_empty")},
        )
        assert st == 400 and bad_carrier["ok"] is False

        # 4. /api/sync-dxf using TC-03 modified_layout.dxf
        assert TC03_DXF.exists(), f"Missing {TC03_DXF}"
        dxf_b64 = base64.b64encode(TC03_DXF.read_bytes()).decode("ascii")
        st, sync_res = _http_json(
            f"{base}/api/sync-dxf",
            {
                "snapshot": _sample_snapshot(),
                "dxf_b64": dxf_b64,
                "dxf_filename": "modified_layout.dxf",
                "regenerate_3d": True,
                "output_dir": str(tmp_path / "dxf_sync_v06"),
            },
        )
        assert st == 200
        assert "delta_width_mm" in sync_res["diff"]
        assert sync_res["live_apply_args"]["pcbName"].startswith("SyncRoundtrip_")
        assert sync_res["viewer_bundle"] is not None
        assert {p["key"] for p in sync_res["viewer_bundle"]["parts"]}.issuperset({"bottom", "top", "pcb"})

        # Negative security checks on /api/sync-dxf
        st, _ = _http_json(
            f"{base}/api/sync-dxf",
            {"snapshot": _sample_snapshot(), "dxf_b64": dxf_b64, "dxf_filename": "evil.exe"},
        )
        assert st == 400
        st, _ = _http_json(
            f"{base}/api/sync-dxf",
            {"snapshot": _sample_snapshot(), "dxf_b64": "!!!not-base64!!!", "dxf_filename": "bad.dxf"},
        )
        assert st == 400
        huge_b64 = base64.b64encode(b"0" * (11 * 1024 * 1024)).decode("ascii")
        st, _ = _http_json(
            f"{base}/api/sync-dxf",
            {"snapshot": _sample_snapshot(), "dxf_b64": huge_b64, "dxf_filename": "huge.dxf"},
        )
        assert st == 413
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_eext_v06_contains_viewer3d_bundle() -> None:
    if not EEXT_V06.exists():
        return
    with zipfile.ZipFile(EEXT_V06, "r") as zf:
        names = set(zf.namelist())
        assert "iframe/viewer3d.bundle.js" in names
        assert "iframe/panel.html" in names
