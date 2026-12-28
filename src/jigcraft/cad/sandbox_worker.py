"""受限 build123d 独立子进程执行器。

由 ``jigcraft.cad.code_sandbox`` 在隔离目录与受限环境变量下通过
``python -m jigcraft.cad.sandbox_worker <spec.json>`` 拉起。
内部再次执行 AST 安全校验，仅放行 ``build123d`` 与 ``math``，
并通过 ``OCP.BRepCheck.BRepCheck_Analyzer`` 验证产出实体的 B-Rep 合法性。
"""

from __future__ import annotations

import ast
import json
import math
import sys
import traceback
import types
from pathlib import Path
from typing import Any

MAX_CODE_CHARS = 32_000
MAX_AST_NODES = 2_500
ALLOWED_IMPORTS = {"build123d", "math", "primitives"}
ALLOWED_BUILD123D_SYMBOLS: frozenset[str] = frozenset(
    {
        "Add",
        "Align",
        "Arc",
        "Axis",
        "Bezier",
        "Box",
        "BuildLine",
        "BuildPart",
        "BuildSketch",
        "CenterArc",
        "Circle",
        "Compound",
        "Cone",
        "CounterBoreHole",
        "CounterSinkHole",
        "Cylinder",
        "Edge",
        "Ellipse",
        "Face",
        "GeomType",
        "GridLocations",
        "Hole",
        "Keep",
        "Kind",
        "Line",
        "Location",
        "Locations",
        "Mirror",
        "Mode",
        "Offset",
        "Part",
        "Plane",
        "PolarLocations",
        "Polygon",
        "Polyline",
        "RadiusArc",
        "Rectangle",
        "RectangleRounded",
        "RegularPolygon",
        "Rotation",
        "Select",
        "ShapeList",
        "Shell",
        "Sketch",
        "SlotOverall",
        "Solid",
        "SortBy",
        "Sphere",
        "Spline",
        "Split",
        "Text",
        "ThreePointArc",
        "Torus",
        "Vector",
        "Vertex",
        "Wedge",
        "Wire",
        "chamfer",
        "extrude",
        "fillet",
        "loft",
        "make_face",
        "mirror",
        "offset",
        "revolve",
        "scale",
        "section",
        "split",
        "sweep",
        "thicken",
    }
)
ALLOWED_MATH_SYMBOLS: frozenset[str] = frozenset(k for k in dir(math) if not k.startswith("_"))
FORBIDDEN_NAMES = {
    "eval",
    "exec",
    "compile",
    "open",
    "input",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "breakpoint",
    "memoryview",
    "type",
    "object",
    "super",
    "help",
    "dir",
    "exit",
    "quit",
    "os",
    "sys",
    "subprocess",
    "socket",
    "urllib",
    "http",
    "pathlib",
    "shutil",
    "ctypes",
    "importlib",
    "importers",
    "exporters",
    "mesher",
    "export_step",
    "export_stl",
    "export_brep",
    "export_gltf",
    "import_step",
    "import_stl",
    "import_brep",
    "import_svg",
    "import_dxf",
    "builtins",
    "format",
    "format_map",
    "pickle",
    "marshal",
    "inspect",
    "gc",
    "signal",
    "threading",
    "multiprocessing",
}


class SandboxSecurityError(RuntimeError):
    """沙箱静态或动态安全策略拦截异常。"""


