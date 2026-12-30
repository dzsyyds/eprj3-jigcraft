"""纯标准库 3MF Core Spec 1.2.3 命名多件打印盘导出器（自动平放免支撑朝向）。"""

from __future__ import annotations

import math
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

import numpy as np
import trimesh

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""

_RELS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def orient_mesh_for_flat_print(mesh: trimesh.Trimesh, role: str) -> tuple[trimesh.Trimesh, bool]:
    """将零件按免支撑平放朝向摆正并贴合打印平台 (Z = 0.0, X >= 0, Y >= 0)。"""
    m = mesh.copy()
    flipped = False
    if role == "top_shell":
        # 上壳绕 X 轴翻转 180°，让平整外顶面贴热床免支撑打印
        m.apply_transform(trimesh.transformations.rotation_matrix(math.pi, [1.0, 0.0, 0.0]))
        flipped = True
    bmin = m.bounds[0]
    m.apply_translation([-float(bmin[0]), -float(bmin[1]), -float(bmin[2])])
    return m, flipped


def export_print_plate_3mf(
    named_parts: list[tuple[str, trimesh.Trimesh, str]],
    out_path: str | Path,
    gap_mm: float = 10.0,
) -> dict[str, Any]:
    """将多个命名网格自动平放排布到同一张 Z=0 打印盘并导出为标准 3MF。

    Args:
        named_parts: 列表项为 `(part_name, trimesh_obj, role)`，如 `("top_shell", tm, "top_shell")`。
        out_path: 输出 `.3mf` 文件路径。
        gap_mm: 相邻零件沿 +X 方向的摆放间距。
    """
    if not named_parts:
        raise ValueError("export_print_plate_3mf requires at least one part")

    oriented: list[tuple[str, trimesh.Trimesh, bool, str]] = []
    max_y = 0.0
    max_z = 0.0
    for name, raw_mesh, role in named_parts:
        if raw_mesh is None or len(raw_mesh.faces) == 0:
            continue
        m, flipped = orient_mesh_for_flat_print(raw_mesh, role)
        ext = m.extents
        max_y = max(max_y, float(ext[1]))
        max_z = max(max_z, float(ext[2]))
        oriented.append((str(name), m, flipped, str(role)))

    if not oriented:
        raise ValueError("no non-empty meshes to export into print plate 3MF")

    cursor_x = 0.0
    gap = max(2.0, float(gap_mm))
    objects_xml: list[str] = []
    build_items_xml: list[str] = []
    parts_meta: list[dict[str, Any]] = []

    for idx, (name, m, flipped, role) in enumerate(oriented, start=1):
        ext = m.extents
        dy = (max_y - float(ext[1])) * 0.5
        m.apply_translation([cursor_x, dy, 0.0])
        bmin, bmax = m.bounds
        # 防止浮点误差出现 -1e-16
        z_shift = -float(bmin[2])
        if abs(z_shift) > 0.0:
            m.apply_translation([0.0, 0.0, z_shift])
            bmin, bmax = m.bounds

        verts = np.asarray(m.vertices, dtype=np.float64)
        faces = np.asarray(m.faces, dtype=np.int64)
        v_lines = [f'          <vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in verts]
        t_lines = [f'          <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces]

        objects_xml.append(
            f'    <object id="{idx}" name={quoteattr(name)} type="model">\n'
            f"      <mesh>\n"
            f"        <vertices>\n"
            + "\n".join(v_lines)
            + "\n        </vertices>\n"
            f"        <triangles>\n"
            + "\n".join(t_lines)
            + "\n        </triangles>\n"
            f"      </mesh>\n"
            f"    </object>"
        )
        build_items_xml.append(f'    <item objectid="{idx}"/>')
        parts_meta.append(
            {
                "id": idx,
                "name": name,
                "role": role,
                "flipped_for_print": flipped,
                "extents_mm": [round(float(ext[0]), 2), round(float(ext[1]), 2), round(float(ext[2]), 2)],
                "bounds_min_mm": [round(float(bmin[0]), 3), round(float(bmin[1]), 3), round(float(bmin[2]), 3)],
                "bounds_max_mm": [round(float(bmax[0]), 3), round(float(bmax[1]), 3), round(float(bmax[2]), 3)],
                "triangles": int(len(faces)),
            }
        )
        cursor_x += float(ext[0]) + gap

    plate_w = max(0.0, cursor_x - gap)
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="zh-CN" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        '  <metadata name="Application">JigCraft</metadata>\n'
        '  <metadata name="Title">JigCraft Print Plate</metadata>\n'
        "  <resources>\n"
        + "\n".join(objects_xml)
        + "\n  </resources>\n"
        "  <build>\n"
        + "\n".join(build_items_xml)
        + "\n  </build>\n"
        "</model>\n"
    )

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML.encode("utf-8"))
        zf.writestr("_rels/.rels", _RELS_XML.encode("utf-8"))
        zf.writestr("3D/3dmodel.model", model_xml.encode("utf-8"))

    return {
        "path": str(dst.resolve()),
        "parts": parts_meta,
        "plate_extents_mm": [round(plate_w, 2), round(max_y, 2), round(max_z, 2)],
    }
