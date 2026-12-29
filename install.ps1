# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Install Liberalis Control Center for the current Windows user.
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
$AppName = "Liberalis Control Center"
$InstallDir = Join-Path $env:LOCALAPPDATA "LiberalisControlCenter"
$MarkerName = ".liberalis-control-center-install"
$MinMajor = 3
$MinMinor = 10
$ReleaseBase = "https://github.com/jameslapc/liberalis-control-center/releases/latest/download"
$ArchiveName = "LiberalisControlCenter-windows-x64.zip"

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

function Get-FullPath([string]$Path) {
    if (-not $Path) { return $Path }
    return [System.IO.Path]::GetFullPath($Path).TrimEnd('\')
}

function Test-PathsOverlap([string]$A, [string]$B) {
    $left = (Get-FullPath $A).ToLowerInvariant()
    $right = (Get-FullPath $B).ToLowerInvariant()
    if ($left -eq $right) { return $true }
    if ($left.StartsWith($right + "\")) { return $true }
    if ($right.StartsWith($left + "\")) { return $true }
    return $false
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

function Get-AppVersion([string]$Root) {
    $ui = Join-Path $Root "suncomm_ui.py"
    if (Test-Path $ui) {
        $text = Get-Content -Raw $ui
        if ($text -match 'APP_VERSION = "([^"]+)"') { return $Matches[1] }
    }
    return ""
}

function Get-SourceDir {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "suncomm_ui.py"))) {
        return @{ Path = $PSScriptRoot; Mode = "source" }
    }
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "LiberalisControlCenter.exe"))) {
        return @{ Path = $PSScriptRoot; Mode = "binary" }
    }
    Write-Info "Downloading the latest Liberalis Control Center release..."
    $tmp = Join-Path $env:TEMP ("liberalis-install-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $zip = Join-Path $tmp $ArchiveName
    $sums = Join-Path $tmp "SHA256SUMS.txt"
    try {
        Invoke-WebRequest -Uri "$ReleaseBase/SHA256SUMS.txt" -OutFile $sums -UseBasicParsing
        Invoke-WebRequest -Uri "$ReleaseBase/$ArchiveName" -OutFile $zip -UseBasicParsing
    } catch {
        Fail "Could not download the latest GitHub Release. Clone the repository and run install.ps1 from that folder if no release is published yet."
    }
    $expected = $null
    foreach ($line in Get-Content $sums) {
        if ($line -match ("^([0-9a-fA-F]{64})\s+\*?" + [regex]::Escape($ArchiveName) + "$")) {
            $expected = $Matches[1].ToLowerInvariant()
            break
        }
    }
    if (-not $expected) {
        Fail "SHA256SUMS.txt does not list $ArchiveName."
    }
    $actual = (Get-FileHash -Algorithm SHA256 -Path $zip).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        Fail "Checksum mismatch for $ArchiveName. The download was not installed."
    }
    Write-Info "Checksum verified for $ArchiveName."
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $exe = Get-ChildItem -Path $tmp -Filter "LiberalisControlCenter.exe" -Recurse | Select-Object -First 1
    if ($exe) {
        return @{ Path = $exe.Directory.FullName; Mode = "binary" }
    }
    $found = Get-ChildItem -Path $tmp -Filter "suncomm_ui.py" -Recurse | Select-Object -First 1
    if (-not $found) {
        Fail "The downloaded archive did not contain the app files."
    }
    return @{ Path = $found.Directory.FullName; Mode = "source" }
}

function Copy-Notices([string]$Source, [string]$Dest) {
    foreach ($name in @("LICENSE", "THIRD_PARTY_NOTICES.txt", "README.txt", "README.md", "OFL.txt")) {
        $src = Join-Path $Source $name
        if (Test-Path $src) {
            Copy-Item $src (Join-Path $Dest $name) -Force
        }
    }
    $ofl = Join-Path $Source "static\fonts\OFL.txt"
    if ((-not (Test-Path (Join-Path $Dest "OFL.txt"))) -and (Test-Path $ofl)) {
        Copy-Item $ofl (Join-Path $Dest "OFL.txt") -Force
    }
    $iconDir = Join-Path $Dest "static\brand"
    New-Item -ItemType Directory -Path $iconDir -Force | Out-Null
    $icon = Join-Path $Source "static\brand\router-icon.svg"
    if (-not (Test-Path $icon)) { $icon = Join-Path $Source "router-icon.svg" }
    if (Test-Path $icon) {
        Copy-Item $icon (Join-Path $iconDir "router-icon.svg") -Force
    }
}

