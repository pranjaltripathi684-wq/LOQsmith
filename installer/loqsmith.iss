; SPDX-License-Identifier: GPL-3.0-or-later
; Copyright (C) 2026 Pranjal Tripathi
;
; LOQsmith's setup program, for Inno Setup 7. scripts\build_installer.py compiles it and passes
;   Version    0.11.0
;   Package    the folder made by scripts\build_package.py
;   Tested     the laptops LOQsmith can change, as |type/BIOS|type/BIOS|
;   Rehearsal  only for scripts\rehearse_installer.py: a folder in which to try everything
;              without administrator rights, instead of the real places
;
; This script only asks, unpacks and shows. Everything that can go wrong (checking the files,
; replacing the service, going back to the old version) is done by the new version itself:
; loqsmith\installer.py. It explains the order of things, and tests\test_installer.py tests it.

#ifdef Rehearsal
  #define Id "LOQsmith " + ExtractFileName(Rehearsal)
  #define Rights "lowest"
  #define Home Rehearsal + "\LOQsmith"
  #define StartMenu Rehearsal + "\Start menu"
  #define Startup Rehearsal + "\Startup"
  #define Task "LOQsmith rehearsal"
#else
  #define Id "{{5E8D8912-C4EE-4955-817E-0786C93F9CA2}"
  #define Rights "admin"
  #define Home "{commonpf64}\LOQsmith"
  #define StartMenu "{commonprograms}"
  #define Startup "{commonstartup}"
  #define Task "LOQsmith Service"
#endif