def validate_sandbox_ast(code: str) -> list[str]:
    """静态 AST 白名单校验；返回空列表表示安全通过。"""
    violations: list[str] = []
    if not isinstance(code, str) or not code.strip():
        return ["代码为空"]
    if len(code) > MAX_CODE_CHARS:
        return [f"代码长度超出上限（{len(code)} > {MAX_CODE_CHARS} 字符）"]
    try:
        tree = ast.parse(code, filename="<sandbox_build123d>")
    except SyntaxError as exc:
        return [f"语法错误 L{exc.lineno}: {exc.msg}"]

    node_count = 0
    for node in ast.walk(tree):
        node_count += 1
        if node_count > MAX_AST_NODES:
            violations.append(f"AST 节点数超出上限（>{MAX_AST_NODES}）")
            break
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name or ""
                if name not in ALLOWED_IMPORTS:
                    violations.append(f"禁止导入模块: {name}")
                asname = alias.asname or ""
                if asname and (asname.startswith("_") or asname in FORBIDDEN_NAMES):
                    violations.append(f"禁止使用危险别名: {asname}")
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                violations.append("禁止相对导入")
                continue
            mod = node.module or ""
            if mod not in ALLOWED_IMPORTS:
                violations.append(f"禁止从模块导入: {mod}")
                continue
            allow_syms = ALLOWED_BUILD123D_SYMBOLS if mod == "build123d" else ALLOWED_MATH_SYMBOLS
            for alias in node.names:
                sym = alias.name or ""
                if sym == "*":
                    violations.append(f"禁止通配符导入: from {mod} import *")
                elif sym.startswith("_") or sym not in allow_syms:
                    violations.append(f"禁止从 {mod} 导入非白名单符号: {sym}")
                asname = alias.asname or ""
                if asname and (asname.startswith("_") or asname in FORBIDDEN_NAMES):
                    violations.append(f"禁止使用危险别名: {asname}")
        elif isinstance(node, ast.Attribute):
            attr = node.attr or ""
            if attr.startswith("_"):
                violations.append(f"禁止访问私有或双下划线属性: {attr}")
            elif attr in FORBIDDEN_NAMES:
                violations.append(f"禁止访问危险属性: {attr}")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                violations.append(f"禁止使用危险标识符: {node.id}")
            elif node.id.startswith("__"):
                violations.append(f"禁止使用双下划线变量: {node.id}")
    return list(dict.fromkeys(violations))


class _SafeModuleProxy:
    """只读模块白名单代理，屏蔽子模块与非几何 I/O 符号。"""

    __slots__ = ("_name", "_members")

    def __init__(self, name: str, members: dict[str, Any]) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_members", dict(members))

    def __getattribute__(self, key: str) -> Any:
        if key.startswith("_"):
            raise AttributeError(f"沙箱禁止访问私有属性: {key}")
        members = object.__getattribute__(self, "_members")
        if key in members:
            return members[key]
        name = object.__getattribute__(self, "_name")
        raise AttributeError(f"沙箱禁止访问符号: {name}.{key}")

    def __setattr__(self, key: str, value: Any) -> None:
        raise TypeError("沙箱模块代理为只读，禁止修改")

    def __delattr__(self, key: str) -> None:
        raise TypeError("沙箱模块代理为只读，禁止删除")


def _build_safe_bd_proxy(bd_mod: Any) -> _SafeModuleProxy:
    members: dict[str, Any] = {}
    for sym in sorted(ALLOWED_BUILD123D_SYMBOLS):
        if hasattr(bd_mod, sym):
            obj = getattr(bd_mod, sym)
            if not isinstance(obj, types.ModuleType):
                members[sym] = obj
    return _SafeModuleProxy("build123d", members)


def _build_safe_primitives_proxy() -> _SafeModuleProxy:
    from jigcraft.cad import primitives_lib

    members: dict[str, Any] = {}
    for sym in sorted(primitives_lib.ALLOWED_PRIMITIVES_SYMBOLS):
        if hasattr(primitives_lib, sym):
            obj = getattr(primitives_lib, sym)
            if not isinstance(obj, types.ModuleType) and callable(obj):
                members[sym] = obj
    return _SafeModuleProxy("primitives", members)


def _make_safe_import(
    safe_bd: _SafeModuleProxy,
    safe_math: _SafeModuleProxy,
    safe_primitives: _SafeModuleProxy | None = None,
) -> Any:
    allowed_proxies = {"build123d": safe_bd, "math": safe_math}
    if safe_primitives is not None:
        allowed_proxies["primitives"] = safe_primitives

    def _safe_import(
        name: str,
        globals: Any = None,
        locals: Any = None,
        fromlist: Any = (),
        level: int = 0,
    ) -> Any:
        if level and level > 0:
            raise SandboxSecurityError("禁止相对导入")
        if name not in allowed_proxies:
            raise SandboxSecurityError(f"运行时禁止导入模块: {name}")
        proxy = allowed_proxies[name]
        members = object.__getattribute__(proxy, "_members")
        if fromlist:
            for item in fromlist:
                sym = str(item)
                if sym == "*" or sym.startswith("_") or sym not in members:
                    raise SandboxSecurityError(f"运行时禁止从 {name} 导入非白名单符号: {sym}")
        return proxy

    return _safe_import


