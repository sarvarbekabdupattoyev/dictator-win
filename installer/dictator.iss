; Dictator for Windows - Setup (Inno Setup 6.7+)
;
; Built by installer/build.ps1, which defines AppVersion, WheelFile and WheelDir (and optionally RepoUrl and
; NativeExe, the path of the Rust helper dictator-native.exe: it is installed to {app}\bin when given).
; The setup is small: it carries the Dictator wheel and the lock file, and downloads the rest from official sources:
;   - uv (astral-sh/uv GitHub release, SHA-256 pinned below), which then installs
;   - Python 3.12 (python-build-standalone, hashes pinned inside uv) and every library at the exact versions and
;     hashes of uv.lock (PyPI);
;   - the Microsoft Visual C++ runtime when missing (Microsoft, Authenticode signature checked);
;   - per user: Hermes Agent (official installer, pinned commit), the Whisper model (Hugging Face), optionally
;     Ollama (GitHub release, SHA-256 pinned) and a local model, and Docker Desktop (winget) for the isolated mode.
;
; Page order: language, welcome, license, Permissions, AI model, Speech model, folder, Required components, ready,
; install + downloads (one progress page), finish.
;
; Silent/unattended install (IT, tests):
;   Dictator-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES [/CURRENTUSER] [/DIR=...] [/MODE=native|docker]
;     [/PROVIDER=chatgpt|anthropic|openai|openrouter|xai|ollama-cloud|ollama|lmstudio|none] [/OLLAMAMODEL=qwen3:8b]
;     [/WHISPER=auto|tiny|base|small|medium|large-v3-turbo|none] [/MIC=1|0] [/AUTOSTART=1|0] [/KEEPAWAKE=1|0]
;     [/TASKS="agent,gpu,path"] [/DATADIR=<folder instead of %LOCALAPPDATA%\Dictator>] [/NOUSERSTEPS=1]
;   Uninstall: unins000.exe /VERYSILENT [/REMOVEDATA=1]
;
; Update (started by Dictator's updater, dictator.update; an upgrade asks nothing and keeps the data folder):
;   Dictator-Setup.exe /SILENT /SUPPRESSMSGBOXES /NORESTART /NOCANCEL /UPDATE=1 /WAITPID=<Dictator's pid>
;     /SIGNAL=<mutex name> /CURRENTUSER|/ALLUSERS /LOG=<file> /LANG=uz|en|ru
;   /SIGNAL: Setup creates this mutex as soon as it runs (past the UAC prompt), and only then does Dictator quit.
;   /WAITPID: files are replaced only after that process has exited; afterwards Dictator is started again as the
;   user, also when the update failed (the previous version is still installed then).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef WheelFile
  #error Run installer\build.ps1 (WheelFile is not defined)
#endif
#ifndef WheelDir
  #define WheelDir "..\dist"
#endif
#define Website "https://diktator.uz"
#ifndef RepoUrl
  #define RepoUrl "https://github.com/sarvarbekabdupattoyev/dictator-win"
#endif
; The mutex the running app holds (dictator.app.main SETUP_MUTEX) and how long an update waits for the old app to
; exit. Overridable only so the update mode can be tested next to a running Dictator.
#ifndef AppMutexName
  #define AppMutexName "DictatorAppMutex"
#endif
#ifndef OldAppWaitSeconds
  #define OldAppWaitSeconds "120"
#endif

#define AppName "Dictator"
#define AppGuid "6B0E6F7C-3A0B-4F7E-9C1D-2E5A8D4B7F10"
#define UvVersion "0.13.5"
#define UvSha256 "a38b8d1902b7cfbc76b423ba1bb456f623f42064cdc72628b6075b89afd1019a"
#define UvSize "15264056"
; CPython from python-build-standalone: the exact build uv 0.13.5 itself installs for "3.12" (uv python list 3.12).
; Unpacked to {app}\python as a plain interpreter (not a uv-managed one: those use NTFS junctions, which Setup's
; RedirectionGuard refuses to follow in a per-user install).
#define PyVersion "3.12.15"
#define PyBuild "20261021"
#define PyArchive "cpython-3.12.15+20261021-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
#define PyUrl "https://github.com/astral-sh/python-build-standalone/releases/download/20261021/cpython-3.12.15%2B20261021-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
#define PySha256 "aac5d331fc3307343f95928fdbea4583f0d53973d08c7e1d081884fbd229a0e1"
#define PySize "21990627"
#define VcRedistUrl "https://aka.ms/vs/17/release/vc_redist.x64.exe"
#define AumId "Telegram.Dictator"

[Setup]
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Dictator for Windows
AppPublisherURL={#Website}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#Website}
AppCopyright=Apache License 2.0
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup
; product name and version in Setup's file metadata (SignPath checks the product name before signing)
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoProductTextVersion={#AppVersion}
VersionInfoCompany=Dictator for Windows
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=Dictator-Setup-{#AppVersion}
SetupIconFile=..\assets\dictator.ico
UninstallDisplayIcon={app}\dictator.ico
UninstallDisplayName={#AppName}
WizardStyle=modern dynamic
WizardSizePercent=110,110
WizardImageFile=art\wizard-*.png
WizardSmallImageFile=art\small-*.png
Compression=lzma2/ultra64
SolidCompression=yes
; "Ask the computer for access" first: the install-mode dialog (all users = UAC prompt, recommended)
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
ArchiveExtraction=full
AppMutex={#AppMutexName},Global\{#AppMutexName}
SetupMutex=DictatorSetupMutex,Global\DictatorSetupMutex
CloseApplications=no
ChangesEnvironment=yes
ShowLanguageDialog=yes
; Uzbek (the app's default language) is preselected in the dialog, whatever the Windows display language is
LanguageDetectionMethod=none
UsePreviousLanguage=no
UsePreviousTasks=yes
; the runtime (Python + libraries) is downloaded after the files: reserve room for it
ExtraDiskSpaceRequired=2400000000
SetupLogging=yes
; Inno's RedirectionGuard (refuse junctions made by non-admins) reaches the processes Setup starts, which breaks
; uv-managed Pythons (Hermes' own installer uses them: error 448). Setup never writes where a non-admin can plant a
; junction: elevated steps work in the app folder, and the users-writable subfolder is created there by Setup.
RedirectionGuard=no
#ifdef Sign
SignTool=signtool
SignedUninstaller=yes
#endif

[Languages]
; InfoBeforeFile: the privacy summary page after the license (PRIVACY.md in full; code signing policy requirement)
Name: "uz"; MessagesFile: "lang\uz.isl,lang\custom-uz.isl"; InfoBeforeFile: "privacy-uz.txt"
Name: "en"; MessagesFile: "compiler:Default.isl,lang\custom-en.isl"; InfoBeforeFile: "privacy-en.txt"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl,lang\custom-ru.isl"; InfoBeforeFile: "privacy-ru.txt"

[Tasks]
Name: "agent"; Description: "{cm:TaskAgent}"; GroupDescription: "{cm:GroupNeeds}"
Name: "gpu"; Description: "{cm:TaskGpu}"; GroupDescription: "{cm:GroupNeeds}"; Check: HasNvidiaGpu
Name: "memory"; Description: "{cm:TaskMemory}"; GroupDescription: "{cm:GroupNeeds}"
Name: "dockerdesktop"; Description: "{cm:TaskDocker}"; GroupDescription: "{cm:GroupNeeds}"; Check: DockerMissing; Flags: unchecked
Name: "path"; Description: "{cm:TaskPath}"; GroupDescription: "{cm:GroupShortcuts}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:GroupShortcuts}"

[Files]
Source: "{#WheelDir}\{#WheelFile}"; DestDir: "{app}\lib"; Flags: ignoreversion
Source: "..\pyproject.toml"; DestDir: "{app}\lib"; Flags: ignoreversion
Source: "..\uv.lock"; DestDir: "{app}\lib"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}\lib"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\assets\dictator.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "bin\*.cmd"; DestDir: "{app}\bin"; Flags: ignoreversion
#ifdef NativeExe
; The native helper (docs/NATIVE_HELPER.md): found by dictator.native.locate at {app}\bin\dictator-native.exe,
; removed with {app}\bin on uninstall and replaced by every update (the app, and with it the helper, has exited).
Source: "{#NativeExe}"; DestDir: "{app}\bin"; Flags: ignoreversion
#endif
; uv and Python are downloaded in [Code] (CurStepChanged ssInstall) and refused unless their SHA-256 matches.

[Dirs]
; the per-user step (run as the signed-in user, not elevated) writes its progress and log here; nothing ever runs
; from this folder (the step's working folder is {app}, see RunStep) and Setup only reads what is in it
Name: "{app}\setup-logs\user"; Permissions: users-modify

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\runtime\Scripts\dictator-app.exe"; WorkingDir: "{app}"; \
  IconFilename: "{app}\dictator.ico"; Comment: "{cm:AppDescription}"; AppUserModelID: "{#AumId}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\runtime\Scripts\dictator-app.exe"; WorkingDir: "{app}"; \
  IconFilename: "{app}\dictator.ico"; Comment: "{cm:AppDescription}"; AppUserModelID: "{#AumId}"; Tasks: desktopicon

[Registry]
; Settings > Privacy > Microphone > "Microphone access" for this device (the per-user switches are set as the user)
Root: HKLM; Subkey: "SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"; \
  ValueType: string; ValueName: "Value"; ValueData: "Allow"; Check: IsAdminInstallMode and MicAllowed

[Run]
Filename: "{app}\runtime\Scripts\dictator-app.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; \
  Flags: postinstall nowait skipifsilent runasoriginaluser; Check: RuntimeReady

[UninstallDelete]
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\uv"
Type: filesandordirs; Name: "{app}\lib"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\setup-logs"
Type: filesandordirs; Name: "{app}\runtime.old"
Type: filesandordirs; Name: "{app}\python.old"
Type: filesandordirs; Name: "{app}\uv.old"
Type: files; Name: "{app}\datadir.txt"
Type: files; Name: "{app}\tools-version.txt"

[Code]
const
  EnvKeyMachine = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';
  EnvKeyUser = 'Environment';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppGuid}}_is1';
  PROVIDER_COUNT = 9;
  OLLAMA_COUNT = 4;
  WHISPER_COUNT = 7;

function GetTickCount: DWord; external 'GetTickCount@kernel32.dll stdcall';
function OpenProcess(DesiredAccess: DWord; InheritHandle: BOOL; ProcessId: DWord): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: DWord): DWord;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL; external 'CloseHandle@kernel32.dll stdcall';

var
  PermPage, ModelPage, VoicePage: TWizardPage;
  PermList, ModeList, ProviderList, WhisperList: TNewCheckListBox;
  ProgressPage: TOutputProgressWizardPage;
  ProviderIds: array [0..8] of String;
  ProviderItems: array [0..8] of Integer;
  OllamaTags: array [0..3] of String;
  OllamaItems: array [0..3] of Integer;
  WhisperIds: array [0..6] of String;
  WhisperItems: array [0..6] of Integer;
  ItemMic, ItemAutostart, ItemAwake, ItemNative, ItemDocker: Integer;
  StepCounter: Integer;
  RuntimeOk, NeedReboot, RemoveData: Boolean;
  Warnings: String;
  WasInstalled: Boolean;
  OldAppGone: Boolean;            { update mode: the Dictator that started this update has exited }
  RelaunchDir: String;            { update mode: the app folder, to start Dictator again when Setup ends }

{ ------------------------------------------------------------------------------------------------ small helpers }

function Q(const S: String): String;
begin
  Result := '"' + S + '"';
end;

function ParamOn(const Name: String; Default: Boolean): Boolean;
var
  V: String;
begin
  if Default then V := '1' else V := '0';
  V := Lowercase(ExpandConstant('{param:' + Name + '|' + V + '}'));
  Result := (V = '1') or (V = 'yes') or (V = 'true') or (V = 'on');
end;

function UpdateMode: Boolean;
begin
  Result := ParamOn('UPDATE', False);
end;

function WaitPid: Integer;
begin
  Result := StrToIntDef(ExpandConstant('{param:WAITPID|0}'), 0);
end;

function SafeMutexName(const S: String): Boolean;
var
  I: Integer;
begin
  Result := (Length(S) > 0) and (Length(S) <= 100);
  for I := 1 to Length(S) do
    if Pos(S[I], 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_') = 0 then Result := False;
end;

{ Wait (up to Seconds) for the Dictator that started this update to exit; True when it's gone. }
function WaitForOldApp(Seconds: Integer): Boolean;
var
  H: THandle;
  Waited: Integer;
begin
  Result := True;
  if WaitPid <= 0 then exit;
  H := OpenProcess($00100000 { SYNCHRONIZE }, False, WaitPid);
  if H = 0 then exit;                            { already gone }
  try
    Result := False;
    Waited := 0;
    while (not Result) and (Waited < Seconds * 1000) do begin
      Result := WaitForSingleObject(H, 250) = 0;
      Waited := Waited + 250;
    end;
  finally
    CloseHandle(H);
  end;
end;

function InitializeSetup: Boolean;
begin
  { remembered now: by ssPostInstall this very install has written the key }
  WasInstalled := RegKeyExists(HKA, UninstallKey);
  if UpdateMode then begin
    if RegQueryStringValue(HKA, UninstallKey, 'InstallLocation', RelaunchDir) then
      RelaunchDir := RemoveBackslashUnlessRoot(RelaunchDir);
    Log('Update mode: waiting for process ' + IntToStr(WaitPid) + ', app folder ' + RelaunchDir);
  end;
  Result := True;
end;

{ Update mode: tell Dictator's updater that Setup really runs - past the UAC prompt and past the AppMutex check,
  which Setup makes after InitializeSetup - so only now does Dictator quit. }
procedure SignalUpdaterStarted;
var
  Signal: String;
begin
  if not UpdateMode then exit;
  Signal := ExpandConstant('{param:SIGNAL|}');
  if SafeMutexName(Signal) then begin
    CreateMutex(Signal);
    Log('Update mode: signalled ' + Signal);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not UpdateMode then exit;
  { no file is replaced while the old Dictator (and the runtime it loaded) is still running }
  OldAppGone := WaitForOldApp({#OldAppWaitSeconds});
  if not OldAppGone then
    Result := CustomMessage('UpdateAppStillRunning')
  else begin
    Log('Update mode: the old app has exited');
    RelaunchDir := ExpandConstant('{app}');
    { another copy started meanwhile (by hand, or another Windows user): it would lock the files being replaced }
    if CheckForMutexes('{#AppMutexName},Global\{#AppMutexName}') then begin
      Result := CustomMessage('UpdateAppReopened');
      RelaunchDir := '';                         { it already runs: don't start a second one }
    end;
  end;
end;

procedure DeinitializeSetup;
var
  Exe: String;
  Code: Integer;
begin
  { update mode: start Dictator again as the user - the new version, or the previous one if the update failed }
  if not UpdateMode then exit;
  if (WaitPid <= 0) or (RelaunchDir = '') then begin
    Log('Update mode: Dictator is not started again (no process to replace, or another copy runs)');
    exit;
  end;
  if not OldAppGone then OldAppGone := WaitForOldApp(30);
  if not OldAppGone then begin
    Log('Update mode: the old Dictator still runs; not starting a second copy');
    exit;
  end;
  Exe := RelaunchDir + '\runtime\Scripts\dictator-app.exe';
  if not FileExists(Exe) then begin
    Log('Update mode: ' + Exe + ' is missing; Dictator is not started again');
    exit;
  end;
  { --after-update: the app waits until this Setup has exited (dictator.app.launch) }
  if ExecAsOriginalUser(Exe, '--after-update', RelaunchDir, SW_SHOWNORMAL, ewNoWait, Code) then
    Log('Update mode: started Dictator again: ' + Exe)
  else
    Log('Update mode: could not start Dictator again (' + SysErrorMessage(Code) + ')');
end;

function IsUpgrade: Boolean;
begin
  Result := WasInstalled;
end;

function HasNvidiaGpu: Boolean;
begin
  Result := FileExists(ExpandConstant('{sys}\nvcuda.dll'));
end;

function DockerMissing: Boolean;
begin
  Result := (FileSearch('docker.exe', GetEnv('PATH')) = '') and
    not FileExists(ExpandConstant('{commonpf64}\Docker\Docker\resources\bin\docker.exe'));
end;

// Elevated steps keep their batch files and logs in the app folder (Program Files: only administrators can write
// there, so nobody can swap a batch file that Setup then runs elevated). The per-user step runs as the signed-in
// user, who must write its own log and status: it gets one users-writable subfolder that Setup creates inside the
// app folder (so it can't be pre-planted as a junction). Every user of the PC can write there, so nothing is ever
// run from it: the step's working folder is {app} (python -m would import a planted package from its working
// folder, cmd would run a planted chcp.bat), Python gets -P and chcp its full path. Setup itself only reads there
// (no elevated delete a planted junction could redirect): the step's files get fresh, unguessable names instead.
function WorkDir: String;
begin
  Result := ExpandConstant('{app}\setup-logs');
  ForceDirectories(Result);
end;

function UserWorkDir: String;
begin
  Result := ExpandConstant('{app}\setup-logs\user');     { created by [Dirs], writable by users }
  ForceDirectories(Result);
end;

var
  UserTag: String;

{ This Setup run's part of the per-user step's file names: never used before, so nothing has to be deleted first. }
function UserRunTag: String;
begin
  if UserTag = '' then
    UserTag := GetDateTimeString('yyyymmddhhnnss', #0, #0) + '-' + IntToStr(Random(1000000000));
  Result := UserTag;
end;

function StepFile(AsUser: Boolean; const Ext: String): String;
begin
  if AsUser then
    Result := UserWorkDir + '\step' + IntToStr(StepCounter) + '-' + UserRunTag + Ext
  else
    Result := WorkDir + '\step' + IntToStr(StepCounter) + Ext;
end;

function ChcpUtf8: String;                    { full path: cmd looks in its working folder before PATH }
begin
  Result := Q(ExpandConstant('{sys}\chcp.com')) + ' 65001 >nul';
end;

function HomeArg: String;
var
  D: String;
begin
  D := ExpandConstant('{param:DATADIR|}');
  if D <> '' then Result := ' --home ' + Q(D) else Result := '';
end;

function MicAllowed: Boolean;
begin
  Result := PermList.Checked[ItemMic];
end;

function DockerMode: Boolean;
begin
  Result := ModeList.Checked[ItemDocker];
end;

function RuntimeReady: Boolean;
begin
  Result := RuntimeOk;
end;

function SelectedProvider: String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to PROVIDER_COUNT - 1 do
    if ProviderList.Checked[ProviderItems[I]] then Result := ProviderIds[I];
end;

function SelectedProviderCaption: String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to PROVIDER_COUNT - 1 do
    if ProviderList.Checked[ProviderItems[I]] then Result := ProviderList.ItemCaption[ProviderItems[I]];
end;

function SelectedOllamaModel: String;
var
  I: Integer;
begin
  Result := '';
  if SelectedProvider <> 'ollama' then exit;
  for I := 0 to OLLAMA_COUNT - 1 do
    if ProviderList.Checked[OllamaItems[I]] then Result := OllamaTags[I];
  if Result = '' then Result := OllamaTags[1];
end;

function SelectedWhisper: String;
var
  I: Integer;
begin
  Result := 'auto';
  for I := 0 to WHISPER_COUNT - 1 do
    if WhisperList.Checked[WhisperItems[I]] then Result := WhisperIds[I];
end;

function SelectedWhisperCaption: String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to WHISPER_COUNT - 1 do
    if WhisperList.Checked[WhisperItems[I]] then Result := WhisperList.ItemCaption[WhisperItems[I]];
end;

function OnOff(B: Boolean): String;
begin
  if B then Result := 'on' else Result := 'off';
end;

function NoAmp(const S: String): String;      { a caption without its keyboard accelerator mark }
begin
  Result := S;
  StringChangeEx(Result, '&', '', True);
end;

{ ------------------------------------------------------------------------------------------------ PATH }

procedure EnvPath(const Dir: String; Add: Boolean);
var
  Root: Integer;
  Key, Paths, Needle: String;
  P: Integer;
begin
  if IsAdminInstallMode then begin Root := HKEY_LOCAL_MACHINE; Key := EnvKeyMachine; end
  else begin Root := HKEY_CURRENT_USER; Key := EnvKeyUser; end;
  if not RegQueryStringValue(Root, Key, 'Path', Paths) then Paths := '';
  Needle := ';' + Uppercase(Dir) + ';';
  P := Pos(Needle, ';' + Uppercase(Paths) + ';');
  if Add then begin
    if P > 0 then exit;
    if (Paths <> '') and (Copy(Paths, Length(Paths), 1) <> ';') then Paths := Paths + ';';
    Paths := Paths + Dir;
  end else begin
    if P = 0 then exit;
    Delete(Paths, P, Length(Dir) + 1);           { P is 1-based in ';'+Paths; removes "Dir;" or ";Dir" }
    if (Length(Paths) > 0) and (Paths[Length(Paths)] = ';') then Delete(Paths, Length(Paths), 1);
    if (Length(Paths) > 0) and (Paths[1] = ';') then Delete(Paths, 1, 1);
  end;
  RegWriteExpandStringValue(Root, Key, 'Path', Paths);
end;

{ ------------------------------------------------------------------------------------------------ pages }

function AddList(Page: TWizardPage; Top, Height: Integer): TNewCheckListBox;
begin
  Result := TNewCheckListBox.Create(Page);
  Result.Parent := Page.Surface;
  Result.Top := Top;
  Result.Left := 0;
  Result.Width := Page.SurfaceWidth;
  Result.Height := Height;
  Result.Anchors := [akLeft, akTop, akRight, akBottom];
  Result.BorderStyle := bsNone;
  Result.ParentColor := True;
  Result.MinItemHeight := WizardForm.TasksList.MinItemHeight;
  Result.ShowLines := False;
  Result.WantTabs := True;
end;

function AddIntro(Page: TWizardPage; const Text: String): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.Caption := Text;
  Result.WordWrap := True;
  Result.Width := Page.SurfaceWidth;
  Result.Anchors := [akLeft, akTop, akRight];
  Result.AdjustHeight;
end;

procedure CreatePermissionsPage;
var
  Intro: TNewStaticText;
  Top: Integer;
  Native: Boolean;
begin
  PermPage := CreateCustomPage(wpLicense, CustomMessage('PermCaption'), CustomMessage('PermDesc'));
  Intro := AddIntro(PermPage, CustomMessage('PermIntro'));
  Top := Intro.Top + Intro.Height + ScaleY(8);
  PermList := AddList(PermPage, Top, ScaleY(66));
  PermList.Anchors := [akLeft, akTop, akRight];
  ItemMic := PermList.AddCheckBox(CustomMessage('PermMic'), '', 0, ParamOn('MIC', True), True, False, False, nil);
  ItemAutostart := PermList.AddCheckBox(CustomMessage('PermAutostart'), '', 0, ParamOn('AUTOSTART', True), True, False, False, nil);
  ItemAwake := PermList.AddCheckBox(CustomMessage('PermAwake'), '', 0, ParamOn('KEEPAWAKE', False), True, False, False, nil);
  Top := PermList.Top + PermList.Height + ScaleY(6);
  ModeList := AddList(PermPage, Top, PermPage.SurfaceHeight - Top);
  Native := Lowercase(ExpandConstant('{param:MODE|native}')) <> 'docker';
  ModeList.AddGroup(CustomMessage('ModeGroup'), '', 0, nil);
  ItemNative := ModeList.AddRadioButton(CustomMessage('ModeNative'), '', 0, Native, True, nil);
  ItemDocker := ModeList.AddRadioButton(CustomMessage('ModeDocker'), '', 0, not Native, True, nil);
end;

procedure CreateModelPage;
var
  Intro: TNewStaticText;
  Want, WantOllama: String;
  I: Integer;
  Known: Boolean;
begin
  ProviderIds[0] := 'chatgpt';      ProviderIds[1] := 'anthropic';  ProviderIds[2] := 'openai';
  ProviderIds[3] := 'openrouter';   ProviderIds[4] := 'xai';        ProviderIds[5] := 'ollama-cloud';
  ProviderIds[6] := 'ollama';       ProviderIds[7] := 'lmstudio';   ProviderIds[8] := '';
  OllamaTags[0] := 'qwen3:4b'; OllamaTags[1] := 'qwen3:8b'; OllamaTags[2] := 'qwen3:14b'; OllamaTags[3] := 'gpt-oss:20b';
  { an unknown /PROVIDER= value falls back to ChatGPT, an unknown /OLLAMAMODEL= to the recommended one }
  Want := Lowercase(ExpandConstant('{param:PROVIDER|chatgpt}'));
  if Want = 'none' then Want := '';
  Known := False;
  for I := 0 to PROVIDER_COUNT - 1 do
    if ProviderIds[I] = Want then Known := True;
  if not Known then Want := 'chatgpt';
  WantOllama := Lowercase(ExpandConstant('{param:OLLAMAMODEL|qwen3:8b}'));
  Known := False;
  for I := 0 to OLLAMA_COUNT - 1 do
    if OllamaTags[I] = WantOllama then Known := True;
  if not Known then WantOllama := OllamaTags[1];
  { a model radio is a child of the Ollama radio: checking one selects Ollama, so only when Ollama is wanted }
  if Want <> 'ollama' then WantOllama := '';

  ModelPage := CreateCustomPage(PermPage.ID, CustomMessage('ModelCaption'), CustomMessage('ModelDesc'));
  Intro := AddIntro(ModelPage, CustomMessage('ModelIntro'));
  ProviderList := AddList(ModelPage, Intro.Top + Intro.Height + ScaleY(6),
    ModelPage.SurfaceHeight - Intro.Height - ScaleY(6));
  ProviderItems[0] := ProviderList.AddRadioButton(CustomMessage('ProvChatgpt'), '', 0, Want = 'chatgpt', True, nil);
  ProviderItems[1] := ProviderList.AddRadioButton(CustomMessage('ProvAnthropic'), '', 0, Want = 'anthropic', True, nil);
  ProviderItems[2] := ProviderList.AddRadioButton(CustomMessage('ProvOpenai'), '', 0, Want = 'openai', True, nil);
  ProviderItems[3] := ProviderList.AddRadioButton(CustomMessage('ProvOpenrouter'), '', 0, Want = 'openrouter', True, nil);
  ProviderItems[4] := ProviderList.AddRadioButton(CustomMessage('ProvXai'), '', 0, Want = 'xai', True, nil);
  ProviderItems[5] := ProviderList.AddRadioButton(CustomMessage('ProvOllamaCloud'), '', 0, Want = 'ollama-cloud', True, nil);
  ProviderItems[6] := ProviderList.AddRadioButton(CustomMessage('ProvOllama'), '', 0, Want = 'ollama', True, nil);
  OllamaItems[0] := ProviderList.AddRadioButton(CustomMessage('OllamaQwen4'), '', 1, WantOllama = OllamaTags[0], True, nil);
  OllamaItems[1] := ProviderList.AddRadioButton(CustomMessage('OllamaQwen8'), '', 1, WantOllama = OllamaTags[1], True, nil);
  OllamaItems[2] := ProviderList.AddRadioButton(CustomMessage('OllamaQwen14'), '', 1, WantOllama = OllamaTags[2], True, nil);
  OllamaItems[3] := ProviderList.AddRadioButton(CustomMessage('OllamaGptOss'), '', 1, WantOllama = OllamaTags[3], True, nil);
  ProviderItems[7] := ProviderList.AddRadioButton(CustomMessage('ProvLmstudio'), '', 0, Want = 'lmstudio', True, nil);
  ProviderItems[8] := ProviderList.AddRadioButton(CustomMessage('ProvLater'), '', 0, Want = '', True, nil);
end;

procedure CreateVoicePage;
var
  Intro, Hardware: TNewStaticText;
  Want, Auto: String;
  Top, I: Integer;
begin
  WhisperIds[0] := 'auto'; WhisperIds[1] := 'tiny'; WhisperIds[2] := 'base'; WhisperIds[3] := 'small';
  WhisperIds[4] := 'medium'; WhisperIds[5] := 'large-v3-turbo'; WhisperIds[6] := 'none';
  Want := Lowercase(ExpandConstant('{param:WHISPER|auto}'));
  Top := 0;
  for I := 0 to WHISPER_COUNT - 1 do
    if WhisperIds[I] = Want then Top := 1;
  if Top = 0 then Want := 'auto';
  if HasNvidiaGpu then Auto := 'large-v3-turbo, GPU' else Auto := 'small, CPU';

  VoicePage := CreateCustomPage(ModelPage.ID, CustomMessage('VoiceCaption'), CustomMessage('VoiceDesc'));
  Intro := AddIntro(VoicePage, CustomMessage('VoiceIntro'));
  Hardware := TNewStaticText.Create(VoicePage);
  Hardware.Parent := VoicePage.Surface;
  if HasNvidiaGpu then Hardware.Caption := CustomMessage('VoiceGpuFound') else Hardware.Caption := CustomMessage('VoiceNoGpu');
  Hardware.Top := Intro.Top + Intro.Height + ScaleY(6);
  Hardware.Font.Style := [fsBold];
  Top := Hardware.Top + Hardware.Height + ScaleY(6);
  WhisperList := AddList(VoicePage, Top, VoicePage.SurfaceHeight - Top);
  WhisperItems[0] := WhisperList.AddRadioButton(FmtMessage(CustomMessage('WhisperAuto'), [Auto]), '', 0, Want = 'auto', True, nil);
  WhisperItems[1] := WhisperList.AddRadioButton(CustomMessage('WhisperTiny'), '', 0, Want = 'tiny', True, nil);
  WhisperItems[2] := WhisperList.AddRadioButton(CustomMessage('WhisperBase'), '', 0, Want = 'base', True, nil);
  WhisperItems[3] := WhisperList.AddRadioButton(CustomMessage('WhisperSmall'), '', 0, Want = 'small', True, nil);
  WhisperItems[4] := WhisperList.AddRadioButton(CustomMessage('WhisperMedium'), '', 0, Want = 'medium', True, nil);
  WhisperItems[5] := WhisperList.AddRadioButton(CustomMessage('WhisperTurbo'), '', 0, Want = 'large-v3-turbo', True, nil);
  WhisperItems[6] := WhisperList.AddRadioButton(CustomMessage('WhisperNone'), '', 0, Want = 'none', True, nil);
end;

procedure InitializeWizard;
begin
  CreatePermissionsPage;
  CreateModelPage;
  CreateVoicePage;
  ProgressPage := CreateOutputProgressPage(CustomMessage('StepsCaption'), CustomMessage('StepsDesc'));
  SignalUpdaterStarted;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  { an update keeps the choices made the first time (they live in the user's settings now) }
  Result := IsUpgrade and ((PageID = PermPage.ID) or (PageID = ModelPage.ID) or (PageID = VoicePage.ID));
end;

procedure CurPageChanged(CurPageID: Integer);
var
  I: Integer;
begin
  if CurPageID = wpSelectTasks then begin
    WizardForm.PageNameLabel.Caption := CustomMessage('NeedsCaption');
    WizardForm.PageDescriptionLabel.Caption := CustomMessage('NeedsDesc');
    { Docker Desktop is offered only for the isolated mode }
    for I := 0 to WizardForm.TasksList.Items.Count - 1 do
      if WizardForm.TasksList.ItemCaption[I] = CustomMessage('TaskDocker') then begin
        WizardForm.TasksList.Checked[I] := DockerMode;
        WizardForm.TasksList.ItemEnabled[I] := DockerMode;
      end;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
var
  S, Perms: String;
begin
  S := MemoDirInfo + NewLine + NewLine;
  if not IsUpgrade then begin
    Perms := '';
    if PermList.Checked[ItemMic] then Perms := Perms + Space + NoAmp(PermList.ItemCaption[ItemMic]) + NewLine;
    if PermList.Checked[ItemAutostart] then Perms := Perms + Space + NoAmp(PermList.ItemCaption[ItemAutostart]) + NewLine;
    if PermList.Checked[ItemAwake] then Perms := Perms + Space + NoAmp(PermList.ItemCaption[ItemAwake]) + NewLine;
    if DockerMode then Perms := Perms + Space + NoAmp(ModeList.ItemCaption[ItemDocker]) + NewLine
    else Perms := Perms + Space + NoAmp(ModeList.ItemCaption[ItemNative]) + NewLine;
    S := S + CustomMessage('ReadyPerms') + NewLine + Perms + NewLine;
    S := S + CustomMessage('ReadyModel') + NewLine + Space + SelectedProviderCaption;
    if SelectedOllamaModel <> '' then S := S + ' - ' + SelectedOllamaModel;
    S := S + NewLine;
    if (SelectedProvider <> '') and (SelectedProvider <> 'ollama') and (SelectedProvider <> 'lmstudio') then
      S := S + Space + CustomMessage('ReadyKeyLater') + NewLine;
    S := S + NewLine + CustomMessage('ReadyVoice') + NewLine + Space + SelectedWhisperCaption + NewLine + NewLine;
  end;
  S := S + CustomMessage('ReadyDownloads') + NewLine;
  S := S + Space + FmtMessage(CustomMessage('ReadyDlUv'), ['{#UvVersion}']) + NewLine;
  S := S + Space + CustomMessage('ReadyDlRuntime') + NewLine;
  if IsAdminInstallMode then S := S + Space + CustomMessage('ReadyDlVc') + NewLine;
  if MemoTasksInfo <> '' then S := S + NewLine + MemoTasksInfo + NewLine;
  Result := S;
end;

{ ------------------------------------------------------------------------------------------------ running steps }

{ A step is a small batch file run hidden and NOT waited on, so the wizard stays responsive: the loop below polls
  its exit file, its log and (for the per-user step) the status file written by `dictator.cli.installer`. }

function LastLogLine(const LogFile: String): String;
var
  Lines: TArrayOfString;
  I: Integer;
begin
  Result := '';
  if not LoadStringsFromLockedFile(LogFile, Lines) then exit;
  for I := GetArrayLength(Lines) - 1 downto 0 do
    if Trim(Lines[I]) <> '' then begin
      Result := Trim(Lines[I]);
      break;
    end;
  if Length(Result) > 110 then Result := Copy(Result, 1, 107) + '...';
end;

function StatusValue(const Lines: TArrayOfString; const Key: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to GetArrayLength(Lines) - 1 do
    if Pos(Key + '=', Lines[I]) = 1 then begin
      Result := Copy(Lines[I], Length(Key) + 2, MaxInt);
      exit;
    end;
end;

function StatusFailures(const Lines: TArrayOfString): String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to GetArrayLength(Lines) - 1 do
    if Pos('failed=', Lines[I]) = 1 then
      Result := Result + '- ' + Copy(Lines[I], 8, MaxInt) + #13#10;
end;

function RunStep(const Title, Body, StatusFile: String; AsUser: Boolean; FromPos, ToPos, ExpectSeconds: Integer;
  var Failures: String): Integer;
var
  Dir, Batch, ExitFile, LogFile, Detail, Line, Text: String;
  Script: TArrayOfString;
  Status: TArrayOfString;
  ResultCode, Pos1, Percent, Elapsed: Integer;
  Started, BeatTick: DWord;
  LastBeat: String;
  Stalled: Boolean;
  Raw: AnsiString;
  Launched: Boolean;
begin
  StepCounter := StepCounter + 1;
  Dir := WorkDir;
  Batch := StepFile(AsUser, '.cmd');
  ExitFile := Batch + '.exit';
  LogFile := StepFile(AsUser, '.log');
  if not AsUser then DeleteFile(ExitFile);     { the per-user step's names are new: nothing to delete there }
  { the body ends by writing its exit code to the exit file: > "%EXIT%" echo N }
  Text := Body;
  StringChangeEx(Text, '%EXIT%', ExitFile, True);
  StringChangeEx(Text, '%LOG%', LogFile, True);
  if AsUser then begin
    // the user's own process creates the log and exit files; Setup only reads them. It runs in the app folder,
    // which only Setup can write to, never in the users-writable folder it writes into.
    Log('Step ' + IntToStr(StepCounter) + ' (' + Title + '): ' + Text);
    Launched := ExecAsOriginalUser(ExpandConstant('{cmd}'), '/D /S /C "' + ChcpUtf8 + ' & ' + Text + '"',
      ExpandConstant('{app}'), SW_HIDE, ewNoWait, ResultCode);
  end else begin
    SetArrayLength(Script, 3);
    Script[0] := '@echo off';
    Script[1] := ChcpUtf8;
    Script[2] := Text;
    SaveStringsToUTF8FileWithoutBOM(Batch, Script, False);
    SaveStringToFile(LogFile, '', False);
    Log('Step ' + IntToStr(StepCounter) + ' (' + Title + '): ' + Batch);
    Launched := Exec(ExpandConstant('{cmd}'), '/D /C ' + Q(Batch), Dir, SW_HIDE, ewNoWait, ResultCode);
  end;
  if not Launched then begin
    Failures := Title + ': ' + SysErrorMessage(ResultCode);
    Result := -1;
    exit;
  end;
  Started := GetTickCount;
  BeatTick := Started;
  LastBeat := '';
  Stalled := False;
  ProgressPage.SetText(Title, CustomMessage('StepStarting'));
  while not FileExists(ExitFile) do begin
    Sleep(200);
    Elapsed := (GetTickCount - Started) div 1000;
    { a dead step never writes its exit file: the per-user step's status file beats every 3 s, the elevated
      steps (uv, installers) get a generous overall limit }
    if ((StatusFile <> '') and (GetTickCount - BeatTick > 180000)) or (Elapsed > 5400) then begin
      Stalled := True;
      break;
    end;
    Detail := '';
    Percent := -1;
    if (StatusFile <> '') and LoadStringsFromLockedFile(StatusFile, Status) then begin
      Line := StatusValue(Status, 'beat');
      if Line <> LastBeat then begin
        LastBeat := Line;
        BeatTick := GetTickCount;
      end;
      Line := StatusValue(Status, 'title');
      Detail := StatusValue(Status, 'detail');
      if Line <> '' then
        if Detail <> '' then Detail := Line + ': ' + Detail else Detail := Line;
      Percent := StrToIntDef(StatusValue(Status, 'percent'), -1);
    end;
    if Detail = '' then Detail := LastLogLine(LogFile);
    if Percent < 0 then
      { no percentage: creep towards 95 % over the expected duration }
      Percent := 95 * Elapsed div (Elapsed + ExpectSeconds);
    Pos1 := FromPos + (ToPos - FromPos) * Percent div 100;
    ProgressPage.SetText(Title + '  (' + FmtMessage(CustomMessage('StepElapsed'), [IntToStr(Elapsed div 60)]) + ')', Detail);
    ProgressPage.SetProgress(Pos1, 1000);
  end;
  Sleep(300);
  if LoadStringFromFile(ExitFile, Raw) then Result := StrToIntDef(Trim(String(Raw)), 1) else Result := 1;
  Failures := '';
  if (StatusFile <> '') and LoadStringsFromLockedFile(StatusFile, Status) then Failures := StatusFailures(Status);
  if Stalled then Failures := Failures + Title + ': stopped responding (' + LastLogLine(LogFile) + ')' + #13#10
  else if (Result <> 0) and (Failures = '') then Failures := Title + ': ' + LastLogLine(LogFile);
  Log(Format('Step %d finished with %d; log: %s', [StepCounter, Result, LogFile]));
  ProgressPage.SetProgress(ToPos, 1000);
end;

var
  DownloadTitle: String;
  DownloadFrom, DownloadTo: Integer;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  if ProgressMax > 0 then
    ProgressPage.SetProgress(DownloadFrom + Integer(Progress * (DownloadTo - DownloadFrom) div ProgressMax), 1000);
  ProgressPage.SetText(DownloadTitle, FmtMessage(CustomMessage('StepDownloading'), [FileName]) +
    Format('  %d / %d MB', [Integer(Progress div 1048576), Integer(ProgressMax div 1048576)]));
  Result := True;
end;

// Downloads a file into the temp folder, refusing it unless the SHA-256 matches (blank: checked another way).
function Fetch(const Title, Url, Name, Sha256: String; FromPos, ToPos: Integer): Boolean;
begin
  DownloadTitle := Title;
  DownloadFrom := FromPos;
  DownloadTo := ToPos;
  try
    DownloadTemporaryFile(Url, Name, Sha256, @OnDownloadProgress);
    Result := True;
  except
    Log(Name + ': ' + GetExceptionMessage);
    Warnings := Warnings + Name + ': ' + GetExceptionMessage + #13#10;
    Result := False;
  end;
end;

function VcRuntimeCurrent: Boolean;
var
  Installed, Major, Minor: Cardinal;
begin
  { Python wheels built with Visual Studio 2022 17.10+ need msvcp140.dll 14.40 or newer }
  Result := RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed)
    and (Installed = 1)
    and RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Major', Major)
    and RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Minor', Minor)
    and ((Major > 14) or ((Major = 14) and (Minor >= 40)));
end;

procedure InstallVcRuntime;
var
  Exe, Body, Failures: String;
  Code: Integer;
begin
  if VcRuntimeCurrent then exit;
  if not IsAdminInstallMode then begin
    Log(CustomMessage('VcSkipped'));
    exit;
  end;
  { no fixed hash (Microsoft updates this file in place): its Authenticode signature is checked below instead }
  if not Fetch(CustomMessage('StepVc'), '{#VcRedistUrl}', 'vc_redist.x64.exe', '', 0, 40) then begin
    Warnings := Warnings + FmtMessage(CustomMessage('VcFailed'), ['download']) + #13#10#13#10;
    exit;
  end;
  Exe := ExpandConstant('{tmp}\vc_redist.x64.exe');
  Body :=
    'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$s = Get-AuthenticodeSignature -LiteralPath ''' + Exe + '''; ' +
    'if ($s.Status -ne ''Valid'' -or $s.SignerCertificate.Subject -notlike ''*O=Microsoft Corporation*'') { Write-Output (''bad signature: '' + $s.Status); exit 7 }" >> "%LOG%" 2>&1' + #13#10 +
    'if errorlevel 1 goto fail' + #13#10 +
    Q(Exe) + ' /install /quiet /norestart >> "%LOG%" 2>&1' + #13#10 +
    'set RC=%ERRORLEVEL%' + #13#10 +
    'if "%RC%"=="3010" (> "%EXIT%" echo 3010& exit /b 0)' + #13#10 +
    'if "%RC%"=="1638" set RC=0' + #13#10 +
    '> "%EXIT%" echo %RC%' + #13#10 +
    'exit /b 0' + #13#10 +
    ':fail' + #13#10 +
    '> "%EXIT%" echo 7';
  Code := RunStep(CustomMessage('StepVc'), Body, '', False, 40, 60, 60, Failures);
  if Code = 3010 then NeedReboot := True
  else if Code <> 0 then
    Warnings := Warnings + FmtMessage(CustomMessage('VcFailed'), [IntToStr(Code)]) + #13#10#13#10;
end;

// uv and CPython: download (SHA-256 pinned) and unpack into the app's uv and python folders.
{ ------------------------------------------------------------------------------------------------ upgrades keep a way back
  An upgrade (also the in-app update) never leaves a half-replaced Dictator: uv and Python are moved aside (not
  deleted) before new ones are unpacked, the runtime is copied to runtime.old before uv changes it, and if the new
  runtime doesn't pass its import check everything is put back. On success the old copies are deleted. }

const
  ToolsVersion = 'uv {#UvVersion} python {#PyVersion}+{#PyBuild}';

function ToolsCurrent: Boolean;
var
  App: String;
  S: AnsiString;
begin
  App := ExpandConstant('{app}');
  Result := LoadStringFromFile(App + '\tools-version.txt', S) and (Trim(String(S)) = ToolsVersion) and
    FileExists(App + '\uv\uv.exe') and FileExists(App + '\python\python.exe');
end;

procedure MoveAside(const Dir: String);
begin
  if not DirExists(Dir) then exit;
  if DirExists(Dir + '.old') then
    DelTree(Dir, True, True, True)              { a retry: .old already holds the installed copy }
  else if not RenameFile(Dir, Dir + '.old') then
    DelTree(Dir, True, True, True);
end;

procedure RestoreOld(const Dir: String);
begin
  if not DirExists(Dir + '.old') then exit;
  DelTree(Dir, True, True, True);
  if RenameFile(Dir + '.old', Dir) then
    Log('Restored ' + Dir)
  else
    Log('Could not restore ' + Dir + ' from ' + Dir + '.old');
end;

procedure DropOld(const Dir: String);
begin
  if DirExists(Dir + '.old') then DelTree(Dir + '.old', True, True, True);
end;

function FetchTools: Boolean;
var
  App, Tmp: String;
begin
  Result := False;
  App := ExpandConstant('{app}');
  Tmp := ExpandConstant('{tmp}');
  if IsUpgrade and ToolsCurrent then begin
    Log('uv and Python are current (' + ToolsVersion + '): kept');
    Result := True;
    exit;
  end;
  if not Fetch(CustomMessage('StepRuntime'),
    'https://github.com/astral-sh/uv/releases/download/{#UvVersion}/uv-x86_64-pc-windows-msvc.zip',
    'uv-{#UvVersion}.zip', '{#UvSha256}', 60, 80) then exit;
  if not Fetch(CustomMessage('StepRuntime'), '{#PyUrl}', 'python-{#PyVersion}.tar.gz', '{#PySha256}', 80, 120) then exit;
  ProgressPage.SetText(CustomMessage('StepRuntime'), 'uv {#UvVersion}, Python {#PyVersion}');
  try
    if IsUpgrade then MoveAside(App + '\uv') else DelTree(App + '\uv', True, True, True);
    ExtractArchive(Tmp + '\uv-{#UvVersion}.zip', App + '\uv', '', True, nil);
    // .tar.gz -> .tar -> app\python (the archive's top folder is "python")
    ExtractArchive(Tmp + '\python-{#PyVersion}.tar.gz', Tmp + '\py', '', True, nil);
    if IsUpgrade then MoveAside(App + '\python') else DelTree(App + '\python', True, True, True);
    ExtractArchive(Tmp + '\py\python-{#PyVersion}.tar', App, '', True, nil);
    Result := FileExists(App + '\uv\uv.exe') and FileExists(App + '\python\python.exe');
    if not Result then Warnings := Warnings + 'uv/Python: unpacked files are missing' + #13#10;
  except
    Log(GetExceptionMessage);
    Warnings := Warnings + 'uv/Python: ' + GetExceptionMessage + #13#10;
  end;
end;

function InstallRuntime: Boolean;
var
  App, Tmp, Body, Backup, Extras, Failures, Before: String;
  Code: Integer;
begin
  App := ExpandConstant('{app}');
  Tmp := ExpandConstant('{tmp}');
  Backup := '';
  if IsUpgrade then begin
    { a .old copy is deleted when an upgrade succeeds: one left over means the last one never finished }
    RestoreOld(App + '\runtime');
    RestoreOld(App + '\python');
    RestoreOld(App + '\uv');
    Backup :=
      'if exist ' + Q(App + '\runtime.old') + ' goto backed' + #13#10 +
      'if not exist ' + Q(App + '\runtime\Scripts\python.exe') + ' goto backed' + #13#10 +
      'robocopy ' + Q(App + '\runtime') + ' ' + Q(App + '\runtime.old') +
        ' /MIR /MT:16 /R:1 /W:1 /NFL /NDL /NJH /NJS /NP >> "%LOG%" 2>&1' + #13#10 +
      'if errorlevel 8 goto fail' + #13#10 +
      ':backed' + #13#10;
  end;
  { the lock file and the wheel ship inside Setup; take them out before the normal file copy }
  ExtractTemporaryFile('pyproject.toml');
  ExtractTemporaryFile('uv.lock');
  ExtractTemporaryFile('README.md');
  ExtractTemporaryFile('{#WheelFile}');
  Extras := '--extra all';
  if WizardIsTaskSelected('gpu') then Extras := Extras + ' --extra cuda';
  Body := Backup +
    'set "UV=' + App + '\uv\uv.exe"' + #13#10 +
    'set "UV_SYSTEM_CERTS=1"' + #13#10 +
    'set "UV_NO_CONFIG=1"' + #13#10 +
    'set "UV_PYTHON_DOWNLOADS=never"' + #13#10 +
    'set "UV_CACHE_DIR=' + WorkDir + '\uv-cache"' + #13#10 +
    'set "UV_PROJECT_ENVIRONMENT=' + App + '\runtime"' + #13#10 +
    'set "UV_COMPILE_BYTECODE=1"' + #13#10 +
    'set "UV_LINK_MODE=copy"' + #13#10 +
    'set "VIRTUAL_ENV="' + #13#10 +
    'set "PYTHONUTF8=1"' + #13#10 +
    '"%UV%" --version >> "%LOG%" 2>&1 || goto fail' + #13#10 +
    Q(App + '\python\python.exe') + ' --version >> "%LOG%" 2>&1 || goto fail' + #13#10 +
    '"%UV%" sync --project ' + Q(Tmp) + ' --python ' + Q(App + '\python\python.exe') +
      ' --frozen --no-install-project ' + Extras + ' >> "%LOG%" 2>&1 || goto fail' + #13#10 +
    '"%UV%" pip install --python ' + Q(App + '\runtime\Scripts\python.exe') + ' --no-deps --reinstall ' +
      Q(Tmp + '\{#WheelFile}') + ' >> "%LOG%" 2>&1 || goto fail' + #13#10 +
    Q(App + '\runtime\Scripts\python.exe') + ' -c "import dictator.app.main, faster_whisper, telethon; print(''runtime ok'')" >> "%LOG%" 2>&1 || goto fail' + #13#10 +
    'rmdir /s /q "%UV_CACHE_DIR%" >nul 2>&1' + #13#10 +
    '> "%EXIT%" echo 0' + #13#10 +
    'exit /b 0' + #13#10 +
    ':fail' + #13#10 +
    '> "%EXIT%" echo 1';
  Before := Warnings;
  repeat
    Result := FetchTools;
    if Result then begin
      Code := RunStep(CustomMessage('StepRuntime'), Body, '', False, 120, 700, 240, Failures);
      Result := Code = 0;
    end;
  until Result or WizardSilent or
    (MsgBox(FmtMessage(CustomMessage('RuntimeFailed'), [WorkDir + '\step' + IntToStr(StepCounter) + '.log']),
      mbError, MB_RETRYCANCEL) <> IDRETRY);
  if Result then Warnings := Before;      { a failed attempt that a retry fixed is not worth a warning }
end;

procedure InstallDockerDesktop;
var
  Body, Failures: String;
  Code: Integer;
begin
  if not (DockerMode and WizardIsTaskSelected('dockerdesktop') and DockerMissing) then exit;
  Body :=
    'where winget >nul 2>&1 || (> "%EXIT%" echo 9& exit /b 0)' + #13#10 +
    'winget install --exact --id Docker.DockerDesktop --source winget --silent --accept-package-agreements --accept-source-agreements --disable-interactivity >> "%LOG%" 2>&1' + #13#10 +
    '> "%EXIT%" echo %ERRORLEVEL%';
  Code := RunStep(CustomMessage('StepDocker'), Body, '', False, 700, 750, 300, Failures);
  if Code = 0 then NeedReboot := True
  else Warnings := Warnings + FmtMessage(CustomMessage('DockerFailed'), [IntToStr(Code)]) + #13#10#13#10;
end;

procedure RunUserSteps;
var
  Py, Status, Body, Configure, FetchCmd, Mode, Failures: String;
  Code: Integer;
begin
  if ParamOn('NOUSERSTEPS', False) then exit;
  { -P: the working folder is not put in front of sys.path (python -m would put it there) }
  Py := Q(ExpandConstant('{app}\runtime\Scripts\python.exe')) + ' -P -m dictator.cli.installer' + HomeArg;
  Status := UserWorkDir + '\user-status-' + UserRunTag + '.txt';     { a new name: nothing stale to delete }
  FetchCmd := Py + ' fetch --status ' + Q(Status);
  if IsUpgrade then
    Configure := ''
  else begin
    if DockerMode then Mode := 'docker' else Mode := 'native';
    Configure := Py + ' configure --language ' + ActiveLanguage + ' --mode ' + Mode +
      ' --microphone ' + OnOff(MicAllowed) + ' --dictation ' + OnOff(MicAllowed) +
      ' --launch-at-login ' + OnOff(PermList.Checked[ItemAutostart]) +
      ' --keep-awake ' + OnOff(PermList.Checked[ItemAwake]);
    if SelectedProvider <> '' then begin
      Configure := Configure + ' --provider ' + SelectedProvider;
      if SelectedOllamaModel <> '' then Configure := Configure + ' --model ' + SelectedOllamaModel;
    end;
    if SelectedWhisper <> 'none' then Configure := Configure + ' --whisper ' + SelectedWhisper;
    FetchCmd := FetchCmd + ' --whisper ' + SelectedWhisper + ' --cuda ' + OnOff(WizardIsTaskSelected('gpu'));
    if SelectedOllamaModel <> '' then FetchCmd := FetchCmd + ' --ollama-model ' + SelectedOllamaModel;
  end;
  if WizardIsTaskSelected('agent') then FetchCmd := FetchCmd + ' --agent';
  if WizardIsTaskSelected('memory') then FetchCmd := FetchCmd + ' --memory';
  { one command line, no batch file: Setup (elevated) writes nothing into the folder the user can write to }
  Body := 'set "PYTHONUTF8=1" & set "PYTHONIOENCODING=utf-8" & ';
  if Configure <> '' then
    Body := Body + Configure + ' >> "%LOG%" 2>&1 & ';
  Body := Body + FetchCmd + ' >> "%LOG%" 2>&1 && (> "%EXIT%" echo 0) || (> "%EXIT%" echo 1)';
  Code := RunStep(CustomMessage('StepUser'), Body, Status, True, 750, 1000, 600, Failures);
  if Code <> 0 then begin
    Failures := FmtMessage(CustomMessage('UserStepsFailed'), [Failures, StepFile(True, '.log')]);
    Warnings := Warnings + Failures + #13#10;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  App: String;
begin
  if CurStep = ssInstall then begin
    { Python and the libraries first, before any file is copied: if they can't be installed, Setup stops here and
      leaves nothing behind instead of a Dictator that can't start }
    ProgressPage.Show;
    try
      ProgressPage.SetProgress(0, 1000);
      InstallVcRuntime;
      RuntimeOk := InstallRuntime;
    finally
      ProgressPage.Hide;
    end;
    App := ExpandConstant('{app}');
    if not RuntimeOk then begin
      Log('Python runtime failed: ' + Warnings);
      if IsUpgrade then begin
        { put the installed version back as it was: it keeps working, and an update started by the app
          starts it again (DeinitializeSetup) }
        RestoreOld(App + '\runtime');
        RestoreOld(App + '\python');
        RestoreOld(App + '\uv');
      end else begin
        DelTree(App + '\runtime', True, True, True);
        DelTree(App + '\python', True, True, True);
        DelTree(App + '\uv', True, True, True);
      end;
      Abort;
    end;
    DropOld(App + '\runtime');
    DropOld(App + '\python');
    DropOld(App + '\uv');
    SaveStringToFile(App + '\tools-version.txt', ToolsVersion, False);
  end;
  if CurStep = ssPostInstall then begin
    if WizardIsTaskSelected('path') then EnvPath(ExpandConstant('{app}\bin'), True);
    { a custom data folder (/DATADIR=) must also be the one Uninstall cleans, never the default one }
    if ExpandConstant('{param:DATADIR|}') <> '' then
      SaveStringToFile(ExpandConstant('{app}\datadir.txt'), ExpandConstant('{param:DATADIR|}'), False);
    ProgressPage.Show;
    try
      ProgressPage.SetProgress(700, 1000);
      InstallDockerDesktop;
      RunUserSteps;
    finally
      ProgressPage.Hide;
    end;
    if (Warnings <> '') and not WizardSilent then
      MsgBox(Warnings, mbInformation, MB_OK);
    if Warnings <> '' then Log(Warnings);
  end;
end;

function NeedRestart: Boolean;
begin
  Result := NeedReboot;
end;

{ ------------------------------------------------------------------------------------------------ uninstall }

function InitializeUninstall: Boolean;
begin
  Result := True;
  if UninstallSilent then
    RemoveData := ParamOn('REMOVEDATA', False)
  else
    RemoveData := MsgBox(CustomMessage('AskRemoveData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Py, Params: String;
  DataDir: AnsiString;
  Code: Integer;
begin
  if CurUninstallStep = usUninstall then begin
    { before the files go: undo what belongs to the user (login item; with consent, the data) }
    Py := ExpandConstant('{app}\runtime\Scripts\python.exe');
    if FileExists(Py) then begin
      Params := '-P -m dictator.cli.installer';
      if LoadStringFromFile(ExpandConstant('{app}\datadir.txt'), DataDir) and (Trim(String(DataDir)) <> '') then
        Params := Params + ' --home ' + Q(Trim(String(DataDir)));
      Params := Params + ' uninstall';
      if RemoveData then Params := Params + ' --remove-data';
      Exec(Py, Params, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
    end;
  end;
  if CurUninstallStep = usPostUninstall then
    EnvPath(ExpandConstant('{app}\bin'), False);
end;
