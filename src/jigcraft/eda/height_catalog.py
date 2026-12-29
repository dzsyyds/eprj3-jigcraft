"""本地器件层高持久化记忆库 (~/.jigcraft/height_catalog.json)。

按立创 C 编号 (supplier_id) 与标准化封装名 (footprint) 双键存储实测层高与穿板伸出量，
让无 3D 模型的手工板/复用料一次实测、跨工程自动命中。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from jigcraft.ir.models import DutIR

_HEX_UUID_RE = re.compile(r"^[0-9a-fA-F]{16}(?:[0-9a-fA-F]{16})?$")
_VALID_KEEPOUT = {"avoid", "top_cutout", "side_slot", "no_snap"}


def _is_uuid_like(val: str) -> bool:
    return bool(_HEX_UUID_RE.match(val.strip()))


def get_height_catalog_path(catalog_path: Path | None = None) -> Path:
    if catalog_path is not None:
        return Path(catalog_path)
    env_p = os.environ.get("JIGCRAFT_HEIGHT_CATALOG", "").strip()
    if env_p:
        return Path(env_p)
    return Path.home() / ".jigcraft" / "height_catalog.json"


def _empty_catalog() -> dict[str, Any]:
    return {"version": 1, "by_supplier_id": {}, "by_footprint": {}}


def _normalize_key(val: Any, *, skip_uuid: bool = False) -> str:
    if val is None:
        return ""
    s = str(val).strip().upper()
    if not s:
        return ""
    if skip_uuid and _is_uuid_like(s):
        return ""
    return s


def load_height_catalog(catalog_path: Path | None = None) -> dict[str, Any]:
    """读取本地高度记忆库；文件不存在或损坏时返回空结构。"""
    p = get_height_catalog_path(catalog_path)
    if not p.is_file():
        return _empty_catalog()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _empty_catalog()
        by_sup = raw.get("by_supplier_id")
        by_fp = raw.get("by_footprint")
        return {
            "version": int(raw.get("version", 1)),
            "by_supplier_id": dict(by_sup) if isinstance(by_sup, dict) else {},
            "by_footprint": dict(by_fp) if isinstance(by_fp, dict) else {},
        }
    except Exception:
        return _empty_catalog()


def save_height_catalog(data: dict[str, Any], catalog_path: Path | None = None) -> Path:
    """原子化写入本地高度记忆库。"""
    p = get_height_catalog_path(catalog_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    normalized = {
        "version": int(data.get("version", 1)),
        "by_supplier_id": dict(data.get("by_supplier_id") or {}),
        "by_footprint": dict(data.get("by_footprint") or {}),
    }
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return p


def upsert_catalog_entries(
    entries: list[dict[str, Any]],
    catalog_path: Path | None = None,
) -> dict[str, Any]:
    """批量写入/更新高度记忆条目，同时返回更新后的记忆库摘要。"""
    cat = load_height_catalog(catalog_path)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated = 0

    for item in entries:
        if not isinstance(item, dict):
            continue
        sup_key = _normalize_key(item.get("supplier_id"))
        fp_key = _normalize_key(item.get("footprint"), skip_uuid=True)
        if not sup_key and not fp_key:
            continue

        raw_h = item.get("height_mm")
        height_mm: float | None = None
        if raw_h is not None and raw_h != "":
            val = float(raw_h)
            if 0.05 <= val <= 120.0:
                height_mm = round(val, 3)

        raw_prot = item.get("through_protrusion_mm")
        prot_mm: float | None = None
        if raw_prot is not None and raw_prot != "":
            pval = float(raw_prot)
            if 0.0 <= pval <= 30.0:
                prot_mm = round(pval, 3)

        if height_mm is None and prot_mm is None:
            continue

        keepout = str(item.get("keepout_action") or "avoid").strip()
        if keepout not in _VALID_KEEPOUT:
            keepout = "avoid"

        rec = {
            "height_mm": height_mm,
            "through_protrusion_mm": prot_mm,
            "keepout_action": keepout,
            "note": str(item.get("note") or "")[:160],
            "updated_at": now,
        }
        if sup_key:
            prev = cat["by_supplier_id"].get(sup_key)
            if isinstance(prev, dict):
                merged = dict(prev)
                if height_mm is not None:
                    merged["height_mm"] = height_mm
                if prot_mm is not None:
                    merged["through_protrusion_mm"] = prot_mm
                merged["keepout_action"] = keepout
                if rec["note"]:
                    merged["note"] = rec["note"]
                merged["updated_at"] = now
                cat["by_supplier_id"][sup_key] = merged
            else:
                cat["by_supplier_id"][sup_key] = rec
            updated += 1
        if fp_key:
            prev = cat["by_footprint"].get(fp_key)
            if isinstance(prev, dict):
                merged = dict(prev)
                if height_mm is not None:
                    merged["height_mm"] = height_mm
                if prot_mm is not None:
                    merged["through_protrusion_mm"] = prot_mm
                merged["keepout_action"] = keepout
                if rec["note"]:
                    merged["note"] = rec["note"]
                merged["updated_at"] = now
                cat["by_footprint"][fp_key] = merged
            else:
                cat["by_footprint"][fp_key] = rec
            updated += 1

    saved_path = save_height_catalog(cat, catalog_path)
    return {
        "path": str(saved_path),
        "updated_keys": updated,
        "by_supplier_id": cat["by_supplier_id"],
        "by_footprint": cat["by_footprint"],
    }


def delete_catalog_entry(
    key_type: Literal["supplier_id", "footprint"],
    key: str,
    catalog_path: Path | None = None,
) -> bool:
    """删除单条记忆库记录。"""
    cat = load_height_catalog(catalog_path)
    bucket_name = "by_supplier_id" if key_type == "supplier_id" else "by_footprint"
    norm = _normalize_key(key, skip_uuid=False)
    bucket = cat.get(bucket_name, {})
    if norm not in bucket:
        return False
    del bucket[norm]
    save_height_catalog(cat, catalog_path)
    return True


def apply_height_catalog(dut_ir: DutIR, catalog_path: Path | None = None) -> int:
    """将本地高度记忆库自动应用到 DutIR 中未有 3D 实测或手动覆写的器件。"""
    cat = load_height_catalog(catalog_path)
    by_sup = cat.get("by_supplier_id") or {}
    by_fp = cat.get("by_footprint") or {}
    if not by_sup and not by_fp:
        return 0

    applied = 0
    for comp in dut_ir.components:
        if comp.height_source in {"user_override", "model_3d"}:
            continue
        entry: dict[str, Any] | None = None
        sup_key = _normalize_key(comp.supplier_id)
        if sup_key and sup_key in by_sup:
            entry = by_sup[sup_key]
        if entry is None:
            fp_key = _normalize_key(comp.footprint, skip_uuid=True)
            if fp_key and fp_key in by_fp:
                entry = by_fp[fp_key]
        if entry is None:
            title_key = _normalize_key(comp.model_3d_title, skip_uuid=True)
            if title_key and title_key in by_fp:
                entry = by_fp[title_key]
        if not isinstance(entry, dict):
            continue

        changed = False
        h_val = entry.get("height_mm")
        if h_val is not None:
            comp.height_mm = round(float(h_val), 3)
            comp.height_source = "catalog"
            changed = True
        p_val = entry.get("through_protrusion_mm")
        if p_val is not None and comp.through_protrusion_source not in {"user_override", "model_3d"}:
            comp.through_protrusion_mm = round(max(0.0, float(p_val)), 3)
            comp.through_protrusion_source = "catalog"
            changed = True
        ko = entry.get("keepout_action")
        if isinstance(ko, str) and ko in _VALID_KEEPOUT:
            comp.keepout_action = ko  # type: ignore[assignment]
        if changed:
            applied += 1
    return applied
