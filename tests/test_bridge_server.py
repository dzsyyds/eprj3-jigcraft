"""`.eext` 伴侣插件本地 HTTP 桥接服务 (`bridge_server.py`) 环回集成测试。"""

from __future__ import annotations

import json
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
                "layer": 1,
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
                "layer": 1,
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
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_bridge_server_health_audit_and_gen_form(tmp_path: Path) -> None:
    srv = create_bridge_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, h = _http_json(f"{base}/health")
        assert st == 200
        assert h["ok"] is True

        st, audit = _http_json(f"{base}/api/audit", {"snapshot": _sample_snapshot()})
        assert st == 200
        assert audit["project_name"] == "BridgeTestBoard"
        assert audit["ok"] is True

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
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_bridge_server_chunked_transfer_encoding() -> None:
    """回归测试：嘉立创EDA V4 (Electron 41) 使用 Transfer-Encoding: chunked 无 Content-Length 发送 POST。"""
    import socket

    srv = create_bridge_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        payload = json.dumps({"snapshot": _sample_snapshot()}).encode("utf-8")
        # 分两段 chunk 发送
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
