#Requires -Version 5.1
<#
.SYNOPSIS
    JigCraft Companion zero-friction Windows installer (no git, no system Python, no admin).
.DESCRIPTION
    Installs an isolated portable Python environment via uv under %LOCALAPPDATA%\JigCraft,
    installs the bundled eprj3_jigcraft wheel using Tsinghua/Aliyun PyPI mirrors,
    creates a native Windows system tray launcher, and verifies /health returns 200 OK.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'JigCraft'),
    [string]$WheelPath = '',
    [string]$PythonVersion = '3.11',
    [string]$HostAddr = '127.0.0.1',
    [int]$Port = 18765,
    [string[]]$Mirrors = @(
        'https://pypi.tuna.tsinghua.edu.cn/simple',
        'https://mirrors.aliyun.com/pypi/simple',
        'https://pypi.org/simple'
    ),
    [switch]$DryRun,
    [switch]$NoShortcut,
    [switch]$SkipLaunch
)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinDir = Join-Path $InstallDir 'bin'
$VenvDir = Join-Path $InstallDir 'venv'
$PythonCacheDir = Join-Path $InstallDir 'python'
$LogDir = Join-Path $InstallDir 'logs'
$UvTarget = Join-Path $BinDir 'uv.exe'
$PrimaryMirror = $Mirrors[0]
$FallbackMirror = if ($Mirrors.Count -gt 1) { $Mirrors[1] } else { 'https://pypi.org/simple' }

function Write-Step([string]$Msg) {
    Write-Host "[JigCraft Installer] $Msg" -ForegroundColor Cyan
}

function Resolve-WheelPath {
    if ($WheelPath) {
        if (-not (Test-Path $WheelPath)) {
            throw "Specified wheel not found: $WheelPath"
        }
        return (Resolve-Path $WheelPath).Path
    }
    $bundled = Get-ChildItem -Path $ScriptDir -Filter 'eprj3_jigcraft-*.whl' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($bundled) {
        return $bundled.FullName
    }
    return ''
}

function Resolve-UvBinary {
    $bundledUv = Join-Path $ScriptDir 'uv.exe'
    if (Test-Path $bundledUv) {
        Write-Step "Using bundled uv.exe: $bundledUv"
        if (-not $DryRun) {
            New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
            Copy-Item -Path $bundledUv -Destination $UvTarget -Force
        }
        return $UvTarget
    }
    if (Test-Path $UvTarget) {
        Write-Step "Using existing uv.exe: $UvTarget"
        return $UvTarget
    }
    $existing = Get-Command uv -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Step "Using uv from PATH: $($existing.Source)"
        return $existing.Source
    }
    if ($DryRun) {
        Write-Step "[DryRun] Would download standalone uv.exe to $UvTarget"
        return $UvTarget
    }
    Write-Step "Downloading standalone uv.exe to $UvTarget ..."
    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
    $zipPath = Join-Path $env:TEMP 'jigcraft-uv-x86_64.zip'
    $extractDir = Join-Path $env:TEMP 'jigcraft-uv-extract'
    $uvUrl = 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip'
    Invoke-WebRequest -Uri $uvUrl -OutFile $zipPath -UseBasicParsing
    if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force
    $found = Get-ChildItem -Path $extractDir -Filter 'uv.exe' -Recurse | Select-Object -First 1
    if (-not $found) {
        throw "uv.exe not found inside downloaded archive."
    }
    Copy-Item -Path $found.FullName -Destination $UvTarget -Force
    Remove-Item -Force -ErrorAction SilentlyContinue $zipPath
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $extractDir
    return $UvTarget
}

$resolvedWheel = Resolve-WheelPath
$packageSpec = if ($resolvedWheel) { $resolvedWheel } else { 'eprj3-jigcraft' }

Write-Step "Target directory (no admin required): $InstallDir"
Write-Step "Package source: $packageSpec"
Write-Step "Primary mirror: $PrimaryMirror"
Write-Step "Fallback mirror: $FallbackMirror"

