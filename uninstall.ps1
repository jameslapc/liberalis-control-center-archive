# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Remove the current-user install of Suncomm Control Center on Windows.
# Saved router settings are kept unless you pass -PurgeConfig.
#
#   powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
#   powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -PurgeConfig
[CmdletBinding()]
param(
    [switch]$PurgeConfig
)

$ErrorActionPreference = "Stop"
$AppName = "Suncomm Control Center"
$InstallDir = Join-Path $env:LOCALAPPDATA "SuncommControlCenter"
$ConfigDir = Join-Path $HOME ".config\suncomm-ui"

function Remove-IfPresent([string]$Path) {
    if (Test-Path $Path) {
        Remove-Item $Path -Recurse -Force
        Write-Host "Removed $Path"
        return $true
    }
    return $false
}

$removed = $false
$startLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$AppName.lnk"
$deskLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
if (Remove-IfPresent $startLnk) { $removed = $true }
if (Remove-IfPresent $deskLnk) { $removed = $true }
if (Test-Path $InstallDir) {
    $marker = Join-Path $InstallDir ".suncomm-control-center-install"
    $entries = @(Get-ChildItem -Force $InstallDir -ErrorAction SilentlyContinue)
    if ($entries.Count -gt 0 -and -not (Test-Path $marker)) {
        Write-Error "Refusing to delete $InstallDir because it is not a Suncomm Control Center install (missing .suncomm-control-center-install)."
        exit 1
    }
    if (Remove-IfPresent $InstallDir) { $removed = $true }
}

if ($PurgeConfig) {
    if (Remove-IfPresent $ConfigDir) { $removed = $true }
    Write-Host "Removed saved settings in $ConfigDir."
} else {
    Write-Host "Saved settings in $ConfigDir were kept."
    Write-Host "To delete them too, run uninstall.ps1 -PurgeConfig"
}

if (-not $removed) {
    Write-Host "Suncomm Control Center does not appear to be installed."
} else {
    Write-Host "Suncomm Control Center has been uninstalled."
}
