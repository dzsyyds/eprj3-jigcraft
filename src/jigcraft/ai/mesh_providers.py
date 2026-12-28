"""面向 AI 文/图生 3D 网格（Colab T4 / Hunyuan3D / Tripo / Meshy / Replay）的薄胶水适配器。"""

from __future__ import annotations

import base64
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal

import trimesh
from pydantic import BaseModel, Field

from jigcraft.cad.form_shell import FormShellParams, FormShellResult, generate_form_enclosure
from jigcraft.ir.models import DutIR
from jigcraft.net_guard import (
    MAX_JSON_RESPONSE_BYTES,
    MAX_MESH_DOWNLOAD_BYTES,
    safe_urlopen,
)

MeshProviderName = Literal["replay", "file", "hunyuan_http", "tripo", "meshy"]

_DEFAULT_REPLAY_GLB = (
    Path(__file__).resolve().parents[3] / "examples" / "tc06_ai_prompt_enclosure" / "raw_ai_shell.glb"
)


class MeshGenerationRequest(BaseModel):
    provider: MeshProviderName = "replay"
    prompt: str = "极简圆润桌面小机器人外壳，带双耳装饰与正面凹槽"
    image_path: str | None = None
    mesh_path: str | None = None
    endpoint_url: str | None = None
    allow_private_endpoint: bool = True
    up_axis: Literal["y", "z"] = "y"
    timeout_s: float = 180.0
    export_step: bool = False


class MeshGenerationResult(BaseModel):
    provider: MeshProviderName
    mesh_path: str
    up_axis: Literal["y", "z"] = "y"
    prompt: str
    source_detail: str = ""
    vertices_raw: int = 0
    faces_raw: int = 0
    watertight_raw: bool = False
    extents_raw_mm: list[float] = Field(default_factory=list)


class AiEnclosureResult(BaseModel):
    mesh_generation: MeshGenerationResult
    form_result: FormShellResult
    summary_json: str


def _inspect_raw_mesh(path: Path) -> dict[str, Any]:
    loaded = trimesh.load(str(path), force="scene")
    if isinstance(loaded, trimesh.Scene):
        geoms = [g for g in loaded.dump() if isinstance(g, trimesh.Trimesh) and len(g.faces) > 0]
        if not geoms:
            raise ValueError(f"网格文件不包含有效三角面片: {path}")
        mesh = trimesh.util.concatenate(geoms) if len(geoms) > 1 else geoms[0]
    elif isinstance(loaded, trimesh.Trimesh):
        mesh = loaded
    else:
        raise TypeError(f"不支持的网格类型: {type(loaded).__name__}")
    return {
        "vertices_raw": int(len(mesh.vertices)),
        "faces_raw": int(len(mesh.faces)),
        "watertight_raw": bool(mesh.is_watertight),
        "extents_raw_mm": [round(float(v), 3) for v in mesh.extents],
    }


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = 60.0,
    allow_private: bool = False,
) -> dict[str, Any]:
    req_headers = {"Accept": "application/json", **(headers or {})}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method="POST" if payload is not None else "GET", headers=req_headers)
    raw, _ = safe_urlopen(req, timeout=timeout_s, max_bytes=MAX_JSON_RESPONSE_BYTES, allow_private=allow_private)
    return json.loads(raw.decode("utf-8"))


def _download_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout_s: float = 120.0,
    allow_private: bool = False,
) -> bytes:
    req = urllib.request.Request(url, method="GET", headers=headers or {})
    raw, _ = safe_urlopen(req, timeout=timeout_s, max_bytes=MAX_MESH_DOWNLOAD_BYTES, allow_private=allow_private)
    return raw


def _encode_image_b64(image_path: str | None) -> str | None:
    if not image_path:
        return None
    p = Path(image_path)
    if not p.exists():
        raise FileNotFoundError(f"概念图不存在: {p}")
    return base64.b64encode(p.read_bytes()).decode("ascii")


