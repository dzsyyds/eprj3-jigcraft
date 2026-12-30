"""Windows native system tray launcher for JigCraft local bridge.

Uses built-in Windows PowerShell 5.1 + System.Windows.Forms.NotifyIcon so no
extra GUI Python dependencies (PyQt/pystray/etc.) are required.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from jigcraft import __version__

DEFAULT_LOG_DIR_ENV = os.path.join(
    os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"),
    "JigCraft",
    "logs",
)

AUTOSTART_REG_KEY = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "JigCraftTray"


def _ps_escape(value: str) -> str:
    return value.replace("'", "''")


def resolve_default_jigcraft_exe() -> str:
    """Resolve the current environment's jigcraft executable path."""
    scripts_dir = Path(sys.executable).resolve().parent
    for candidate in (scripts_dir / "jigcraft.exe", scripts_dir / "jigcraft"):
        if candidate.exists():
            return str(candidate)
    found = shutil.which("jigcraft")
    if found:
        return found
    return f"{sys.executable} -m jigcraft.cli"


def build_tray_script(
    *,
    host: str = "127.0.0.1",
    port: int = 18765,
    jigcraft_exe: str | None = None,
    log_dir: str | Path | None = None,
    open_ui: bool = False,
    version: str = __version__,
) -> str:
    """Generate a self-contained PowerShell 5.1 NotifyIcon tray launcher script."""
    exe = jigcraft_exe or resolve_default_jigcraft_exe()
    resolved_log_dir = str(Path(log_dir) if log_dir else Path(DEFAULT_LOG_DIR_ENV))
    base_url = f"http://{host}:{port}"
    open_ui_literal = "$true" if open_ui else "$false"

    return f"""#Requires -Version 5.1
# JigCraft Companion Tray Launcher (v{version})
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$HostAddr = '{_ps_escape(host)}'
$Port = {int(port)}
$BaseUrl = '{_ps_escape(base_url)}'
$Version = '{_ps_escape(version)}'
$JigcraftExe = '{_ps_escape(exe)}'
$LogDir = '{_ps_escape(resolved_log_dir)}'
$OpenUiOnStart = {open_ui_literal}
$RunRegPath = '{_ps_escape(AUTOSTART_REG_KEY)}'
$RunValueName = '{_ps_escape(AUTOSTART_VALUE_NAME)}'
$MutexName = "Local\\JigCraftTray_$Port"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir 'bridge.log'
$ErrLogFile = Join-Path $LogDir 'bridge.err.log'
$SelfScript = $MyInvocation.MyCommand.Path

$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, $MutexName, [ref]$createdNew)
if (-not $createdNew) {{
    if ($OpenUiOnStart) {{
        Start-Process "$BaseUrl/ui"
    }}
    exit 0
}}

function New-StatusIcon([string]$HexColor) {{
    $bmp = New-Object System.Drawing.Bitmap(16, 16)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)
    $bgBrush = New-Object System.Drawing.SolidBrush([System.Drawing.ColorTranslator]::FromHtml('#1e293b'))
    $g.FillEllipse($bgBrush, 0, 0, 15, 15)
    $dotBrush = New-Object System.Drawing.SolidBrush([System.Drawing.ColorTranslator]::FromHtml($HexColor))
    $g.FillEllipse($dotBrush, 3, 3, 9, 9)
    $g.Dispose()
    $bgBrush.Dispose()
    $dotBrush.Dispose()
    return [System.Drawing.Icon]::FromHandle($bmp.GetHicon())
}}

$IconOnline = New-StatusIcon '#22c55e'
$IconStarting = New-StatusIcon '#f59e0b'
$IconOffline = New-StatusIcon '#ef4444'

$script:BridgeProc = $null

function Start-BridgeProcess {{
    Stop-BridgeProcess
    $timestamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $LogFile -Value "[$timestamp] Starting JigCraft bridge on $BaseUrl ..."
    $argsList = "serve --host $HostAddr --port $Port"
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    if ($JigcraftExe -match '\\s+-m\\s+') {{
        $parts = $JigcraftExe -split '\\s+', 2
        $psi.FileName = $parts[0]
        $psi.Arguments = "$($parts[1]) $argsList"
    }} else {{
        $psi.FileName = $JigcraftExe
        $psi.Arguments = $argsList
    }}
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    $proc.add_OutputDataReceived({{
        if ($EventArgs.Data) {{
            try {{ Add-Content -Path $LogFile -Value $EventArgs.Data -ErrorAction SilentlyContinue }} catch {{}}
        }}
    }})
    $proc.add_ErrorDataReceived({{
        if ($EventArgs.Data) {{
            try {{ Add-Content -Path $ErrLogFile -Value $EventArgs.Data -ErrorAction SilentlyContinue }} catch {{}}
        }}
    }})
    [void]$proc.Start()
    $proc.BeginOutputReadLine()
    $proc.BeginErrorReadLine()
    $script:BridgeProc = $proc
}}

function Stop-BridgeProcess {{
    if ($script:BridgeProc -and -not $script:BridgeProc.HasExited) {{
        try {{
            $script:BridgeProc.Kill()
            [void]$script:BridgeProc.WaitForExit(3000)
        }} catch {{}}
    }}
    $script:BridgeProc = $null
}}

function Test-AutostartEnabled {{
    try {{
        $val = (Get-ItemProperty -Path $RunRegPath -Name $RunValueName -ErrorAction Stop).$RunValueName
        return [bool]$val
    }} catch {{
        return $false
    }}
}}

function Set-AutostartEnabled([bool]$Enable) {{
    if ($Enable) {{
        $cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SelfScript`""
        New-Item -Path $RunRegPath -Force | Out-Null
        Set-ItemProperty -Path $RunRegPath -Name $RunValueName -Value $cmd
    }} else {{
        Remove-ItemProperty -Path $RunRegPath -Name $RunValueName -ErrorAction SilentlyContinue
    }}
}}

$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.Icon = $IconStarting
$notify.Text = "JigCraft v$Version - 启动中..."
$notify.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$itemStatus = $menu.Items.Add("状态: 启动中 ($HostAddr`:$Port)")
$itemStatus.Enabled = $false
[void]$menu.Items.Add('-')

$itemOpen = $menu.Items.Add('打开工作台 (/ui)')
$itemRestart = $menu.Items.Add('重启桥接服务')
$itemLogs = $menu.Items.Add('打开日志目录')
$itemUpdate = $menu.Items.Add('检查更新')
$itemAutostart = New-Object System.Windows.Forms.ToolStripMenuItem('开机自启动')
$itemAutostart.CheckOnClick = $true
$itemAutostart.Checked = Test-AutostartEnabled
[void]$menu.Items.Add($itemAutostart)
[void]$menu.Items.Add('-')
$itemExit = $menu.Items.Add('退出 JigCraft')

$notify.ContextMenuStrip = $menu

function Update-HealthStatus {{
    try {{
        $resp = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get -TimeoutSec 2
        $ver = if ($resp.version) {{ $resp.version }} else {{ $Version }}
        $notify.Icon = $IconOnline
        $notify.Text = "JigCraft v$ver - 在线 ($HostAddr`:$Port)"
        $itemStatus.Text = "状态: 运行中 v$ver ($HostAddr`:$Port)"
        return $true
    }} catch {{
        if ($script:BridgeProc -and -not $script:BridgeProc.HasExited) {{
            $notify.Icon = $IconStarting
            $notify.Text = "JigCraft v$Version - 启动中..."
            $itemStatus.Text = "状态: 启动中 ($HostAddr`:$Port)"
        }} else {{
            $notify.Icon = $IconOffline
            $notify.Text = "JigCraft v$Version - 离线"
            $itemStatus.Text = "状态: 离线 ($HostAddr`:$Port)"
        }}
        return $false
    }}
}}

$itemOpen.Add_Click({{ Start-Process "$BaseUrl/ui" }})
$notify.Add_DoubleClick({{ Start-Process "$BaseUrl/ui" }})

$itemRestart.Add_Click({{
    $notify.Icon = $IconStarting
    $itemStatus.Text = "状态: 重启中..."
    Start-BridgeProcess
    $notify.ShowBalloonTip(2000, 'JigCraft', '正在重启本地桥接服务...', [System.Windows.Forms.ToolTipIcon]::Info)
}})

$itemLogs.Add_Click({{
    if (Test-Path $LogDir) {{
        Start-Process explorer.exe -ArgumentList "`"$LogDir`""
    }}
}})

$itemUpdate.Add_Click({{
    try {{
        $meta = Invoke-RestMethod -Uri 'https://pypi.org/pypi/eprj3-jigcraft/json' -Method Get -TimeoutSec 5
        $latest = $meta.info.version
        if ($latest -and ($latest -ne $Version)) {{
            $notify.ShowBalloonTip(4000, 'JigCraft 发现新版本', "当前 v$Version，最新 v$latest。即将打开下载页。", [System.Windows.Forms.ToolTipIcon]::Info)
            Start-Process 'https://github.com/dzsyyds/eprj3-jigcraft/releases'
        }} else {{
            $notify.ShowBalloonTip(2500, 'JigCraft', "当前已是最新版本 v$Version。", [System.Windows.Forms.ToolTipIcon]::Info)
        }}
    }} catch {{
        $notify.ShowBalloonTip(3000, 'JigCraft', '无法连接更新源，请检查网络或访问 GitHub Releases。', [System.Windows.Forms.ToolTipIcon]::Warning)
    }}
}})

$itemAutostart.Add_Click({{
    if (-not $SelfScript) {{
        $itemAutostart.Checked = $false
        $notify.ShowBalloonTip(3000, 'JigCraft', '当前为内存脚本模式，请使用伴侣安装器启用开机自启动。', [System.Windows.Forms.ToolTipIcon]::Warning)
        return
    }}
    Set-AutostartEnabled $itemAutostart.Checked
    $stateText = if ($itemAutostart.Checked) {{ '已开启' }} else {{ '已关闭' }}
    $notify.ShowBalloonTip(2000, 'JigCraft', "开机自启动$stateText。", [System.Windows.Forms.ToolTipIcon]::Info)
}})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 3000
$timer.Add_Tick({{ [void](Update-HealthStatus) }})

$itemExit.Add_Click({{
    $timer.Stop()
    Stop-BridgeProcess
    $notify.Visible = $false
    $notify.Dispose()
    [System.Windows.Forms.Application]::Exit()
}})

try {{
    Start-BridgeProcess
    if ($OpenUiOnStart) {{
        for ($i = 0; $i -lt 20; $i++) {{
            if (Update-HealthStatus) {{ break }}
            Start-Sleep -Milliseconds 300
        }}
        Start-Process "$BaseUrl/ui"
    }} else {{
        [void](Update-HealthStatus)
    }}
    $timer.Start()
    [System.Windows.Forms.Application]::Run()
}} finally {{
    $timer.Stop()
    $timer.Dispose()
    Stop-BridgeProcess
    $notify.Visible = $false
    $notify.Dispose()
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}}
"""


def run_tray(
    *,
    host: str = "127.0.0.1",
    port: int = 18765,
    log_dir: str | Path | None = None,
    open_ui: bool = False,
    script_out: str | Path | None = None,
) -> Path | None:
    """Generate the tray launcher script and optionally launch it on Windows."""
    script_text = build_tray_script(
        host=host,
        port=port,
        log_dir=log_dir,
        open_ui=open_ui,
    )
    if script_out is not None:
        out_path = Path(script_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(script_text, encoding="utf-8-sig")
        return out_path

    if sys.platform != "win32":
        raise RuntimeError("jigcraft tray 仅支持 Windows 桌面环境（非 Windows 请直接使用 `jigcraft serve`）。")

    target_dir = Path(log_dir) if log_dir else Path(DEFAULT_LOG_DIR_ENV)
    target_dir.mkdir(parents=True, exist_ok=True)
    script_path = target_dir / f"jigcraft_tray_{port}.ps1"
    script_path.write_text(script_text, encoding="utf-8-sig")

    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
        ],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return script_path
