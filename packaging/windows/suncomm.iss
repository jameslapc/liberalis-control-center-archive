; Copyright (C) 2026 jameslapc
; SPDX-License-Identifier: GPL-3.0-or-later
; Per-user graphical installer for Suncomm Control Center.

#ifndef AppVersion
  #define AppVersion "0"
#endif
#ifndef SourceExe
  #define SourceExe "..\..\dist\SuncommControlCenter.exe"
#endif
#ifndef IconFile
  #define IconFile "..\icons\suncomm-control-center.ico"
#endif
#ifndef WebView2Setup
  #define WebView2Setup "..\..\dist\tools\MicrosoftEdgeWebview2Setup.exe"
#endif
#ifndef WebView2Sha256
  #define WebView2Sha256 "63e5bf691a7ef836950a28ab98dca63a0572bdadabe15a69588e61cf7f1812a1"
#endif

[Setup]
AppId={{8F3C2A71-6B14-4E90-9C55-2D7A1B0E4F18}
AppName=Suncomm Control Center
AppVersion={#AppVersion}
AppPublisher=jameslapc
DefaultDirName={localappdata}\SuncommControlCenter
DefaultGroupName=Suncomm Control Center
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist\release
OutputBaseFilename=SuncommControlCenter-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\SuncommControlCenter.exe
LicenseFile=..\..\LICENSE
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
UsePreviousAppDir=yes
DirExistsWarning=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\static\fonts\OFL.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\README.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#IconFile}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#WebView2Setup}"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: not WebView2Installed

[Icons]
Name: "{group}\Suncomm Control Center"; Filename: "{app}\SuncommControlCenter.exe"; IconFilename: "{app}\suncomm-control-center.ico"
Name: "{autodesktop}\Suncomm Control Center"; Filename: "{app}\SuncommControlCenter.exe"; IconFilename: "{app}\suncomm-control-center.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\SuncommControlCenter.exe"; Description: "Open Suncomm Control Center"; Flags: nowait postinstall skipifsilent

[Code]
var
  PurgeSettings: Boolean;
  PurgeCheck: TNewCheckBox;

function RuntimeVersionOk(const Version: String): Boolean;
begin
  Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed: Boolean;
var
  Version: String;
begin
  Result := False;
  if RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and RuntimeVersionOk(Version) then
    Result := True
  else if RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and RuntimeVersionOk(Version) then
    Result := True
  else if RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and RuntimeVersionOk(Version) then
    Result := True
  else if RegQueryStringValue(HKCU, 'Software\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and RuntimeVersionOk(Version) then
    Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  SetupPath: String;
  ResultCode: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;
  if WebView2Installed then
    Exit;
  SetupPath := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
  if not FileExists(SetupPath) then
  begin
    MsgBox('The Microsoft Edge WebView2 Runtime is missing, and the installer could not find the official bootstrapper. The app will open in your browser if the desktop window cannot start.', mbInformation, MB_OK);
    Exit;
  end;
  if CompareText(GetSHA256OfFile(SetupPath), '{#WebView2Sha256}') <> 0 then
  begin
    MsgBox('The WebView2 bootstrapper checksum did not match. Setup will not run it.', mbError, MB_OK);
    Exit;
  end;
  { Per-user install: the bootstrapper does not need elevation when Setup is not elevated. }
  if not Exec(SetupPath, '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    MsgBox('WebView2 Runtime setup could not be started. The app will open in your browser if the desktop window cannot start.', mbInformation, MB_OK);
end;

procedure InitializeUninstallProgressForm;
begin
  PurgeSettings := False;
  PurgeCheck := TNewCheckBox.Create(UninstallProgressForm);
  PurgeCheck.Parent := UninstallProgressForm;
  PurgeCheck.Caption := 'Also delete my settings';
  PurgeCheck.Checked := False;
  PurgeCheck.Left := UninstallProgressForm.StatusLabel.Left;
  PurgeCheck.Top := UninstallProgressForm.StatusLabel.Top + UninstallProgressForm.StatusLabel.Height + 12;
  PurgeCheck.Width := UninstallProgressForm.ClientWidth - PurgeCheck.Left * 2;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  SettingsDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    { Silent uninstall never shows the checkbox, so settings stay unless asked. }
    if PurgeCheck <> nil then
      PurgeSettings := PurgeCheck.Checked
    else
      PurgeSettings := False;
  end;
  if (CurUninstallStep = usPostUninstall) and PurgeSettings then
  begin
    SettingsDir := ExpandConstant('{userdocs}\..\.config\suncomm-ui');
    if DirExists(SettingsDir) then
      DelTree(SettingsDir, True, True, True);
  end;
end;