def fetch_ai_mesh(req: MeshGenerationRequest, out_dir: Path | str) -> MeshGenerationResult:
    """根据 provider 获取或校验 AI 3D 网格（.glb/.stl/.obj），缺凭证/端点时立即报红。"""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_glb = target_dir / "raw_ai_shell.glb"

    if req.provider == "replay":
        src = Path(req.mesh_path) if req.mesh_path else _DEFAULT_REPLAY_GLB
        if not src.exists():
            raise FileNotFoundError(f"离线 replay 网格不存在: {src}")
        dest = target_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        stats = _inspect_raw_mesh(dest)
        return MeshGenerationResult(
            provider="replay",
            mesh_path=str(dest.resolve()),
            up_axis=req.up_axis,
            prompt=req.prompt,
            source_detail=f"replay:{src.name}",
            **stats,
        )

    if req.provider == "file":
        if not req.mesh_path:
            raise ValueError("provider='file' 必须提供 --mesh 路径")
        src = Path(req.mesh_path)
        if not src.exists():
            raise FileNotFoundError(f"外部网格文件不存在: {src}")
        dest = target_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        stats = _inspect_raw_mesh(dest)
        return MeshGenerationResult(
            provider="file",
            mesh_path=str(dest.resolve()),
            up_axis=req.up_axis,
            prompt=req.prompt,
            source_detail=f"local_file:{src.name}",
            **stats,
        )

    if req.provider == "hunyuan_http":
        endpoint = (req.endpoint_url or os.environ.get("JIGCRAFT_HUNYUAN_URL") or "").strip()
        if not endpoint:
            raise RuntimeError("未配置 Hunyuan3D HTTP 端点：请传入 --endpoint-url 或设置环境变量 JIGCRAFT_HUNYUAN_URL")
        payload: dict[str, Any] = {"prompt": req.prompt}
        img_b64 = _encode_image_b64(req.image_path)
        if img_b64:
            payload["image_base64"] = img_b64
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        http_req = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        raw, resp_headers = safe_urlopen(
            http_req,
            timeout=req.timeout_s,
            max_bytes=MAX_MESH_DOWNLOAD_BYTES,
            allow_private=req.allow_private_endpoint,
        )
        ctype = (resp_headers.get("Content-Type") or resp_headers.get("content-type") or "").lower()
        if "json" in ctype or raw[:1] == b"{":
            meta = json.loads(raw.decode("utf-8"))
            if "glb_base64" in meta:
                decoded = base64.b64decode(meta["glb_base64"])
                if len(decoded) > MAX_MESH_DOWNLOAD_BYTES:
                    raise ValueError(f"glb_base64 解码大小超过上限 ({MAX_MESH_DOWNLOAD_BYTES} bytes)")
                dest_glb.write_bytes(decoded)
            elif "mesh_url" in meta:
                dest_glb.write_bytes(
                    _download_bytes(
                        str(meta["mesh_url"]),
                        timeout_s=req.timeout_s,
                        allow_private=req.allow_private_endpoint,
                    )
                )
            else:
                raise RuntimeError(f"Hunyuan HTTP 响应缺少 glb_base64/mesh_url: {list(meta.keys())}")
        else:
            dest_glb.write_bytes(raw)
        stats = _inspect_raw_mesh(dest_glb)
        return MeshGenerationResult(
            provider="hunyuan_http",
            mesh_path=str(dest_glb.resolve()),
            up_axis=req.up_axis,
            prompt=req.prompt,
            source_detail=endpoint,
            **stats,
        )

    if req.provider == "tripo":
        api_key = os.environ.get("TRIPO_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("缺少环境变量 TRIPO_API_KEY，无法调用 Tripo3D OpenAPI")
        headers = {"Authorization": f"Bearer {api_key}"}
        task_resp = _http_json(
            "https://api.tripo3d.ai/v2/openapi/task",
            payload={"type": "text_to_model", "prompt": req.prompt},
            headers=headers,
            timeout_s=30.0,
        )
        task_id = (task_resp.get("data") or {}).get("task_id")
        if not task_id:
            raise RuntimeError(f"Tripo3D 创建任务失败: {task_resp}")
        deadline = time.time() + req.timeout_s
        model_url = None
        while time.time() < deadline:
            poll = _http_json(
                f"https://api.tripo3d.ai/v2/openapi/task/{task_id}",
                headers=headers,
                timeout_s=30.0,
            )
            data = poll.get("data") or {}
            status = str(data.get("status", "")).lower()
            if status == "success":
                out = data.get("output") or {}
                model_url = out.get("model") or out.get("pbr_model")
                break
            if status in ("failed", "cancelled", "banned"):
                raise RuntimeError(f"Tripo3D 任务失败 ({status}): {poll}")
            time.sleep(2.0)
        if not model_url:
            raise TimeoutError(f"Tripo3D 任务超时 ({req.timeout_s}s): {task_id}")
        dest_glb.write_bytes(_download_bytes(str(model_url), timeout_s=60.0))
        stats = _inspect_raw_mesh(dest_glb)
        return MeshGenerationResult(
            provider="tripo",
            mesh_path=str(dest_glb.resolve()),
            up_axis="y",
            prompt=req.prompt,
            source_detail=f"tripo_task:{task_id}",
            **stats,
        )

    if req.provider == "meshy":
        api_key = os.environ.get("MESHY_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("缺少环境变量 MESHY_API_KEY，无法调用 Meshy OpenAPI")
        headers = {"Authorization": f"Bearer {api_key}"}
        create_resp = _http_json(
            "https://api.meshy.ai/openapi/v2/text-to-3d",
            payload={"mode": "preview", "prompt": req.prompt},
            headers=headers,
            timeout_s=30.0,
        )
        task_id = create_resp.get("result")
        if not task_id:
            raise RuntimeError(f"Meshy 创建任务失败: {create_resp}")
        deadline = time.time() + req.timeout_s
        glb_url = None
        while time.time() < deadline:
            poll = _http_json(
                f"https://api.meshy.ai/openapi/v2/text-to-3d/{task_id}",
                headers=headers,
                timeout_s=30.0,
            )
            status = str(poll.get("status", "")).upper()
            if status == "SUCCEEDED":
                glb_url = (poll.get("model_urls") or {}).get("glb")
                break
            if status in ("FAILED", "CANCELED", "EXPIRED"):
                raise RuntimeError(f"Meshy 任务失败 ({status}): {poll}")
            time.sleep(2.0)
        if not glb_url:
            raise TimeoutError(f"Meshy 任务超时 ({req.timeout_s}s): {task_id}")
        dest_glb.write_bytes(_download_bytes(str(glb_url), timeout_s=60.0))
        stats = _inspect_raw_mesh(dest_glb)
        return MeshGenerationResult(
            provider="meshy",
            mesh_path=str(dest_glb.resolve()),
            up_axis="y",
            prompt=req.prompt,
            source_detail=f"meshy_task:{task_id}",
            **stats,
        )

    raise ValueError(f"未知的 mesh provider: {req.provider}")


def run_ai_prompt_to_enclosure(
    dut_ir: DutIR,
    output_dir: Path | str,
    req: MeshGenerationRequest,
    form_params: FormShellParams | None = None,
    progress_cb: Any = None,
    cancel_event: Any = None,
) -> AiEnclosureResult:
    """串联 AI 3D 网格获取与 manifold3d 极速工程化外壳/模具编译，并写出结构化摘要 JSON。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if cancel_event is not None and cancel_event.is_set():
        from jigcraft.job_manager import JobCancelledError

        raise JobCancelledError("任务已中止")
    if progress_cb is not None:
        progress_cb("mesh_fetch", 15, "正在获取/加载 3D 外观网格…")
    mesh_res = fetch_ai_mesh(req, out_dir)
    base = form_params or FormShellParams(
        auto_repair_mesh=True,
        optimize_print_orientation=True,
    )
    merged = base.model_copy(
        update={
            "mesh_path": mesh_res.mesh_path,
            "mesh_up_axis": mesh_res.up_axis,
            "export_hybrid_step": bool(req.export_step or base.export_hybrid_step),
        }
    )
    form_res = generate_form_enclosure(
        dut_ir, out_dir, merged, progress_cb=progress_cb, cancel_event=cancel_event
    )
    summary_path = out_dir / "ai_enclosure_summary.json"
    result = AiEnclosureResult(
        mesh_generation=mesh_res,
        form_result=form_res,
        summary_json=str(summary_path.resolve()),
    )
    summary_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result