class _DutContextProxy:
    """只读 DutIR 上下文，同时支持 ``dut['width_mm']`` 与 ``dut.width_mm``。"""

    __slots__ = ("_data",)

    def __init__(self, data: dict[str, Any]) -> None:
        object.__setattr__(self, "_data", data)

    def __getitem__(self, key: str) -> Any:
        return self._wrap(self._data[key])

    def get(self, key: str, default: Any = None) -> Any:
        if key not in self._data:
            return default
        return self._wrap(self._data[key])

    def keys(self) -> Any:
        return self._data.keys()

    def items(self) -> Any:
        return self._data.items()

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __getattr__(self, key: str) -> Any:
        if key.startswith("_"):
            raise AttributeError(key)
        if key in self._data:
            return self._wrap(self._data[key])
        raise AttributeError(f"dut 不存在字段: {key}")

    def __setattr__(self, key: str, value: Any) -> None:
        raise TypeError("dut 上下文为只读，禁止修改")

    def __setitem__(self, key: str, value: Any) -> None:
        raise TypeError("dut 上下文为只读，禁止修改")

    @classmethod
    def _wrap(cls, val: Any) -> Any:
        if isinstance(val, dict):
            return cls(val)
        if isinstance(val, list):
            return tuple(cls._wrap(v) for v in val)
        return val


def _unwrap_part(obj: Any) -> Any:
    if obj is None:
        return None
    if hasattr(obj, "part") and getattr(obj, "part") is not None:
        return getattr(obj, "part")
    return obj


def _check_brep(name: str, shape: Any) -> dict[str, Any]:
    from OCP.BRepCheck import BRepCheck_Analyzer

    vol = 0.0
    try:
        vol = float(shape.volume)
    except Exception:
        vol = 0.0

    is_valid = False
    try:
        analyzer = BRepCheck_Analyzer(shape.wrapped)
        is_valid = bool(analyzer.IsValid())
    except Exception:
        is_valid = False

    bbox = None
    try:
        bb = shape.bounding_box()
        bbox = [
            round(float(bb.min.X), 3),
            round(float(bb.min.Y), 3),
            round(float(bb.min.Z), 3),
            round(float(bb.max.X), 3),
            round(float(bb.max.Y), 3),
            round(float(bb.max.Z), 3),
        ]
    except Exception:
        bbox = None

    ok = is_valid and vol > 1.0
    return {
        "name": name,
        "valid": ok,
        "brep_valid": is_valid,
        "volume_mm3": round(vol, 3),
        "bbox_mm": bbox,
        "detail": "" if ok else f"{name} B-Rep={is_valid}, volume={vol:.3f}mm3（要求有效且 > 1.0mm3）",
    }


def _build_restricted_globals(dut_context: dict[str, Any]) -> dict[str, Any]:
    import build123d as bd

    safe_bd = _build_safe_bd_proxy(bd)
    safe_math = _SafeModuleProxy("math", {k: getattr(math, k) for k in ALLOWED_MATH_SYMBOLS if hasattr(math, k)})

    safe_primitives = _build_safe_primitives_proxy()
    safe_builtins: dict[str, Any] = {
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "enumerate": enumerate,
        "float": float,
        "int": int,
        "len": len,
        "list": list,
        "max": max,
        "min": min,
        "pow": pow,
        "range": range,
        "round": round,
        "set": set,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "zip": zip,
        "True": True,
        "False": False,
        "None": None,
        "ValueError": ValueError,
        "TypeError": TypeError,
        "RuntimeError": RuntimeError,
        "ZeroDivisionError": ZeroDivisionError,
        "__import__": _make_safe_import(safe_bd, safe_math, safe_primitives),
    }
    env: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "__name__": "__sandbox__",
        "bd": safe_bd,
        "math": safe_math,
        "primitives": safe_primitives,
        "dut": _DutContextProxy(dut_context),
    }
    bd_members = object.__getattribute__(safe_bd, "_members")
    for sym in (
        "Align",
        "Axis",
        "Box",
        "BuildLine",
        "BuildPart",
        "BuildSketch",
        "Circle",
        "Compound",
        "Cylinder",
        "Line",
        "Locations",
        "Mode",
        "Part",
        "Plane",
        "Polygon",
        "Polyline",
        "Rectangle",
        "RectangleRounded",
        "RegularPolygon",
        "SlotOverall",
        "Solid",
        "Sphere",
        "Text",
        "Vector",
        "chamfer",
        "extrude",
        "fillet",
        "loft",
        "make_face",
        "revolve",
        "sweep",
    ):
        if sym in bd_members:
            env[sym] = bd_members[sym]
    return env