[Setup]
AppId={#Id}
AppName=LOQsmith
AppVersion={#Version}
AppVerName=LOQsmith {#Version}
AppPublisher=Pranjal Tripathi
AppPublisherURL=https://github.com/pranjaltripathi684-wq/LOQsmith
AppCopyright=Copyright (C) 2026 Pranjal Tripathi
VersionInfoVersion={#Version}
SetupMutex={#Id}-Setup,Global\{#Id}-Setup

PrivilegesRequired={#Rights}
SetupArchitecture=x64
ArchitecturesAllowed=x64os
MinVersion=10.0.17763

; One fixed place: the service relies on a folder that only administrators can change
DefaultDirName={#Home}
DisableDirPage=yes
UsePreviousAppDir=no
DisableProgramGroupPage=yes

; Nothing in use is ever overwritten: each version has its own folder (VersionDir)
CloseApplications=no
RestartApplications=no

; Every install writes the same few entries, so the newest list is enough
UninstallLogMode=overwrite
UninstallDisplayName=LOQsmith
UninstallDisplayIcon={uninstallexe}

SetupIconFile=..\package_bin\loqsmith.ico
WizardStyle=modern dynamic
; made by scripts\make_icon.py; the same in Windows' dark mode
WizardSmallImageFile=wizard-corner.png
WizardSmallImageFileDynamicDark=wizard-corner.png
WizardImageFile=wizard-side.png
WizardImageFileDynamicDark=wizard-side.png
#ifdef Rehearsal
Compression=none
#else
Compression=lzma2/max
SolidCompression=yes
#endif
SetupLogging=yes

[Messages]
FinishedLabelNoIcons=LOQsmith is installed and its service is running. You find it in the Start menu, and near the clock while it runs.
ConfirmUninstall=Remove LOQsmith from this PC?%n%nYour laptop keeps the settings it has now. If you want its original ones back, choose No, open LOQsmith and use "Restore all" first.

[Tasks]
Name: autostart; Description: "Start LOQsmith whenever I sign in (its icon appears near the clock)"

[Dirs]
Name: "{app}"; Flags: uninsalwaysuninstall

[Files]
; uninsneveruninstall keeps these files out of Setup's own list of things to undo: when a
; setup fails or is cancelled, DeinitializeSetup decides whether the new folder may go.
Source: "{#Package}\*"; Excludes: "\package.json"; DestDir: "{code:VersionDir}"; Flags: ignoreversion recursesubdirs uninsneveruninstall
; the last file: when it is there, the new version is complete
Source: "{#Package}\package.json"; DestDir: "{code:VersionDir}"; Flags: ignoreversion uninsneveruninstall; AfterInstall: Switch

[INI]
; Writes nothing. It is what Setup looks at right after the switch and before it replaces its
; own uninstaller. If the switch was undone, asking for this file name stops Setup (see Switch).
Filename: "{code:Stop}"; Section: "none"; Check: SwitchWasUndone

[Run]
; Through Explorer, so that LOQsmith never inherits Setup's administrator rights
Filename: "{win}\explorer.exe"; Parameters: """{#StartMenu}\LOQsmith.lnk"""; Description: "Start LOQsmith"; Flags: postinstall nowait skipifsilent; Check: NewVersionWorks

[UninstallDelete]
; Written by loqsmith\installer.py. Setup does not touch these when it takes back an install.
Type: files; Name: "{#StartMenu}\LOQsmith.lnk"
Type: files; Name: "{#Startup}\LOQsmith.lnk"
Type: files; Name: "{app}\loqsmith.cmd"
Type: filesandordirs; Name: "{app}\versions"

[Code]
const
  // exit codes of loqsmith\installer.py
  DONE = 0;
  DONE_WITH_NOTES = 20;
  FAILED_AND_UNDONE = 21;
  NOT_STARTED = -1;

var
  NewDir: String;        // where this version goes
  Began: Boolean;        // files may have been copied there
  Told: String;          // what the user should read
  Touched: Boolean;      // the version in use may have been changed
  Works: Boolean;        // the new version's service answered
  Undone: Boolean;       // it did not work, and everything is as before
  Keep: Boolean;         // the new folder is in use, or could be

// ---- before installing ----------------------------------------------------------------------

function BiosValue(const Name: String): String;
var
  Value: String;
begin
  if RegQueryStringValue(HKEY_LOCAL_MACHINE, 'HARDWARE\DESCRIPTION\System\BIOS', Name, Value) then
    Result := Trim(Value)
  else
    Result := '';
end;

// The same rule as in loqsmith\machine.py, which decides it whenever LOQsmith runs. This is
// only so that the user knows before installing.
function ThisLaptop(const Space, NewLine: String): String;
var
  Kind, Bios: String;
begin
  Kind := BiosValue('SystemProductName');
  Bios := BiosValue('BIOSVersion');
  Result := Space + BiosValue('SystemFamily') + ', type ' + Kind + ', BIOS ' + Bios + NewLine + Space;
  if CompareText(BiosValue('SystemManufacturer'), 'LENOVO') <> 0 then
    Result := Space + 'Not a Lenovo laptop: most of LOQsmith will not work here.'
  else if Pos('|' + Uppercase(Kind + '/' + Bios) + '|', '{#Tested}') > 0 then
    Result := Result + 'Tested with LOQsmith: you can change its settings.'
  else
    Result := Result + 'Not tested with LOQsmith: it shows settings, but changes none.';
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := 'This PC:' + NewLine + ThisLaptop(Space, NewLine) + NewLine + NewLine +
    'Setup will:' + NewLine +
    Space + 'Install LOQsmith {#Version} in ' + WizardDirValue + NewLine +
    Space + 'Install its background service, which starts with Windows';
  if WizardIsTaskSelected('autostart') then
    Result := Result + NewLine + Space + 'Start LOQsmith whenever you sign in';
  if DirExists(WizardDirValue) then
    Result := Result + NewLine + NewLine + 'The version you have now:' + NewLine +
      Space + 'Is replaced only when the new one has passed its checks. If the new one' + NewLine +
      Space + 'does not start properly, Setup goes back to it.';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // the command line can still ask for another folder
  if CompareText(WizardDirValue, ExpandConstant('{#Home}')) <> 0 then
    Result := 'LOQsmith can only be installed in ' + ExpandConstant('{#Home}') + '.'
  else
    Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    Began := True;
end;

// A folder of its own for every version, and another one if that exists: the version in use
// is never written to, not even when the same one is installed again.
function VersionDir(Param: String): String;
var
  N: Integer;
begin
  if NewDir = '' then begin
    NewDir := ExpandConstant('{app}\versions\{#Version}');
    N := 2;
    while DirExists(NewDir) or FileExists(NewDir) do begin
      NewDir := ExpandConstant('{app}\versions\{#Version}-') + IntToStr(N);
      N := N + 1;
    end;
  end;
  Result := NewDir;
end;

// ---- running loqsmith\installer.py ------------------------------------------------------------

procedure Hear(const S: String; const Error, FirstLine: Boolean);
var
  Rest: String;
begin
  Log(S);
  Rest := Copy(S, 3, Length(S));
  if Copy(S, 1, 2) = '= ' then
    Touched := True
  else if Copy(S, 1, 2) = '! ' then
    Told := Told + Rest + #13#10
  else if Copy(S, 1, 2) = '* ' then begin
    if IsUninstaller then
      UninstallProgressForm.StatusLabel.Caption := Rest + '...'
    else
      WizardForm.StatusLabel.Caption := Rest + '...';
  end;
end;

function RunVersion(const Folder, Arguments: String): Integer;
var
  Code: Integer;
begin
  Told := '';
  Result := NOT_STARTED;
  try
    if ExecAndLogOutput(Folder + '\runtime\python.exe',
        '-I -B "' + Folder + '\run_setup.py" ' + Arguments, ExpandConstant('{sys}'),
        SW_SHOWNORMAL, ewWaitUntilTerminated, Code, @Hear) then
      Result := Code
    else
      Told := SysErrorMessage(Code);
  except
    Told := GetExceptionMessage;
  end;
  Log('Exit code of ' + Folder + ' ' + Arguments + ': ' + IntToStr(Result));
end;

// ---- installing -------------------------------------------------------------------------------

procedure Switch;
var
  Arguments, Text: String;
  Code: Integer;
begin
  WizardForm.CancelButton.Enabled := False;       // from here on it is finished or undone
  WizardForm.FilenameLabel.Caption := '';
  Arguments := 'install';
  if WizardIsTaskSelected('autostart') then
    Arguments := Arguments + ' --autostart';
  Code := RunVersion(NewDir, Arguments);
  Works := (Code = DONE) or (Code = DONE_WITH_NOTES);
  Undone := (Code = FAILED_AND_UNDONE) or not (Works or Touched);
  Keep := not Undone;
  if Works then begin
    if Told <> '' then
      SuppressibleMsgBox(Told, mbInformation, MB_OK, IDOK);
    Exit;
  end;
  if Code = FAILED_AND_UNDONE then
    Text := Told                                  // it also says what is running now
  else if Undone then
    Text := 'The new version could not check itself (code ' + IntToStr(Code) + '). ' + Told + #13#10 +
      'Nothing was changed.'
  else
    Text := 'It was cut short while replacing the old version (code ' + IntToStr(Code) + ').' + #13#10 +
      'Restart your PC, then run this setup program again.';
  SuppressibleMsgBox('LOQsmith {#Version} could not be installed.' + #13#10#13#10 + Text,
    mbCriticalError, MB_OK, IDOK);
  if Undone then begin
    // As if the user had clicked Cancel: Setup takes back what it did itself, and ends. This
    // needs a window; without one (/VERYSILENT) the entry in [INI] stops Setup a moment later.
    WizardForm.CancelButton.Enabled := True;
    WizardForm.Close;
  end;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if Undone then
    Confirm := False;                             // the user knows, and has nothing to decide
end;

function SwitchWasUndone: Boolean;
begin
  Result := Undone;
end;

function Stop(Param: String): String;
begin
  RaiseException('LOQsmith {#Version} was not installed');
end;

function NewVersionWorks: Boolean;
begin
  Result := Works;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and not Works then begin
    WizardForm.FinishedHeadingLabel.Caption := 'LOQsmith is not ready';
    WizardForm.FinishedLabel.Caption := 'Restart your PC, then run this setup program again.';
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if Works then
    Result := 0
  else
    Result := FAILED_AND_UNDONE + 1;
end;

procedure DeinitializeSetup;
begin
  if Began and (NewDir <> '') and not Keep then begin
    DelTree(NewDir, True, True, True);
    // these go only if they are empty: when there was no LOQsmith before
    RemoveDir(ExtractFileDir(NewDir));
    RemoveDir(ExtractFileDir(ExtractFileDir(NewDir)));
  end;
end;

// ---- removing ---------------------------------------------------------------------------------

// Normally there is one version. Of an older one, files that were in use can be left, but
// never its run_setup.py.
function RemoveService(const Arguments: String): Integer;
var
  Versions: String;
  Found: TFindRec;
begin
  Result := NOT_STARTED;
  Versions := ExpandConstant('{app}\versions\');
  if FindFirst(Versions + '*', Found) then
    try
      repeat
        if FileExists(Versions + Found.Name + '\run_setup.py') then
          Result := RunVersion(Versions + Found.Name, Arguments);
      until (Result = DONE) or (Result = DONE_WITH_NOTES) or (Result = FAILED_AND_UNDONE)
        or not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Arguments: String;
  Code, Ignored: Integer;
begin
  if CurUninstallStep <> usUninstall then
    Exit;
  Arguments := 'uninstall';
  if SuppressibleMsgBox('Delete LOQsmith''s data too?' + #13#10#13#10 +
      'That is its history, the original settings it noted, your automatic profiles and your ' +
      'game library. Choose No to keep them for the next time you install it.',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
    Arguments := Arguments + ' --delete-data';
  Code := RemoveService(Arguments);
  if Code = FAILED_AND_UNDONE then begin
    SuppressibleMsgBox(Told, mbCriticalError, MB_OK, IDOK);
    Abort;                                        // nothing has been deleted yet
  end else if Code = DONE_WITH_NOTES then
    SuppressibleMsgBox(Told, mbInformation, MB_OK, IDOK)
  else if Code <> DONE then begin
    // Its files are damaged. Whatever else is left, a service without files must not be.
    Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN "{#Task}"', '', SW_HIDE,
      ewWaitUntilTerminated, Ignored);
    Exec(ExpandConstant('{sys}\schtasks.exe'), '/Delete /F /TN "{#Task}"', '', SW_HIDE,
      ewWaitUntilTerminated, Ignored);
    SuppressibleMsgBox('LOQsmith''s files are damaged, so its service and files are only deleted.' + #13#10#13#10 +
      'If you had paused Lenovo Vantage with LOQsmith, it stays paused. To change that, install ' +
      'LOQsmith again and choose "Resume Vantage".', mbInformation, MB_OK, IDOK);
  end;
end;
