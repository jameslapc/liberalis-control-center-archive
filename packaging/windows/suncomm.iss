; Copyright (C) 2026 jameslapc
; SPDX-License-Identifier: GPL-3.0-or-later
; Per-user graphical installer for Liberalis Control Center.

#ifndef AppVersion
  #define AppVersion "0"
#endif
#ifndef SourceExe
  #define SourceExe "..\..\dist\LiberalisControlCenter.exe"
#endif
#ifndef IconFile
  #define IconFile "..\icons\liberalis-control-center.ico"
#endif
#ifndef WebView2Setup
  #define WebView2Setup "..\..\dist\tools\MicrosoftEdgeWebview2Setup.exe"
#endif
#ifndef WebView2Sha256
  #define WebView2Sha256 "63e5bf691a7ef836950a28ab98dca63a0572bdadabe15a69588e61cf7f1812a1"
#endif

[Setup]
AppId={{8F3C2A71-6B14-4E90-9C55-2D7A1B0E4F18}
AppName=Liberalis Control Center
AppVersion={#AppVersion}
AppPublisher=jameslapc
DefaultDirName={localappdata}\LiberalisControlCenter
DefaultGroupName=Liberalis Control Center
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist\release
OutputBaseFilename=LiberalisControlCenter-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\LiberalisControlCenter.exe
LicenseFile=..\..\LICENSE
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
UsePreviousAppDir=no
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
Name: "{group}\Liberalis Control Center"; Filename: "{app}\LiberalisControlCenter.exe"; IconFilename: "{app}\liberalis-control-center.ico"
Name: "{autodesktop}\Liberalis Control Center"; Filename: "{app}\LiberalisControlCenter.exe"; IconFilename: "{app}\liberalis-control-center.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\LiberalisControlCenter.exe"; Description: "Open Liberalis Control Center"; Flags: nowait postinstall skipifsilent

[Code]
var
  PurgeSettings: Boolean;

function NormalizeDir(const Dir: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Trim(Dir));
end;

function SameDir(const A, B: String): Boolean;
begin
  Result := (A <> '') and (B <> '') and (CompareText(NormalizeDir(A), NormalizeDir(B)) = 0);
end;

function IsOurInstallName(const Name: String): Boolean;
var
  Lower: String;
begin
  Lower := Lowercase(Name);
  Result :=
    (Lower = 'liberaliscontrolcenter.exe') or
    (Lower = 'suncommcontrolcenter.exe') or
    (Lower = 'license') or
    (Lower = 'ofl.txt') or
    (Lower = 'third_party_notices.txt') or
    (Lower = 'readme.txt') or
    (Lower = 'liberalis-control-center.ico') or
    (Lower = 'suncomm-control-center.ico') or
    (Copy(Lower, 1, 5) = 'unins');
end;

function FolderHasUnrelatedFiles(const Dir: String): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if not DirExists(Dir) then
    Exit;
  if FindFirst(AddBackslash(Dir) + '*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Name <> '.') and (FindRec.Name <> '..') and (not IsOurInstallName(FindRec.Name)) then
        begin
          Result := True;
          Exit;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

function InstallDirAllowed(const Dir: String): Boolean;
var
  Profile: String;
begin
  Result := False;
  if Trim(Dir) = '' then
    Exit;
  Profile := GetEnv('USERPROFILE');
  if SameDir(Dir, ExtractFileDir(ExpandConstant('{srcexe}'))) then
    Exit;
  if SameDir(Dir, Profile) then
    Exit;
  if SameDir(Dir, ExpandConstant('{userdesktop}')) then
    Exit;
  if SameDir(Dir, ExpandConstant('{userdocs}')) then
    Exit;
  if SameDir(Dir, AddBackslash(Profile) + 'Downloads') then
    Exit;
  if FolderHasUnrelatedFiles(Dir) then
    Exit;
  Result := True;
end;

function RefuseBadInstallDir(const Dir: String): Boolean;
begin
  Result := InstallDirAllowed(Dir);
  if (not Result) and (not WizardSilent) then
    MsgBox('Liberalis Control Center cannot be installed in that folder. Choose a dedicated folder, such as the default location under your user profile. Setup will not install into the Desktop, Downloads, Documents, your user folder, the folder that holds this setup file, or a folder that already has other files.', mbError, MB_OK);
end;

function InitializeSetup: Boolean;
var
  Dir: String;
begin
  Result := True;
  Dir := ExpandConstant('{param:DIR|}');
  if (Dir <> '') and (not RefuseBadInstallDir(Dir)) then
    Result := False;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
    Result := RefuseBadInstallDir(WizardDirValue);
end;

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

procedure RemoveLegacyInstall;
var
  LegacyDir: String;
  StartMenu: String;
  DesktopDir: String;
begin
  { Same AppId upgrades the previous product. Drop the old folder and shortcuts
    so the renamed app is the only copy. Settings folders are left alone. }
  StartMenu := ExpandConstant('{userprograms}');
  DesktopDir := ExpandConstant('{userdesktop}');
  DeleteFile(StartMenu + '\Suncomm Control Center.lnk');
  DeleteFile(DesktopDir + '\Suncomm Control Center.lnk');
  if DirExists(StartMenu + '\Suncomm Control Center') then
    DelTree(StartMenu + '\Suncomm Control Center', True, True, True);
  LegacyDir := ExpandConstant('{localappdata}\SuncommControlCenter');
  if DirExists(LegacyDir) and (FileExists(LegacyDir + '\SuncommControlCenter.exe') or FileExists(LegacyDir + '\.suncomm-control-center-install')) then
    DelTree(LegacyDir, True, True, True);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  SetupPath: String;
  ResultCode: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;
  RemoveLegacyInstall;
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

function InitializeUninstall: Boolean;
begin
  Result := True;
  PurgeSettings := False;
  { Silent uninstall keeps settings unless the test switch asks to purge them. }
  if CompareText(ExpandConstant('{param:PURGESETTINGS|0}'), '1') = 0 then
    PurgeSettings := True
  else if not UninstallSilent then
  begin
    if MsgBox('Also delete your Liberalis Control Center settings? Your router passwords and preferences will be removed.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      PurgeSettings := True;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  SettingsDir: String;
  LegacySettingsDir: String;
begin
  if (CurUninstallStep = usPostUninstall) and PurgeSettings then
  begin
    SettingsDir := GetEnv('USERPROFILE') + '\.config\liberalis-control-center';
    if DirExists(SettingsDir) then
      DelTree(SettingsDir, True, True, True);
    LegacySettingsDir := GetEnv('USERPROFILE') + '\.config\suncomm-ui';
    if DirExists(LegacySettingsDir) then
      DelTree(LegacySettingsDir, True, True, True);
  end;
end;