def _write_result(out_dir: Path, payload: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "worker_result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        return 2
    spec_path = Path(args[0])
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    code = str(spec.get("code") or "")
    dut_context = spec.get("dut_context") or {}
    out_dir = Path(spec["out_dir"])
    graft_outer = bool(spec.get("graft_outer", False))
    out_dir.mkdir(parents=True, exist_ok=True)

    violations = validate_sandbox_ast(code)
    if violations:
        _write_result(
            out_dir,
            {
                "ok": False,
                "stage_failed": "ast_security",
                "error": "; ".join(violations),
                "traceback": "",
                "output_mode": "none",
                "brep_checks": [],
                "files": {},
                "extents_mm": None,
                "volumes_mm3": {},
            },
        )
        return 3

    import build123d as bd

    exec_globals = _build_restricted_globals(dut_context)
    try:
        compiled = compile(code, "<sandbox_build123d>", "exec")
        exec(compiled, exec_globals)
    except SyntaxError as exc:
        _write_result(
            out_dir,
            {
                "ok": False,
                "stage_failed": "syntax",
                "error": f"语法错误 L{exc.lineno}: {exc.msg}",
                "traceback": traceback.format_exc(limit=4),
                "output_mode": "none",
                "brep_checks": [],
                "files": {},
                "extents_mm": None,
                "volumes_mm3": {},
            },
        )
        return 4
    except SandboxSecurityError as exc:
        _write_result(
            out_dir,
            {
                "ok": False,
                "stage_failed": "ast_security",
                "error": str(exc),
                "traceback": "",
                "output_mode": "none",
                "brep_checks": [],
                "files": {},
                "extents_mm": None,
                "volumes_mm3": {},
            },
        )
        return 3
    except Exception as exc:
        _write_result(
            out_dir,
            {
                "ok": False,
                "stage_failed": "runtime",
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=6),
                "output_mode": "none",
                "brep_checks": [],
                "files": {},
                "extents_mm": None,
                "volumes_mm3": {},
            },
        )
        return 5

    # 解析输出契约
    def _pick(name: str) -> Any:
        return _unwrap_part(exec_globals.get(name))

    outer_solid = _pick("outer_solid")
    bottom_shell = _pick("bottom_shell")
    top_shell = _pick("top_shell")
    single = _pick("result") or _pick("part") or _pick("shell")

    files: dict[str, str] = {}
    brep_checks: list[dict[str, Any]] = []
    volumes: dict[str, float] = {}
    extents_mm: list[float] | None = None

    try:
        if (graft_outer and outer_solid is not None) or (
            outer_solid is not None and (bottom_shell is None or top_shell is None)
        ):
            output_mode = "outer_graft"
            chk = _check_brep("outer_solid", outer_solid)
            brep_checks.append(chk)
            volumes["outer_solid"] = chk["volume_mm3"]
            if chk["bbox_mm"]:
                b = chk["bbox_mm"]
                extents_mm = [round(b[3] - b[0], 2), round(b[4] - b[1], 2), round(b[5] - b[2], 2)]
            if not chk["valid"]:
                _write_result(
                    out_dir,
                    {
                        "ok": False,
                        "stage_failed": "brep",
                        "error": chk["detail"],
                        "traceback": "",
                        "output_mode": output_mode,
                        "brep_checks": brep_checks,
                        "files": {},
                        "extents_mm": extents_mm,
                        "volumes_mm3": volumes,
                    },
                )
                return 6
            step_p = out_dir / "outer_solid.step"
            stl_p = out_dir / "outer_solid.stl"
            bd.export_step(outer_solid, str(step_p))
            bd.export_stl(outer_solid, str(stl_p), tolerance=0.015, angular_tolerance=0.1)
            files["outer_solid_step"] = str(step_p)
            files["outer_solid_stl"] = str(stl_p)
        elif bottom_shell is not None and top_shell is not None:
            output_mode = "split_shell"
            cb = _check_brep("bottom_shell", bottom_shell)
            ct = _check_brep("top_shell", top_shell)
            brep_checks.extend([cb, ct])
            volumes["bottom_shell"] = cb["volume_mm3"]
            volumes["top_shell"] = ct["volume_mm3"]
            if cb["bbox_mm"] and ct["bbox_mm"]:
                b0, b1 = cb["bbox_mm"], ct["bbox_mm"]
                min_x, min_y, min_z = min(b0[0], b1[0]), min(b0[1], b1[1]), min(b0[2], b1[2])
                max_x, max_y, max_z = max(b0[3], b1[3]), max(b0[4], b1[4]), max(b0[5], b1[5])
                extents_mm = [round(max_x - min_x, 2), round(max_y - min_y, 2), round(max_z - min_z, 2)]
            if not (cb["valid"] and ct["valid"]):
                bad = [c["detail"] for c in brep_checks if not c["valid"]]
                _write_result(
                    out_dir,
                    {
                        "ok": False,
                        "stage_failed": "brep",
                        "error": "; ".join(bad),
                        "traceback": "",
                        "output_mode": output_mode,
                        "brep_checks": brep_checks,
                        "files": {},
                        "extents_mm": extents_mm,
                        "volumes_mm3": volumes,
                    },
                )
                return 6
            bot_step = out_dir / "bottom_shell.step"
            top_step = out_dir / "top_shell.step"
            asm_step = out_dir / "assembly.step"
            bot_stl = out_dir / "bottom_shell.stl"
            top_stl = out_dir / "top_shell.stl"
            bd.export_step(bottom_shell, str(bot_step))
            bd.export_step(top_shell, str(top_step))
            bd.export_step(bd.Compound(children=[bottom_shell, top_shell]), str(asm_step))
            bd.export_stl(bottom_shell, str(bot_stl), tolerance=0.015, angular_tolerance=0.1)
            bd.export_stl(top_shell, str(top_stl), tolerance=0.015, angular_tolerance=0.1)
            files.update(
                {
                    "bottom_shell_step": str(bot_step),
                    "top_shell_step": str(top_step),
                    "assembly_step": str(asm_step),
                    "bottom_shell_stl": str(bot_stl),
                    "top_shell_stl": str(top_stl),
                }
            )
        elif single is not None:
            output_mode = "single_solid"
            cs = _check_brep("result", single)
            brep_checks.append(cs)
            volumes["result"] = cs["volume_mm3"]
            if cs["bbox_mm"]:
                b = cs["bbox_mm"]
                extents_mm = [round(b[3] - b[0], 2), round(b[4] - b[1], 2), round(b[5] - b[2], 2)]
            if not cs["valid"]:
                _write_result(
                    out_dir,
                    {
                        "ok": False,
                        "stage_failed": "brep",
                        "error": cs["detail"],
                        "traceback": "",
                        "output_mode": output_mode,
                        "brep_checks": brep_checks,
                        "files": {},
                        "extents_mm": extents_mm,
                        "volumes_mm3": volumes,
                    },
                )
                return 6
            res_step = out_dir / "result.step"
            res_stl = out_dir / "result.stl"
            bd.export_step(single, str(res_step))
            bd.export_stl(single, str(res_stl), tolerance=0.015, angular_tolerance=0.1)
            files["result_step"] = str(res_step)
            files["result_stl"] = str(res_stl)
        else:
            _write_result(
                out_dir,
                {
                    "ok": False,
                    "stage_failed": "contract",
                    "error": (
                        "脚本未产出有效实体变量：请赋值 `outer_solid`（外廓嫁接），"
                        "或同时赋值 `bottom_shell` 与 `top_shell`，或赋值 `result`。"
                    ),
                    "traceback": "",
                    "output_mode": "none",
                    "brep_checks": [],
                    "files": {},
                    "extents_mm": None,
                    "volumes_mm3": {},
                },
            )
            return 7
    except Exception as exc:
        _write_result(
            out_dir,
            {
                "ok": False,
                "stage_failed": "brep",
                "error": f"B-Rep 校验或导出失败: {type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=6),
                "output_mode": "none",
                "brep_checks": brep_checks,
                "files": files,
                "extents_mm": extents_mm,
                "volumes_mm3": volumes,
            },
        )
        return 6

    _write_result(
        out_dir,
        {
            "ok": True,
            "stage_failed": None,
            "error": "",
            "traceback": "",
            "output_mode": output_mode,
            "brep_checks": brep_checks,
            "files": files,
            "extents_mm": extents_mm,
            "volumes_mm3": volumes,
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
