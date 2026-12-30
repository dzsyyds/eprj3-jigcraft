#Requires -Version 5.1
<#
.SYNOPSIS
    Cleanly removes the JigCraft Companion installation under %LOCALAPPDATA%\JigCraft.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'JigCraft'),
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$RunRegPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$RunValueName = 'JigCraftTray'
$ShortcutPath = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\JigCraft.lnk'

if ($DryRun) {
    Write-Host "[DryRun] Would remove HKCU Run entry: $RunValueName"
    Write-Host "[DryRun] Would remove shortcut: $ShortcutPath"
    Write-Host "[DryRun] Would remove directory: $InstallDir"
    exit 0
}

Remove-ItemProperty -Path $RunRegPath -Name $RunValueName -ErrorAction SilentlyContinue
if (Test-Path $ShortcutPath) {
    Remove-Item -Force $ShortcutPath
}

Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*$InstallDir*" } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

Start-Sleep -Milliseconds 500
if (Test-Path $InstallDir) {
    Remove-Item -Recurse -Force $InstallDir
}

Write-Host "[JigCraft Uninstaller] Removed $InstallDir cleanly." -ForegroundColor Green
