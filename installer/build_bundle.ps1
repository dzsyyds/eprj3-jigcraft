#Requires -Version 5.1
<#
.SYNOPSIS
    Builds a lightweight Windows companion installer bundle zip (wheel + install scripts + optional uv.exe).
#>
[CmdletBinding()]
param(
    [string]$UvExe = '',
    [string]$OutDir = ''
)

$ErrorActionPreference = 'Stop'
$InstallerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $InstallerDir
if (-not $OutDir) { $OutDir = Join-Path $RepoRoot 'dist' }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $PythonExe)) { $PythonExe = 'python' }

Write-Host "[build_bundle] Building pure-Python wheel..." -ForegroundColor Cyan
& $PythonExe -m pip wheel $RepoRoot --no-deps --wheel-dir $OutDir
if ($LASTEXITCODE -ne 0) {
    throw "pip wheel failed with exit code $LASTEXITCODE"
}

$whl = Get-ChildItem -Path $OutDir -Filter 'eprj3_jigcraft-*.whl' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $whl) {
    throw "Built wheel not found in $OutDir"
}

$stageName = $whl.BaseName -replace '-py3-none-any$', ''
$stageDir = Join-Path $OutDir "bundle_$stageName"
if (Test-Path $stageDir) { Remove-Item -Recurse -Force $stageDir }
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null

Copy-Item -Path $whl.FullName -Destination $stageDir -Force
Copy-Item -Path (Join-Path $InstallerDir 'install.ps1') -Destination $stageDir -Force
Copy-Item -Path (Join-Path $InstallerDir 'uninstall.ps1') -Destination $stageDir -Force

if ($UvExe -and (Test-Path $UvExe)) {
    Copy-Item -Path $UvExe -Destination (Join-Path $stageDir 'uv.exe') -Force
    Write-Host "[build_bundle] Embedded uv.exe from $UvExe" -ForegroundColor Cyan
}

$readme = @"
JigCraft 伴侣安装说明（Windows 免管理员 / 免 git / 免系统 Python）
================================================================
1. 解压本压缩包到任意临时目录。
2. 右键 install.ps1 -> 使用 PowerShell 运行（或执行：
   powershell -ExecutionPolicy Bypass -File .\install.ps1）
3. 安装器将自动使用清华 / 阿里云镜像在 %LOCALAPPDATA%\JigCraft
   配置独立运行环境、启动系统托盘图标并验证 /health 在线状态。
4. 卸载时运行 uninstall.ps1 即可彻底清理，不污染系统环境变量。
"@
Set-Content -Path (Join-Path $stageDir 'README-安装说明.txt') -Value $readme -Encoding UTF8

$zipPath = Join-Path $OutDir "JigCraft-Companion-$stageName-win64.zip"
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
Compress-Archive -Path (Join-Path $stageDir '*') -DestinationPath $zipPath -Force
Remove-Item -Recurse -Force $stageDir

Write-Host "[build_bundle] Created: $zipPath" -ForegroundColor Green
