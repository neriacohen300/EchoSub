; Saved with a byte order mark, or Inno Setup may misread the Hebrew. Installs EchoSub for the current user, without administrator rights. build.py fills build\app and runs this.
#ifndef Version
  #error Run build.py instead
#endif

[Setup]
AppId=EchoSub
AppName=EchoSub
AppVersion={#Version}
AppPublisher=neriacohen300
AppPublisherURL=https://github.com/neriacohen300/EchoSub
VersionInfoVersion={#Version}
DefaultDirName={autopf}\EchoSub
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
ShowLanguageDialog=no
DisableDirPage=auto
SetupIconFile=src\echosub\gui\echosub.ico
UninstallDisplayIcon={app}\src\echosub\gui\echosub.ico
UninstallDisplayName=EchoSub
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
; The same name as APP_ID in app.py
AppMutex=EchoSub
WizardStyle=modern dynamic
SourceDir=..\build\app
OutputDir=..\..\dist
OutputBaseFilename=EchoSub-{#Version}-setup
#ifdef Fast
Compression=lzma2/fast
#else
Compression=lzma2/max
SolidCompression=yes
#endif

; Setup takes the language of Windows; other languages get English
[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "he"; MessagesFile: "compiler:Languages\Hebrew.isl"

[CustomMessages]
en.About=Subtitles for whatever plays on this PC
he.About=כתוביות לכל מה שמושמע במחשב הזה
en.AlsoData=Also delete the downloaded speech models, your settings and the logs?%n%nChoose No if you want to install EchoSub again later. Transcripts you saved are never deleted.
he.AlsoData=למחוק גם את מודלי הדיבור שהורדו, את ההגדרות ואת היומנים?%n%nבחרו "לא" אם תרצו להתקין את EchoSub שוב בעתיד. תמלילים ששמרתם לא נמחקים אף פעם.

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Files of the version before that this one no longer has
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\src"

[UninstallDelete]
; Also what Python may have written there itself
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\src"

[Files]
Source: "*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\EchoSub"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\EchoSub.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\src\echosub\gui\echosub.ico"; AppUserModelID: "EchoSub"; Comment: "{cm:About}"
Name: "{autodesktop}\EchoSub"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\EchoSub.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\src\echosub\gui\echosub.ico"; AppUserModelID: "EchoSub"; Tasks: desktopicon

; "Start EchoSub with the computer" in EchoSub's settings writes this; desktop.py
[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "EchoSub"; Flags: dontcreatekey uninsdeletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"; ValueType: none; ValueName: "EchoSub"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\EchoSub.pyw"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,EchoSub}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\EchoSub.pyw"""; WorkingDir: "{app}"; Flags: nowait; Check: IsUpdate

[Code]
function OpenProcess(Access: DWORD; Inherit: BOOL; Pid: DWORD): THandle; external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: DWORD): DWORD; external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL; external 'CloseHandle@kernel32.dll stdcall';

{ EchoSub updates itself: updates.py starts this with /UPDATE=its process number, then ends }
function IsUpdate: Boolean;
begin
  Result := StrToIntDef(ExpandConstant('{param:UPDATE|0}'), 0) > 0;
end;

function InitializeSetup: Boolean;
var
  Handle: THandle;
begin
  Result := True;
  if not IsUpdate then Exit;
  Handle := OpenProcess($100000, False, StrToIntDef(ExpandConstant('{param:UPDATE|0}'), 0));
  if Handle = 0 then Exit;  { it has already ended }
  WaitForSingleObject(Handle, 60000);
  CloseHandle(Handle);
end;

{ Where app.py and config keep things; the same variables move them in tests }
function DataFolder: String;
begin
  Result := GetEnv('ECHOSUB_DATA');
  if Result = '' then Result := ExpandConstant('{localappdata}\EchoSub');
end;

function SettingsFile: String;
begin
  Result := GetEnv('ECHOSUB_CONFIG');
  if Result = '' then Result := ExpandConstant('{userappdata}\EchoSub\config.json');
end;

{ Speech models take gigabytes, so removing EchoSub offers to remove them too. Silently, only with /REMOVEDATA=yes. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Remove: Boolean;
begin
  if Step = usPostUninstall then DelTree(DataFolder + '\updates', True, True, True);
  if (Step <> usPostUninstall) or not (DirExists(DataFolder) or FileExists(SettingsFile)) then Exit;
  if UninstallSilent then
    Remove := ExpandConstant('{param:REMOVEDATA|no}') = 'yes'
  else
    Remove := MsgBox(CustomMessage('AlsoData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if not Remove then Exit;
  DelTree(DataFolder + '\models', True, True, True);
  DelTree(DataFolder + '\logs', True, True, True);
  DeleteFile(DataFolder + '\running.lock');
  DeleteFile(DataFolder + '\volumes.json');
  RemoveDir(DataFolder);
  DeleteFile(SettingsFile);
  RemoveDir(ExtractFileDir(SettingsFile));
end;
