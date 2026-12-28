# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Install Suncomm Control Center for the current Windows user.
# No administrator rights needed. Safe to re-run. Never touches the saved router settings.
#
# From a clone or unzipped folder:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
# Optional desktop shortcut:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Desktop
[CmdletBinding()]
param(
    [switch]$Desktop
)

$ErrorActionPreference = "Stop"
$AppName = "Suncomm Control Center"
$InstallDir = Join-Path $env:LOCALAPPDATA "SuncommControlCenter"
$MinMajor = 3
$MinMinor = 10
$RepoZip = "https://github.com/jameslapc/suncomm-control-center/archive/refs/heads/main.zip"

function Write-Info([string]$Message) {
    Write-Host $Message
}

function Fail([string]$Message) {
    Write-Error $Message
    exit 1
}

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($id)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Find-Python {
    $candidates = @()
    foreach ($name in @("py", "python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $candidates += $cmd.Source }
    }
    foreach ($exe in $candidates) {
        try {
            if ($exe -like "*\py.exe") {
                $output = & $exe -3 -c "import sys; print(sys.executable); print(sys.version_info[0]); print(sys.version_info[1])" 2>$null
            } else {
                $output = & $exe -c "import sys; print(sys.executable); print(sys.version_info[0]); print(sys.version_info[1])" 2>$null
            }
            if (-not $output) { continue }
            $lines = @($output)
            $major = [int]$lines[1]
            $minor = [int]$lines[2]
            if ($major -gt $MinMajor -or ($major -eq $MinMajor -and $minor -ge $MinMinor)) {
                return $lines[0].Trim()
            }
        } catch {
            continue
        }
    }
    return $null
}

function Get-SourceDir {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "suncomm_ui.py"))) {
        return $PSScriptRoot
    }
    Write-Info "Downloading Suncomm Control Center..."
    $tmp = Join-Path $env:TEMP ("suncomm-install-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $zip = Join-Path $tmp "src.zip"
    try {
        Invoke-WebRequest -Uri $RepoZip -OutFile $zip -UseBasicParsing
    } catch {
        Fail "Could not download the app from GitHub. If the repository is private, clone it first and run install.ps1 from that folder."
    }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $found = Get-ChildItem -Path $tmp -Filter "suncomm_ui.py" -Recurse | Select-Object -First 1
    if (-not $found) {
        Fail "The downloaded archive did not contain the app files."
    }
    return $found.Directory.FullName
}

function Copy-AppFiles([string]$Source, [string]$Dest) {
    New-Item -ItemType Directory -Path $Dest -Force | Out-Null
    $names = @(
        "suncomm_ui.py", "desktop_app.py", "keepreach.py", "v15_features.py",
        "tailscale_manager.py", "wgconf.py", "branding.json", "requirements-desktop.txt",
        "LICENSE", "README.md", "uninstall.ps1"
    )
    foreach ($name in $names) {
        $src = Join-Path $Source $name
        if (Test-Path $src) {
            Copy-Item $src (Join-Path $Dest $name) -Force
        }
    }
    $staticSrc = Join-Path $Source "static"
    $staticDest = Join-Path $Dest "static"
    if (Test-Path $staticDest) { Remove-Item $staticDest -Recurse -Force }
    Copy-Item $staticSrc $staticDest -Recurse -Force
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir) {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $Target
    $lnk.Arguments = $Arguments
    $lnk.WorkingDirectory = $WorkDir
    $lnk.WindowStyle = 1
    $lnk.Description = $AppName
    $icon = Join-Path $WorkDir "static\brand\router-icon.svg"
    if (Test-Path $icon) {
        # .lnk icons need .ico/.exe; pythonw is a safe fallback.
        $lnk.IconLocation = "$Target,0"
    }
    $lnk.Save()
}

if (Test-IsAdmin) {
    Write-Info "Note: you are running as Administrator. This installer still writes only to your user folders."
}

$python = Find-Python
if (-not $python) {
    Fail @"
Python 3.10 or newer is required, but it was not found.

Install Python, then run this installer again:
  https://www.python.org/downloads/
  or:  winget install Python.Python.3.12

During setup, tick "Add python.exe to PATH".
"@
}

Write-Info "Using Python: $python"
$source = Get-SourceDir
Write-Info "Installing $AppName..."
Write-Info "Install folder: $InstallDir"

$venvDir = Join-Path $InstallDir ".venv"
$venvBackup = $null
if (Test-Path $venvDir) {
    $venvBackup = Join-Path $env:TEMP ("suncomm-venv-" + [guid]::NewGuid().ToString("N"))
    Move-Item $venvDir $venvBackup
}
if (Test-Path $InstallDir) {
    Remove-Item $InstallDir -Recurse -Force
}
New-Item -ItemType Directory -Path $InstallDir | Out-Null
if ($venvBackup -and (Test-Path $venvBackup)) {
    Move-Item $venvBackup $venvDir
}

Copy-AppFiles -Source $source -Dest $InstallDir

$venvPython = Join-Path $venvDir "Scripts\python.exe"
$venvPythonw = Join-Path $venvDir "Scripts\pythonw.exe"
if (-not (Test-Path $venvPython)) {
    Write-Info "Creating an isolated Python environment..."
    & $python -m venv $venvDir
} else {
    Write-Info "Reusing the existing Python environment..."
}

Write-Info "Installing the desktop window library (pywebview)..."
& $venvPython -m pip install --upgrade pip | Out-Null
$req = Join-Path $InstallDir "requirements-desktop.txt"
try {
    if (Test-Path $req) {
        & $venvPython -m pip install -r $req
    } else {
        & $venvPython -m pip install "pywebview==6.2.1"
    }
} catch {
    Write-Info "pywebview could not be installed. Shortcuts will open browser mode instead."
}

$useBrowser = $false
try {
    & $venvPython (Join-Path $InstallDir "desktop_app.py") --check | Out-Null
    if ($LASTEXITCODE -ne 0) { $useBrowser = $true }
} catch {
    $useBrowser = $true
}

if (-not (Test-Path $venvPythonw)) {
    $venvPythonw = $venvPython
}

if ($useBrowser) {
    $target = $venvPythonw
    $arguments = "`"$(Join-Path $InstallDir 'suncomm_ui.py')`" --open --port 8790"
    Write-Info "Desktop window toolkit not found. Shortcuts will open the app in your browser on this computer."
} else {
    $target = $venvPythonw
    $arguments = "`"$(Join-Path $InstallDir 'desktop_app.py')`""
}

$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
New-Item -ItemType Directory -Path $startMenu -Force | Out-Null
$startLnk = Join-Path $startMenu "$AppName.lnk"
New-Shortcut -Path $startLnk -Target $target -Arguments $arguments -WorkDir $InstallDir
Write-Info "Start Menu shortcut: $startLnk"

if ($Desktop) {
    $desktopDir = [Environment]::GetFolderPath("Desktop")
    $deskLnk = Join-Path $desktopDir "$AppName.lnk"
    New-Shortcut -Path $deskLnk -Target $target -Arguments $arguments -WorkDir $InstallDir
    Write-Info "Desktop shortcut: $deskLnk"
}

Write-Info ""
Write-Info "$AppName is installed."
Write-Info "Your saved router settings were left unchanged."
Write-Info "Open it from the Start Menu, or run:"
Write-Info "  `"$venvPython`" `"$(Join-Path $InstallDir 'desktop_app.py')`" --demo"
Write-Info "Uninstall:"
Write-Info "  powershell -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'uninstall.ps1')`""
