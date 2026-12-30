# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Remove the current-user install of Liberalis Control Center on Windows.
# Saved router settings are kept unless you pass -PurgeConfig.
#
#   powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
#   powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -PurgeConfig
[CmdletBinding()]
param(
    [switch]$PurgeConfig
)

$ErrorActionPreference = "Stop"
$AppName = "Liberalis Control Center"
$LegacyAppName = "Suncomm Control Center"
$InstallDir = Join-Path $env:LOCALAPPDATA "LiberalisControlCenter"
$LegacyInstallDir = Join-Path $env:LOCALAPPDATA "SuncommControlCenter"
$ConfigDir = Join-Path $HOME ".config\liberalis-control-center"
$LegacyConfigDir = Join-Path $HOME ".config\suncomm-ui"

function Remove-IfPresent([string]$Path) {
    if (Test-Path $Path) {
        Remove-Item $Path -Recurse -Force
        Write-Host "Removed $Path"
        return $true
    }
    return $false
}

$removed = $false
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$desktop = [Environment]::GetFolderPath("Desktop")
foreach ($name in @($AppName, $LegacyAppName)) {
    if (Remove-IfPresent (Join-Path $startMenu "$name.lnk")) { $removed = $true }
    if (Remove-IfPresent (Join-Path $desktop "$name.lnk")) { $removed = $true }
    if (Remove-IfPresent (Join-Path $startMenu $name)) { $removed = $true }
}
if (Test-Path $InstallDir) {
    $marker = Join-Path $InstallDir ".liberalis-control-center-install"
    $entries = @(Get-ChildItem -Force $InstallDir -ErrorAction SilentlyContinue)
    if ($entries.Count -gt 0 -and -not (Test-Path $marker)) {
        Write-Error "Refusing to delete $InstallDir because it is not a Liberalis Control Center install (missing .liberalis-control-center-install)."
        exit 1
    }
    if (Remove-IfPresent $InstallDir) { $removed = $true }
}
if (Test-Path $LegacyInstallDir) {
    $legacyMarker = Join-Path $LegacyInstallDir ".suncomm-control-center-install"
    $legacyExe = Join-Path $LegacyInstallDir "SuncommControlCenter.exe"
    if ((Test-Path $legacyMarker) -or (Test-Path $legacyExe)) {
        if (Remove-IfPresent $LegacyInstallDir) { $removed = $true }
    }
}

if ($PurgeConfig) {
    if (Remove-IfPresent $ConfigDir) { $removed = $true }
    if (Remove-IfPresent $LegacyConfigDir) { $removed = $true }
    Write-Host "Removed saved settings in $ConfigDir."
} else {
    Write-Host "Saved settings in $ConfigDir were kept."
    Write-Host "To delete them too, run uninstall.ps1 -PurgeConfig"
}

if (-not $removed) {
    Write-Host "Liberalis Control Center does not appear to be installed."
} else {
    Write-Host "Liberalis Control Center has been uninstalled."
}