$uvExe = Resolve-UvBinary

if ($DryRun) {
    Write-Step "[DryRun] Would create dirs: $BinDir, $PythonCacheDir, $LogDir"
    Write-Step "[DryRun] Would run: `"$uvExe`" venv `"$VenvDir`" --python $PythonVersion"
    Write-Step "[DryRun] Would run: `"$uvExe`" pip install --python `"$VenvDir\Scripts\python.exe`" --index-url `"$PrimaryMirror`" --extra-index-url `"$FallbackMirror`" `"$packageSpec`""
    Write-Step "[DryRun] Would export tray script to $BinDir\jigcraft_tray.ps1 and launcher $BinDir\jigcraft-tray.cmd"
    if (-not $NoShortcut) {
        Write-Step "[DryRun] Would create Start Menu shortcut: $env:APPDATA\Microsoft\Windows\Start Menu\Programs\JigCraft.lnk"
    }
    if (-not $SkipLaunch) {
        Write-Step "[DryRun] Would launch tray and verify http://$HostAddr`:$Port/health"
    }
    Write-Step "[DryRun] Plan verified (no files modified)."
    exit 0
}

New-Item -ItemType Directory -Force -Path $InstallDir, $BinDir, $PythonCacheDir, $LogDir | Out-Null
$env:UV_PYTHON_INSTALL_DIR = $PythonCacheDir

Write-Step "Creating isolated Python $PythonVersion environment..."
& $uvExe venv $VenvDir --python $PythonVersion
if ($LASTEXITCODE -ne 0) {
    throw "uv venv failed with exit code $LASTEXITCODE"
}

$venvPython = Join-Path $VenvDir 'Scripts\python.exe'
$jigcraftExe = Join-Path $VenvDir 'Scripts\jigcraft.exe'

Write-Step "Installing JigCraft via PyPI mirrors..."
& $uvExe pip install --python $venvPython --index-url $PrimaryMirror --extra-index-url $FallbackMirror $packageSpec
if ($LASTEXITCODE -ne 0) {
    throw "uv pip install failed with exit code $LASTEXITCODE"
}

$trayScript = Join-Path $BinDir 'jigcraft_tray.ps1'
Write-Step "Generating native Windows tray script: $trayScript"
& $jigcraftExe tray --host $HostAddr --port $Port --log-dir $LogDir --script-out $trayScript
if ($LASTEXITCODE -ne 0) {
    throw "jigcraft tray --script-out failed with exit code $LASTEXITCODE"
}

$trayCmd = Join-Path $BinDir 'jigcraft-tray.cmd'
$cmdBody = @"
@echo off
start "" powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "$trayScript"
"@
Set-Content -Path $trayCmd -Value $cmdBody -Encoding ASCII

if (-not $NoShortcut) {
    $shortcutPath = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\JigCraft.lnk'
    $wsh = New-Object -ComObject WScript.Shell
    $sc = $wsh.CreateShortcut($shortcutPath)
    $sc.TargetPath = 'powershell.exe'
    $sc.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$trayScript`""
    $sc.WorkingDirectory = $InstallDir
    $sc.Description = 'JigCraft Companion Tray & Local Bridge'
    $sc.Save()
    Write-Step "Created Start Menu shortcut: $shortcutPath"
}

if (-not $SkipLaunch) {
    Write-Step "Starting JigCraft tray launcher..."
    Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass', '-File', "`"$trayScript`""
    )
    $healthUrl = "http://$HostAddr`:$Port/health"
    $ok = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $resp = Invoke-RestMethod -Uri $healthUrl -Method Get -TimeoutSec 2
            if ($resp.status -eq 'ok' -or $resp.version) {
                Write-Step "Bridge healthy: $healthUrl (version=$($resp.version))"
                $ok = $true
                break
            }
        } catch {}
    }
    if (-not $ok) {
        Write-Warning "Tray started, but /health did not respond within 15s. Check logs under $LogDir."
    }
}

Write-Step "Installation complete! No system Python, git, or admin rights were required."