function Copy-AppFiles([string]$Source, [string]$Dest) {
    New-Item -ItemType Directory -Path $Dest -Force | Out-Null
    $names = @(
        "suncomm_ui.py", "desktop_app.py", "keepreach.py", "v15_features.py",
        "wgconf.py", "branding.json", "requirements-desktop.txt",
        "LICENSE", "README.md", "README.txt", "uninstall.ps1", "install.ps1",
        "THIRD_PARTY_NOTICES.txt", "OFL.txt"
    )
    foreach ($name in $names) {
        $src = Join-Path $Source $name
        if (Test-Path $src) {
            Copy-Item $src (Join-Path $Dest $name) -Force
        }
    }
    $staticSrc = Join-Path $Source "static"
    $staticDest = Join-Path $Dest "static"
    if (Test-Path $staticSrc) {
        if (Test-Path $staticDest) { Remove-Item $staticDest -Recurse -Force }
        Copy-Item $staticSrc $staticDest -Recurse -Force
    }
    Copy-Notices -Source $Source -Dest $Dest
}

function Copy-BinaryFiles([string]$Source, [string]$Dest) {
    New-Item -ItemType Directory -Path $Dest -Force | Out-Null
    $exe = Join-Path $Source "LiberalisControlCenter.exe"
    if (-not (Test-Path $exe)) {
        Fail "No standalone binary was found next to this installer."
    }
    Copy-Item $exe (Join-Path $Dest "LiberalisControlCenter.exe") -Force
    foreach ($name in @("uninstall.ps1", "install.ps1")) {
        $src = Join-Path $Source $name
        if (Test-Path $src) { Copy-Item $src (Join-Path $Dest $name) -Force }
    }
    Copy-Notices -Source $Source -Dest $Dest
}

function Write-Marker([string]$Dest, [string]$Version) {
    $marker = Join-Path $Dest $MarkerName
    Set-Content -Path $marker -Value "liberalis-control-center`nversion=$Version" -Encoding ASCII
}

function Test-Staged([string]$Dest) {
    if (-not (Test-Path (Join-Path $Dest $MarkerName))) { Fail "Staged install is missing the marker file." }
    if (-not (Test-Path (Join-Path $Dest "LICENSE"))) { Fail "Staged install is missing LICENSE." }
    $hasApp = (Test-Path (Join-Path $Dest "suncomm_ui.py")) -or (Test-Path (Join-Path $Dest "LiberalisControlCenter.exe"))
    if (-not $hasApp) { Fail "Staged install is incomplete." }
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir) {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $Target
    $lnk.Arguments = $Arguments
    $lnk.WorkingDirectory = $WorkDir
    $lnk.WindowStyle = 1
    $lnk.Description = $AppName
    $lnk.IconLocation = "$Target,0"
    $lnk.Save()
}

if (Test-IsAdmin) {
    Write-Info "Note: you are running as Administrator. This installer still writes only to your user folders."
}

$sourceInfo = Get-SourceDir
$source = $sourceInfo.Path
$mode = $sourceInfo.Mode

if (Test-PathsOverlap $source $InstallDir) {
    Fail "Refusing to install because the source folder and the install folder overlap.`n  source:  $(Get-FullPath $source)`n  install: $(Get-FullPath $InstallDir)`nRun the installer from a clone or extracted folder outside the install directory."
}

if (Test-Path $InstallDir) {
    $existing = @(Get-ChildItem -Force $InstallDir -ErrorAction SilentlyContinue)
    $marker = Join-Path $InstallDir $MarkerName
    if ($existing.Count -gt 0 -and -not (Test-Path $marker)) {
        Fail "Refusing to replace $InstallDir because it is not a Liberalis Control Center install (missing $MarkerName)."
    }
}

$python = $null
if ($mode -eq "source") {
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
}

Write-Info "Installing $AppName..."
Write-Info "Install folder: $InstallDir"

