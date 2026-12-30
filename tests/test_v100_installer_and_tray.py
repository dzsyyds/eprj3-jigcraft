"""V1-S3 tests: Windows companion installer, native tray launcher, and offline auto-handshake."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from click.testing import CliRunner

from jigcraft import __version__
from jigcraft.cli import main
from jigcraft.tray import build_tray_script

REPO_ROOT = Path(__file__).resolve().parent.parent


def _parse_ps1_ok(ps1_path: Path) -> None:
    pwsh = shutil.which("powershell.exe") or shutil.which("powershell")
    if not pwsh:
        return
    check_cmd = (
        f"$errors = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1_path}', [ref]$null, [ref]$errors); "
        f"if ($errors -and $errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}"
    )
    proc = subprocess.run([pwsh, "-NoProfile", "-Command", check_cmd], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"PowerShell parse failed for {ps1_path}: {proc.stderr or proc.stdout}"


def test_build_tray_script_contains_required_features(tmp_path: Path) -> None:
    script = build_tray_script(
        host="127.0.0.1",
        port=19876,
        jigcraft_exe=r"C:\Users\demo\AppData\Local\JigCraft\venv\Scripts\jigcraft.exe",
        log_dir=tmp_path / "logs",
        open_ui=True,
    )
    assert "System.Windows.Forms.NotifyIcon" in script
    assert "Local\\JigCraftTray_$Port" in script
    assert f"v{__version__}" in script
    assert "19876" in script
    assert "/health" in script
    assert "打开工作台 (/ui)" in script
    assert "重启桥接服务" in script
    assert "打开日志目录" in script
    assert "检查更新" in script
    assert "开机自启动" in script
    assert r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" in script
    assert "退出 JigCraft" in script

    script_file = tmp_path / "tray.ps1"
    script_file.write_text(script, encoding="utf-8-sig")
    _parse_ps1_ok(script_file)


def test_cli_tray_script_out(tmp_path: Path) -> None:
    out_file = tmp_path / "exported_tray.ps1"
    runner = CliRunner()
    result = runner.invoke(
        main,
        ["tray", "--host", "127.0.0.1", "--port", "18765", "--log-dir", str(tmp_path / "logs"), "--script-out", str(out_file)],
    )
    assert result.exit_code == 0, result.output
    assert out_file.exists()
    content = out_file.read_text(encoding="utf-8-sig")
    assert "NotifyIcon" in content
    _parse_ps1_ok(out_file)


def test_installer_scripts_syntax_and_guardrails() -> None:
    install_ps1 = REPO_ROOT / "installer" / "install.ps1"
    uninstall_ps1 = REPO_ROOT / "installer" / "uninstall.ps1"
    build_bundle_ps1 = REPO_ROOT / "installer" / "build_bundle.ps1"

    for script_path in (install_ps1, uninstall_ps1, build_bundle_ps1):
        assert script_path.exists(), f"Missing {script_path}"
        _parse_ps1_ok(script_path)

    install_text = install_ps1.read_text(encoding="utf-8")
    assert "https://pypi.tuna.tsinghua.edu.cn/simple" in install_text
    assert "https://mirrors.aliyun.com/pypi/simple" in install_text
    assert "LOCALAPPDATA" in install_text
    assert "JigCraft" in install_text
    assert "RunAs" not in install_text
    assert "git clone" not in install_text.lower()


def test_panel_offline_auto_handshake_polling() -> None:
    runtime_js = (REPO_ROOT / "eda-extension" / "src" / "panel" / "app_runtime.js").read_text(encoding="utf-8")
    assert "scheduleOfflineHandshakePoll" in runtime_js
    assert "stopOfflineHandshakePoll" in runtime_js
    assert "BRIDGE_RECONNECT_INTERVAL_MS" in runtime_js
    assert "bridgeSeenOffline" in runtime_js
