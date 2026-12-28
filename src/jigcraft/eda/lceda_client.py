"""嘉立创EDA专业版 (`lceda-pro` / `easyeda-pro`) CLI 自动探测、会话管理与 invoke 封装。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class LcedaCliError(RuntimeError):
    """嘉立创EDA CLI 调用失败异常。"""

    def __init__(self, code: str, message: str, raw: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.raw = raw or {}


@dataclass
class EdaInstallation:
    """探测到的桌面端 CLI 安装信息。"""

    executable: str
    edition: str  # "lceda-pro" | "easyeda-pro"
    version: str | None = None
    on_path: bool = False


def _normalize_path(path: str | Path) -> str:
    return str(path).replace("\\", "/")


def _probe_version(executable: str) -> str | None:
    try:
        proc = subprocess.run(
            [executable, "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        header = (proc.stdout or "") + "\n" + (proc.stderr or "")
        m = re.search(r"(\d+\.\d+\.\d+(?:\.[0-9a-fA-F]+)?)", header)
        return m.group(1) if m else None
    except Exception:
        return None


def _windows_registry_locations() -> list[str]:
    if os.name != "nt":
        return []
    candidates: list[str] = []
    try:
        import winreg

        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for root, subkey in roots:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    i = 0
                    while True:
                        try:
                            name = winreg.EnumKey(key, i)
                            i += 1
                        except OSError:
                            break
                        with winreg.OpenKey(key, name) as item:
                            try:
                                disp, _ = winreg.QueryValueEx(item, "DisplayName")
                            except OSError:
                                disp = ""
                            if any(k in str(disp).lower() for k in ("lceda", "easyeda", "嘉立创")):
                                try:
                                    loc, _ = winreg.QueryValueEx(item, "InstallLocation")
                                    if loc:
                                        candidates.append(str(loc))
                                except OSError:
                                    pass
            except OSError:
                continue
    except Exception:
        pass
    return candidates


_ALLOWED_EDA_CLI_NAMES = frozenset({"lceda-pro", "lceda-pro.exe", "easyeda-pro", "easyeda-pro.exe"})


def detect_eda_cli(explicit_path: str | None = None) -> EdaInstallation:
    """按优先级自动探测本机 `lceda-pro` 或 `easyeda-pro` 可执行文件。"""
    env_path = explicit_path or os.environ.get("JIGCRAFT_EDA_CLI")
    if env_path:
        p = Path(env_path)
        if not p.is_file():
            raise LcedaCliError("CLI_NOT_FOUND", f"指定的 EDA CLI 路径不存在: {env_path}")
        if p.name.lower() not in _ALLOWED_EDA_CLI_NAMES:
            raise LcedaCliError(
                "INVALID_CLI_EXECUTABLE",
                f"拒绝执行非嘉立创EDA/EasyEDA 可执行文件: {p.name}（仅允许 {sorted(_ALLOWED_EDA_CLI_NAMES)}）",
            )
        edition = "lceda-pro" if "lceda" in p.name.lower() else "easyeda-pro"
        return EdaInstallation(
            executable=_normalize_path(p),
            edition=edition,
            version=_probe_version(str(p)),
            on_path=bool(shutil.which(p.name)),
        )

    for cmd in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(cmd)
        if found:
            return EdaInstallation(
                executable=_normalize_path(found),
                edition=cmd,
                version=_probe_version(found),
                on_path=True,
            )

    search_dirs: list[Path] = [Path(d) for d in _windows_registry_locations()]
    search_dirs.extend(
        [
            Path("E:/lceda-pro"),
            Path("C:/Program Files/lceda-pro"),
            Path("D:/lceda-pro"),
            Path("C:/Program Files/easyeda-pro"),
            Path("D:/easyeda-pro"),
            Path("E:/easyeda-pro"),
        ]
    )

    for d in search_dirs:
        for exe_name, edition in (("lceda-pro.exe", "lceda-pro"), ("easyeda-pro.exe", "easyeda-pro")):
            candidate = d / exe_name
            if candidate.is_file():
                return EdaInstallation(
                    executable=_normalize_path(candidate),
                    edition=edition,
                    version=_probe_version(str(candidate)),
                    on_path=False,
                )

    raise LcedaCliError(
        "CLI_NOT_FOUND",
        "未检测到 lceda-pro 或 easyeda-pro 桌面客户端 (>=4.1.70)，请安装或通过 --eda-cli / JIGCRAFT_EDA_CLI 指定路径。",
    )


@dataclass
class LcedaClient:
    """嘉立创EDA CLI 客户端封装，支持自动会话清理与安全 invoke。"""

    installation: EdaInstallation
    _owned_sessions: set[str] = field(default_factory=set)

    @classmethod
    def auto_detect(cls, explicit_path: str | None = None) -> LcedaClient:
        return cls(installation=detect_eda_cli(explicit_path))

    def _run_json(self, args: list[str], timeout_s: int = 60, check_ok: bool = True) -> dict[str, Any]:
        cmd = [self.installation.executable, *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise LcedaCliError("CLI_TIMEOUT", f"命令超时 ({timeout_s}s): {' '.join(args)}") from exc

        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            err_msg = (proc.stderr or "").strip() or f"exit={proc.returncode}"
            raise LcedaCliError("EMPTY_RESPONSE", f"CLI 无输出 ({err_msg})")

        # 某些情况下 stdout 可能包含多行日志，取最后一行有效 JSON
        parsed: dict[str, Any] | None = None
        for line in reversed(raw_out.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    parsed = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
        if parsed is None:
            try:
                parsed = json.loads(raw_out)
            except json.JSONDecodeError as exc:
                raise LcedaCliError("INVALID_JSON", f"无法解析 CLI 输出: {raw_out[:300]}") from exc

        if check_ok and not parsed.get("ok", False):
            err = parsed.get("error") or {}
            raise LcedaCliError(
                str(err.get("code", "CLI_ERROR")),
                str(err.get("message", "未知错误")),
                raw=parsed,
            )
        return parsed

    def doctor(self) -> dict[str, Any]:
        return self._run_json(["doctor"])["value"]

    def mode_query(self) -> str:
        val = self._run_json(["mode", "query"])["value"]
        return str(val.get("mode", "UNKNOWN"))

    def session_list(self) -> list[dict[str, Any]]:
        val = self._run_json(["session", "list"])["value"]
        return list(val) if isinstance(val, list) else []

    def open_session(self, path: str | None = None, headless: bool = False) -> str:
        args = ["open", "--headless", "true" if headless else "false"]
        if path:
            args.extend(["--path", _normalize_path(path)])
        val = self._run_json(args, timeout_s=60)["value"]
        session_id = str(val["sessionId"])
        self._owned_sessions.add(session_id)
        return session_id

    def close_session(self, session_id: str, destroy: bool = True) -> None:
        if session_id not in self._owned_sessions:
            # 安全守卫：绝不关闭非本客户端创建的会话（例如 origin:user）
            sessions = self.session_list()
            for s in sessions:
                if s.get("sessionId") == session_id and s.get("origin") == "user":
                    raise LcedaCliError("FORBIDDEN_SESSION_CLOSE", "拒绝关闭用户手动打开的会话 (origin=user)")
        args = ["session", "close", "--session", session_id]
        if destroy:
            args.append("--destroy")
        self._run_json(args, timeout_s=30)
        self._owned_sessions.discard(session_id)

    def invoke(
        self,
        session_id: str,
        js_code: str,
        args: dict[str, Any] | None = None,
        timeout_ms: int = 60000,
    ) -> Any:
        """通过临时 --code-file 安全执行 JS，规避 Windows 命令行引号转义问题。"""
        prefix = f"const ARGS = {json.dumps(args or {}, ensure_ascii=False)};\n"
        full_code = prefix + js_code
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".js",
            encoding="utf-8",
            delete=False,
        ) as tf:
            tf.write(full_code)
            temp_path = _normalize_path(tf.name)

        try:
            timeout_s = max(30, int(timeout_ms / 1000) + 15)
            resp = self._run_json(
                [
                    "invoke",
                    "--session",
                    session_id,
                    "--code-file",
                    temp_path,
                    "--timeout",
                    str(timeout_ms),
                ],
                timeout_s=timeout_s,
            )
            return resp.get("value")
        finally:
            try:
                Path(temp_path).unlink(missing_ok=True)
            except OSError:
                pass

    def format_validate(self, file_path: str) -> dict[str, Any]:
        """校验生成的 .esch2 / .epcb2 / .epan2 文件（同时检查外层 ok 与 value.ok）。"""
        resp = self._run_json(["format", "validate", "--file", _normalize_path(file_path)])
        val = resp.get("value") or {}
        if not val.get("ok", False):
            summary = val.get("summary") or {}
            raise LcedaCliError("FORMAT_VALIDATION_FAILED", f"格式校验失败: {summary}", raw=resp)
        return val
