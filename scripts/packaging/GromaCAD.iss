; GromaCAD Setup for Windows (Inno Setup 6). Built by .github/workflows/windows-build.yml:
;
;   iscc /DBuild=v0.30-dev /DAppDir=<unpacked app zip> /DRuntimeId=fc-... /DRuntimeSha256=<sha of the runtime zip>
;        /DRuntimeUrl=<https url of GromaCAD-runtime-<id>.zip> /DOutDir=<folder> scripts\packaging\GromaCAD.iss
;
; A small Setup: it carries the program files and downloads the trimmed FreeCAD engine (the runtime zip of the
; release) only when the user picks that option and it isn't installed already. Per user, no admin rights:
; %LOCALAPPDATA%\GromaCAD, the same folder as the older zip installs, so it installs over them and keeps
; documents, exports and settings. Pages: folder (new installs only), options, install, finish. Options: desktop
; shortcut, .groma file type, launch at the end, and, only when the computer has a FreeCAD of its own, whether to
; use that one instead of downloading GromaCAD's. No licence page: the GPL doesn't need accepting to run a program.
; Command line: /RUNTIMEZIP=<path> installs the engine from a local runtime zip instead of downloading it (tests,
; offline installs); Inno's usual /SILENT, /VERYSILENT, /DIR=, /TASKS= work too.
; setup.json in the install folder tells Groma.vbs that Setup made the shortcuts (it then leaves them alone) and the
; updater whether to keep a FreeCAD runtime ("engine": "bundled" | "system").

#ifndef Build
  #error Pass /DBuild=<build id>
#endif
; v0.30-dev is shown as "0.30 Experimental"
#define AppVer StringChange(Copy(Build, 2, 100), "-dev", " Experimental")
#ifndef OutDir
  #define OutDir "."
#endif

