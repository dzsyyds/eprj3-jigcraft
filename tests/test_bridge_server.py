"""`.eext` 伴侣插件本地 HTTP 桥接服务 (`bridge_server.py`) 环回集成测试。"""

from __future__ import annotations

import json
import socket
import threading
import urllib.request
from pathlib import Path

from jigcraft.bridge_server import create_bridge_server


def _sample_snapshot() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "projectName": "BridgeTestBoard",
        "outlines": [[0, 0, 1600, 0, 1600, 1200, 0, 1200]],
        "components": [
            {
                "primitiveId": "c1",
                "designator": "U1",
                "name": "ESP32",
                "footprint": "SOIC-8",
                "layer": 1,
                "x": 800,
                "y": 600,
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
                "x": 750,
                "y": 600,
                "rotation": 0,
                "pad": ["RECT", 40, 40],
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
                "x": 850,
                "y": 600,
                "rotation": 0,
                "pad": ["RECT", 40, 40],
                "hole": None,
                "metallization": True,
                "padType": 1,
            },
        ],
        "vias": [],
    }


def _http_json(url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_bridge_server_health_audit_and_gen_form(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, h = _http_json(f"{base}/health")
        assert st == 200
        assert h["ok"] is True
        assert h["version"] == __import__("jigcraft").__version__
        assert "/api/parse-recipe" in h["endpoints"]
        assert "/api/plan-jig" in h["endpoints"]
        assert "/api/panel-dft" in h["endpoints"]
        assert "/api/gen-shell" in h["endpoints"]
        assert "/api/ai-shell" in h["endpoints"]

        st, insp = _http_json(f"{base}/api/inspect", {"snapshot": _sample_snapshot()})
        assert st == 200
        assert insp["ok"] is True
        assert insp["board"]["width_mm"] > 0
        assert insp["board"]["component_count"] == 1
        assert insp["board"]["pad_count"] == 2

        st, audit = _http_json(f"{base}/api/audit", {"snapshot": _sample_snapshot()})
        assert st == 200
        assert audit["project_name"] == "BridgeTestBoard"
        assert audit["ok"] is True
        assert "board" in audit

        out_dir = tmp_path / "bridge_form"
        st, gen = _http_json(
            f"{base}/api/gen-form",
            {"snapshot": _sample_snapshot(), "style": "puck", "output_dir": str(out_dir)},
        )
        assert st == 200
        assert gen["ok"] is True
        assert gen["interference_mm3"] == 0.0
        assert Path(gen["preview_png"]).exists()
        assert (out_dir / "top_shell_printable.stl").exists()
        assert len(gen["files"]) > 0
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_bridge_server_extended_endpoints(tmp_path: Path) -> None:
    """验证 /api/plan-jig、/api/panel-dft、/api/gen-shell 与 /api/ai-shell 全量闭环。"""
    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        snap = _sample_snapshot()

        st, jig = _http_json(
            f"{base}/api/plan-jig",
            {"snapshot": snap, "probe_type": "P75", "generate_3d": False, "output_dir": str(tmp_path / "jig")},
        )
        assert st == 200
        assert jig["ok"] is True
        assert jig["probe_count"] == 2
        assert len(jig["overlay_svg_b64"]) > 100
        assert any(f["name"] == "report.html" for f in jig["files"])

        st, panel = _http_json(
            f"{base}/api/panel-dft",
            {"snapshot": snap, "cols": 2, "rows": 2, "probe_type": "P75", "output_dir": str(tmp_path / "panel")},
        )
        assert st == 200
        assert panel["ok"] is True
        assert panel["slot_count"] == 4
        assert panel["total_probes"] == 8
        assert len(panel["overlay_svg_b64"]) > 100

        st, shell = _http_json(
            f"{base}/api/gen-shell",
            {"snapshot": snap, "shell_type": "T&B", "validate": False, "output_dir": str(tmp_path / "shell")},
        )
        assert st == 200
        assert shell["ok"] is True
        assert Path(shell["epcb2_path"]).exists()
        assert shell["shell_type"] == "T&B"

        st, ai_res = _http_json(
            f"{base}/api/ai-shell",
            {
                "snapshot": snap,
                "provider": "replay",
                "auto_parting_z": True,
                "output_dir": str(tmp_path / "ai"),
            },
        )
        assert st == 200
        assert ai_res["provider"] == "replay"
        assert ai_res["interference_mm3"] == 0.0
        assert len(ai_res["preview_png_b64"]) > 1000
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_bridge_server_ui_hot_reload_endpoints(tmp_path: Path, monkeypatch) -> None:
    """验证 /ui 与 /ui/meta 实时读取磁盘最新 panel.html（免重启、免反复导入 .eext）。"""
    ui_file = tmp_path / "panel.html"
    ui_file.write_text("<html><body>v1-initial</body></html>", encoding="utf-8")
    monkeypatch.setenv("JIGCRAFT_UI_HTML", str(ui_file))

    srv = create_bridge_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st1, meta1 = _http_json(f"{base}/ui/meta")
        assert st1 == 200 and meta1["ok"] is True
        with urllib.request.urlopen(f"{base}/ui", timeout=10) as r1:
            body1 = r1.read().decode("utf-8")
            hash1 = r1.headers.get("X-JigCraft-UI-Hash")
        assert "v1-initial" in body1
        assert hash1 == meta1["sha256"]

        # 模拟修改磁盘 UI 文件（不重启服务）
        ui_file.write_text("<html><body>v2-hot-reloaded</body></html>", encoding="utf-8")
        st2, meta2 = _http_json(f"{base}/ui/meta")
        assert st2 == 200 and meta2["sha256"] != meta1["sha256"]
        with urllib.request.urlopen(f"{base}/ui", timeout=10) as r2:
            body2 = r2.read().decode("utf-8")
            hash2 = r2.headers.get("X-JigCraft-UI-Hash")
        assert "v2-hot-reloaded" in body2
        assert hash2 == meta2["sha256"]
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_bridge_server_chunked_transfer_encoding() -> None:
    """回归测试：嘉立创EDA V4 (Electron 41) 使用 Transfer-Encoding: chunked 无 Content-Length 发送 POST。"""
    srv = create_bridge_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        payload = json.dumps({"snapshot": _sample_snapshot()}).encode("utf-8")
        mid = len(payload) // 2
        c1, c2 = payload[:mid], payload[mid:]
        chunked_body = (
            f"{len(c1):x}\r\n".encode("ascii")
            + c1
            + b"\r\n"
            + f"{len(c2):x}\r\n".encode("ascii")
            + c2
            + b"\r\n0\r\n\r\n"
        )
        req = (
            b"POST /api/audit HTTP/1.1\r\n"
            + f"Host: 127.0.0.1:{port}\r\n".encode("ascii")
            + b"Content-Type: application/json\r\n"
            + b"Transfer-Encoding: chunked\r\n"
            + b"Connection: close\r\n\r\n"
            + chunked_body
        )
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(req)
            chunks: list[bytes] = []
            while True:
                buf = sock.recv(4096)
                if not buf:
                    break
                chunks.append(buf)
        raw = b"".join(chunks).decode("utf-8")
        head, _, body = raw.partition("\r\n\r\n")
        assert "200 OK" in head
        data = json.loads(body)
        assert data["ok"] is True
        assert data["project_name"] == "BridgeTestBoard"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_bridge_server_validation_errors_return_400_json(tmp_path: Path) -> None:
    """非法枚举参数应返回 400 JSON，禁止抛出未捕获异常导致 RemoteDisconnected。"""
    import urllib.error

    def _post_allow_err(url: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        snap = _sample_snapshot()

        st, body = _post_allow_err(
            f"{base}/api/gen-form",
            {"snapshot": snap, "style": "capsule", "output_dir": str(tmp_path / "bad_form")},
        )
        assert st == 400 and body["ok"] is False and "invalid parameters" in body["error"]

        st, body = _post_allow_err(
            f"{base}/api/ai-shell",
            {"snapshot": snap, "provider": "invalid_provider", "output_dir": str(tmp_path / "bad_ai")},
        )
        assert st == 400 and body["ok"] is False and "invalid parameters" in body["error"]

        st, body = _post_allow_err(
            f"{base}/api/ai-codegen",
            {"snapshot": snap, "fastener_type": "glue", "output_dir": str(tmp_path / "bad_cg")},
        )
        assert st == 400 and body["ok"] is False and "invalid parameters" in body["error"]
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)

    ext_iframe = Path(__file__).resolve().parents[1] / "eda-extension" / "iframe"
    panel_text = (ext_iframe / "panel.html").read_text(encoding="utf-8") + "\n" + (
        ext_iframe / "panel.bundle.js"
    ).read_text(encoding="utf-8")
    assert "['RECT', 67, 67]" not in panel_text
    assert '["RECT", 67, 67]' not in panel_text
    assert "['RECT', 67, 67, 0]" in panel_text or '["RECT", 67, 67, 0]' in panel_text
    assert "pcb_Autoroute.start" not in panel_text
    assert "pcb_Document.autoRouting" in panel_text