$parent = Split-Path -Parent $InstallDir
New-Item -ItemType Directory -Path $parent -Force | Out-Null
$stage = Join-Path $parent (".LiberalisControlCenter.stage." + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage | Out-Null

try {
    if (Test-Path (Join-Path $InstallDir ".venv")) {
        Copy-Item (Join-Path $InstallDir ".venv") (Join-Path $stage ".venv") -Recurse -Force
    }

    if ($mode -eq "binary") {
        Copy-BinaryFiles -Source $source -Dest $stage
    } else {
        Copy-AppFiles -Source $source -Dest $stage
        $venvDir = Join-Path $stage ".venv"
        $venvPython = Join-Path $venvDir "Scripts\python.exe"
        if (-not (Test-Path $venvPython)) {
            Write-Info "Creating an isolated Python environment..."
            & $python -m venv $venvDir
        } else {
            Write-Info "Reusing the existing Python environment..."
        }
        Write-Info "Installing the desktop window library (pywebview)..."
        & $venvPython -m pip install --upgrade pip | Out-Null
        $req = Join-Path $stage "requirements-desktop.txt"
        try {
            if (Test-Path $req) {
                & $venvPython -m pip install -r $req
            } else {
                & $venvPython -m pip install "pywebview==6.2.1"
            }
        } catch {
            Write-Info "pywebview could not be installed. Shortcuts will open browser mode instead."
        }
    }

    $version = Get-AppVersion $stage
    Write-Marker -Dest $stage -Version $version
    if ($env:SUNCOMM_INSTALL_TEST_FAIL -eq "stage") {
        Fail "Simulated staging failure"
    }
    Test-Staged $stage

    $backup = $null
    if (Test-Path $InstallDir) {
        $backup = Join-Path $parent (".LiberalisControlCenter.backup." + [guid]::NewGuid().ToString("N"))
        Move-Item $InstallDir $backup
    }
    try {
        Move-Item $stage $InstallDir
        $stage = $null
        if ($backup -and (Test-Path $backup)) {
            Remove-Item $backup -Recurse -Force
        }
    } catch {
        if ($backup -and (Test-Path $backup) -and -not (Test-Path $InstallDir)) {
            Move-Item $backup $InstallDir
        }
        Fail "Could not move the new install into place. The previous install was restored."
    }
} finally {
    if ($stage -and (Test-Path $stage)) {
        Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$useBrowser = $false
$target = $null
$arguments = ""
if ($mode -eq "binary") {
    $target = Join-Path $InstallDir "LiberalisControlCenter.exe"
    $arguments = ""
} else {
    $venvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
    $venvPythonw = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
    try {
        & $venvPython (Join-Path $InstallDir "desktop_app.py") --check | Out-Null
        if ($LASTEXITCODE -ne 0) { $useBrowser = $true }
    } catch {
        $useBrowser = $true
    }
    if (-not (Test-Path $venvPythonw)) { $venvPythonw = $venvPython }
    if ($useBrowser) {
        $target = $venvPythonw
        $arguments = "`"$(Join-Path $InstallDir 'suncomm_ui.py')`" --open --port 8790"
        Write-Info "Desktop window toolkit not found. Shortcuts will open the app in your browser on this computer."
    } else {
        $target = $venvPythonw
        $arguments = "`"$(Join-Path $InstallDir 'desktop_app.py')`""
    }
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

function Remove-LegacyInstall {
    $legacyName = "Suncomm Control Center"
    $legacyDir = Join-Path $env:LOCALAPPDATA "SuncommControlCenter"
    $startMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    foreach ($path in @(
        (Join-Path $startMenuDir "$legacyName.lnk"),
        (Join-Path ([Environment]::GetFolderPath("Desktop")) "$legacyName.lnk"),
        (Join-Path $startMenuDir $legacyName)
    )) {
        if (Test-Path $path) {
            Remove-Item $path -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    if (Test-Path $legacyDir) {
        $legacyMarker = Join-Path $legacyDir ".suncomm-control-center-install"
        $legacyExe = Join-Path $legacyDir "SuncommControlCenter.exe"
        if ((Test-Path $legacyMarker) -or (Test-Path $legacyExe)) {
            Remove-Item $legacyDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Remove-LegacyInstall

Write-Info ""
Write-Info "$AppName is installed."
Write-Info "Your saved router settings were left unchanged."
Write-Info "Open it from the Start Menu."
Write-Info "Uninstall:"
Write-Info "  powershell -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'uninstall.ps1')`""