[Setup]
AppId={{B206924F-442E-4025-8A8D-A02F2C4CB829}
AppName=GromaCAD
AppVersion={#AppVer}
AppVerName=GromaCAD {#AppVer}
AppPublisher=GromaCAD
AppPublisherURL=https://github.com/AvivShochat/GromaCAD
AppSupportURL=https://github.com/AvivShochat/GromaCAD/issues
AppUpdatesURL=https://github.com/AvivShochat/GromaCAD/releases
DefaultDirName={localappdata}\GromaCAD
DefaultGroupName=GromaCAD
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
SetupIconFile={#SourcePath}\..\..\ui\groma.ico
UninstallDisplayIcon={app}\ui\groma.ico
UninstallDisplayName=GromaCAD
OutputDir={#OutDir}
OutputBaseFilename=GromaCAD-Setup-{#Build}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no

[Messages]
WelcomeLabel2=This will install GromaCAD {#AppVer}, a free parametric CAD app, on your computer.%n%nIt installs for you only and needs no administrator rights. Your designs are kept when you update or uninstall.
SelectTasksLabel2=Click Install to start. Setup also downloads the FreeCAD geometry engine that GromaCAD builds models with (about 140 MB), unless it is already here.

[Tasks]
Name: "enginedl"; Description: "Download GromaCAD's own copy (about 140 MB, recommended)"; GroupDescription: "FreeCAD geometry engine:"; Flags: exclusive; Check: HasSystemFreeCAD
Name: "enginesys"; Description: "Use the FreeCAD 1.1 already installed on this computer"; GroupDescription: "FreeCAD geometry engine:"; Flags: exclusive unchecked; Check: HasSystemFreeCAD
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "fileassoc"; Description: "Open .groma project files with GromaCAD"; GroupDescription: "File types:"

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
Name: "{app}\documents"
Name: "{app}\exports"

[InstallDelete]
; shortcuts the zip installs' launcher made; Setup's own shortcuts replace them
Type: files; Name: "{userdesktop}\Groma.lnk"
Type: files; Name: "{userprograms}\Groma.lnk"
Type: files; Name: "{userprograms}\GromaCAD Server.lnk"
; program folders are replaced whole, so files a newer version dropped go away (documents stay)
Type: filesandordirs; Name: "{app}\engine"
Type: filesandordirs; Name: "{app}\ui"
Type: filesandordirs; Name: "{app}\plugins"
Type: filesandordirs; Name: "{app}\mcp"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\licenses"

[Icons]
Name: "{group}\GromaCAD"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\Groma.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\ui\groma.ico"; Comment: "GromaCAD"
Name: "{group}\GromaCAD Server"; Filename: "{app}\scripts\server.bat"; WorkingDir: "{app}"; IconFilename: "{app}\ui\groma.ico"; Comment: "Use GromaCAD from other computers on your network"
Name: "{userdesktop}\GromaCAD"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\Groma.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\ui\groma.ico"; Comment: "GromaCAD"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\.groma"; ValueType: string; ValueName: ""; ValueData: "GromaCAD.Project"; Flags: uninsdeletevalue; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\.groma"; ValueType: string; ValueName: "Content Type"; ValueData: "application/vnd.gromacad.project+zip"; Flags: uninsdeletevalue; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\.groma\OpenWithProgids"; ValueType: string; ValueName: "GromaCAD.Project"; ValueData: ""; Flags: uninsdeletevalue; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\GromaCAD.Project"; ValueType: string; ValueName: ""; ValueData: "GromaCAD project"; Flags: uninsdeletekey; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\GromaCAD.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\ui\groma.ico,0"; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\GromaCAD.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{sys}\wscript.exe"" ""{app}\Groma.vbs"" ""%1"""; Tasks: fileassoc

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\Groma.vbs"""; WorkingDir: "{app}"; Description: "Launch GromaCAD"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-Process -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{app}\freecad\*' } | Stop-Process -Force"""; Flags: runhidden; RunOnceId: "StopEngine"

[UninstallDelete]
; the downloaded engine and files GromaCAD writes next to its program; documents and exports stay
Type: filesandordirs; Name: "{app}\freecad"
Type: filesandordirs; Name: "{app}\freecad.new"
Type: filesandordirs; Name: "{app}\freecad.old"
Type: filesandordirs; Name: "{app}\engine"
Type: filesandordirs; Name: "{app}\ui"
Type: filesandordirs; Name: "{app}\plugins"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\mcp"
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\*.log"
Type: files; Name: "{app}\setup.json"
Type: files; Name: "{app}\version.json"
Type: files; Name: "{app}\update.json"

[Code]
const
  RuntimeId = '{#RuntimeId}';
  RuntimeUrl = '{#RuntimeUrl}';
  RuntimeSha256 = '{#RuntimeSha256}';

var
  DownloadPage: TDownloadWizardPage;
  EngineDone: Boolean;

function SystemFreeCADDir(): String;
var
  Cands: array of String;
  I: Integer;
begin
  Result := '';
  SetArrayLength(Cands, 6);
  Cands[0] := ExpandConstant('{commonpf64}\FreeCAD 1.1');
  Cands[1] := ExpandConstant('{commonpf64}\FreeCAD 26.3');
  Cands[2] := ExpandConstant('{localappdata}\Programs\FreeCAD 1.1');
  Cands[3] := ExpandConstant('{localappdata}\Programs\FreeCAD 26.3');
  Cands[4] := GetEnv('FREECAD_DIR');
  Cands[5] := ExpandConstant('{commonpf64}\FreeCAD 1.0');
  for I := 0 to GetArrayLength(Cands) - 1 do
    if (Cands[I] <> '') and FileExists(Cands[I] + '\bin\python.exe') then begin
      Result := Cands[I];
      Exit;
    end;
end;

function HasSystemFreeCAD(): Boolean;
begin
  Result := SystemFreeCADDir() <> '';
end;

function LocalRuntimeZip(): String;
begin
  Result := ExpandConstant('{param:RUNTIMEZIP|}');
end;

function RuntimeInstalled(): Boolean;
var
  Id: AnsiString;
begin
  Result := FileExists(ExpandConstant('{app}\freecad\bin\python.exe')) and
    LoadStringFromFile(ExpandConstant('{app}\freecad\runtime-id.txt'), Id) and (Trim(String(Id)) = RuntimeId);
end;

// the download is the default: without a FreeCAD on the computer there is no choice to show
function NeedRuntime(): Boolean;
begin
  Result := not WizardIsTaskSelected('enginesys') and not RuntimeInstalled();
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage('Downloading the FreeCAD engine',
    'GromaCAD builds its models with a trimmed copy of FreeCAD 1.1.', @OnDownloadProgress);
end;

// Returns '' or what went wrong; Setup shows it and Back leads to the options to try again.
function DownloadRuntime(): String;
begin
  Result := '';
  DownloadPage.Clear;
  DownloadPage.Add(RuntimeUrl, 'GromaCAD-runtime.zip', RuntimeSha256);
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
    except
      if DownloadPage.AbortedByUser then
        Result := 'The download was stopped. Go back and click Install to try again.'
      else
        Result := 'The FreeCAD engine could not be downloaded:' + #13#10 + GetExceptionMessage + #13#10#13#10 +
          'Check the internet connection, then go back and click Install to try again.';
    end;
  finally
    DownloadPage.Hide;
  end;
end;

// PowerShell that lists this copy's processes: those of its own FreeCAD, and its engine run by the computer's FreeCAD.
// A copy in another folder is left alone; Groma.vbs asks about that one when it starts.
function OurProcesses(): String;
var
  App: String;
begin
  App := ExpandConstant('{app}');
  Result := 'Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -like ''' + App +
    '\freecad\*'' -or ($_.Name -like ''python*'' -and $_.CommandLine -like ''*' + App + '\engine\*'') }';
end;

function EngineRunning(): Boolean;
var
  Code: Integer;
begin
  Result := Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -Command "if (' + OurProcesses() + ') { exit 3 } else { exit 0 }"',
    '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 3);
end;

procedure StopEngine();
var
  Code: Integer;
begin
  Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -Command "' + OurProcesses() +
    ' | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Seconds 1"',
    '', SW_HIDE, ewWaitUntilTerminated, Code);
  // stopped on purpose: without this the next engine finds the mark of a running one and reports a crash (engine/logs.py)
  DelTree(ExpandConstant('{app}\logs\engine-*.running'), False, True, False);
  if FileExists(ExpandConstant('{app}\logs\engine.log')) then
    SaveStringToFile(ExpandConstant('{app}\logs\engine.log'), '==== STOP engine: closed by GromaCAD Setup' + #13#10, True);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  // the download comes first, so a failed one leaves the running copy alone
  if NeedRuntime() and (LocalRuntimeZip() = '') then
    Result := DownloadRuntime();
  if Result <> '' then
    Exit;
  if EngineRunning() then begin
    if SuppressibleMsgBox('GromaCAD is running. Setup will stop it while it installs. Your designs are saved automatically, and a window ' +
        'that is open can stay open: it continues in the new version.',
        mbConfirmation, MB_OKCANCEL, IDOK) = IDOK then
      StopEngine()
    else
      Result := 'Close GromaCAD, then run Setup again.';
  end;
end;

function JsonBool(B: Boolean): String;
begin
  if B then Result := 'true' else Result := 'false';
end;

procedure InstallRuntime();
var
  Zip, App, Tar: String;
  Code: Integer;
begin
  App := ExpandConstant('{app}');
  Zip := LocalRuntimeZip();
  if Zip = '' then
    Zip := ExpandConstant('{tmp}\GromaCAD-runtime.zip');
  if not FileExists(Zip) then
    RaiseException('The FreeCAD engine archive is missing: ' + Zip);
  WizardForm.StatusLabel.Caption := 'Unpacking the FreeCAD engine...';
  if DirExists(App + '\freecad') and not DelTree(App + '\freecad', True, True, True) then
    RaiseException('The old FreeCAD engine in ' + App + '\freecad could not be removed. Close GromaCAD and try again.');
  Tar := ExpandConstant('{sys}\tar.exe');
  if FileExists(Tar) then
    Exec(Tar, '-xf "' + Zip + '" -C "' + App + '"', App, SW_HIDE, ewWaitUntilTerminated, Code)
  else
    Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath ''' + Zip +
      ''' -DestinationPath ''' + App + ''' -Force"', App, SW_HIDE, ewWaitUntilTerminated, Code);
  if not FileExists(App + '\freecad\bin\python.exe') then
    RaiseException('Unpacking the FreeCAD engine failed (code ' + IntToStr(Code) + ').');
  SaveStringToFile(App + '\freecad\runtime-id.txt', RuntimeId, False);
end;

// A copy in another folder that is still running (an AI app can keep it alive without a window) would answer instead of
// this one: Groma.vbs asks, closes it and brings its designs along. A silent Setup can't ask, so it leaves it.
procedure SwitchFromOtherCopy();
var
  Code: Integer;
begin
  if WizardSilent and (GetEnv('GROMA_SWITCH') <> '1') then
    Exit;
  WizardForm.StatusLabel.Caption := 'Looking for another running copy of GromaCAD...';
  Exec(ExpandConstant('{sys}\wscript.exe'), '"' + ExpandConstant('{app}\Groma.vbs') + '" /switch', ExpandConstant('{app}'),
    SW_SHOWNORMAL, ewWaitUntilTerminated, Code);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Engine: String;
begin
  if CurStep = ssPostInstall then begin
    if NeedRuntime() then
      InstallRuntime();
    if WizardIsTaskSelected('enginesys') then
      Engine := 'system'
    else
      Engine := 'bundled';
    SaveStringToFile(ExpandConstant('{app}\setup.json'),
      '{"setup": "{#Build}", "engine": "' + Engine + '", "desktop": ' + JsonBool(WizardIsTaskSelected('desktopicon')) +
      ', "file_type": ' + JsonBool(WizardIsTaskSelected('fileassoc')) + '}', False);
    SwitchFromOtherCopy();
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := True;
end;
