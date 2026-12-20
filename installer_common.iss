; 싹싹김치 설치본 공용 조각 (Inno Setup 6 / ISPP).
; 두 저장소에 같은 사본이 있습니다. 고치면 함께 고쳐야 합니다.
; 사본 버전: 2 (앱 안 업데이트: 앱 종료 기다리기 · 옛 파일 정리 · 완료 표시 · 앱 다시 켜기)
; 이 파일을 쓰는 installer.iss 에서 다음을 먼저 정의한다.
;   MyAppId, MyAppName, MyDirName, MyOutputBaseFilename, MyAppUserModelID, MySettingsDirName,
;   MyAppVersion, MyAppExeName, MyRepoURL, MyDataName, MyDistDir(dist 아래 앱 폴더 이름), MyAppMutex(앱의 단일 실행 잠금 이름, 'Local\...')
; 시험 빌드는 /DTestBuild=1, 서명 빌드는 /DSigned=1 과 /Sssak=<서명 명령> 을 넘긴다.
; ※ 한글이 깨지지 않도록 이 파일은 UTF-8(BOM)으로 저장한다.

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher=싹싹김치
AppPublisherURL=https://www.ssakkimchi.com
AppSupportURL={#MyRepoURL}/issues
AppUpdatesURL={#MyRepoURL}/releases/latest
VersionInfoCompany=싹싹김치
VersionInfoDescription={#MyAppName} 설치
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
VersionInfoTextVersion={#MyAppVersion}
VersionInfoCopyright=Copyright 2026 싹싹김치
; 관리자 권한 없이 사용자 폴더(%LOCALAPPDATA%\Programs)에 설치한다.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#MyDirName}
DisableProgramGroupPage=yes
LicenseFile=LICENSE
OutputDir=dist
OutputBaseFilename={#MyOutputBaseFilename}
SetupIconFile=assets\brand\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#ifdef Signed
; ISCC 에 /Sssak=<서명 명령> 으로 넘긴 서명 도구로 설치 파일과 제거기를 서명한다.
SignTool=ssak
SignedUninstaller=yes
#endif

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

; keep-list.txt는 빌드 결과 점검용이다. 이전 파일의 소유권을 증명하지 않는다.
#if !FileExists("dist\" + MyDistDir + "\keep-list.txt")
  #error dist\{#MyDistDir}\keep-list.txt 가 없습니다. make_keep_list.py 를 먼저 돌리세요.
#endif

[UninstallDelete]
Type: files; Name: "{app}\install-complete.txt"

; 시험용 설치 파일(TestHarness)은 바로 가기·자동 실행을 만들지 않는다.
#ifndef TestHarness
[Tasks]
Name: "desktopicon"; Description: "바탕 화면에 바로 가기 만들기"; GroupDescription: "추가 아이콘:"

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{#MyAppName} 지금 실행"; Flags: nowait postinstall skipifsilent
#endif

[Code]
// 앱 안 업데이트로 떠 있는 설치 프로그램은 앱이 아직 끝나지 않았을 수 있다(앱은 설치 프로그램이 뜬 것을 확인한 뒤에 끝난다).
// 앱이 끝나기를 최대 60초 기다린 뒤 시작한다. 직접 설치할 때(/RELAUNCH 없음)는 기다리지 않는다.
function InitializeSetup(): Boolean;
var
  Waited: Integer;
begin
  Result := True;
  if ExpandConstant('{param:RELAUNCH|}') <> '' then
  begin
    Waited := 0;
    while CheckForMutexes('{#MyAppMutex}') and (Waited < 60000) do
    begin
      Sleep(250);
      Waited := Waited + 250;
    end;
  end;
end;

// 앱 안 업데이트일 때만(/RELAUNCH 가 있을 때) 앱을 다시 켠다. 반드시 완료 표시를 쓴 뒤에 부른다.
// Inno 는 [Run] 을 ssPostInstall 보다 먼저 하므로 [Run] 으로는 이 순서를 지킬 수 없다.
procedure RelaunchApp();
var
  Mode, Args: String;
  ResultCode: Integer;
begin
  Mode := ExpandConstant('{param:RELAUNCH|}');
  if (Mode <> 'normal') and (Mode <> 'minimized') then
    Exit;
  Args := '';
  if Mode = 'minimized' then
    Args := '--minimized';
  Log('RelaunchApp: starting the app (mode ' + Mode + ')');
  Exec(ExpandConstant('{app}\{#MyAppExeName}'), Args, '', SW_SHOWNORMAL, ewNoWait, ResultCode);
end;

// 과거 저장 위치와 사용자 파일을 구분할 신뢰 가능한 이전 해시 목록이 없어 잔여 파일을 보존한다.
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    DeleteFile(ExpandConstant('{app}\install-complete.txt'));
    Exit;
  end;
  if CurStep <> ssPostInstall then
    Exit;
  SaveStringToFile(ExpandConstant('{app}\install-complete.txt'), '{#MyAppVersion}', False);
  Log('InstallMarker: install-complete.txt written ({#MyAppVersion})');
  RelaunchApp();
end;

// 설치 폴더의 그 실행 파일 하나가 실행 중일 때만 정상 종료(창 닫기)를 요청한다.
// 경로는 명령 문자열에 이어 붙이지 않고 작업 폴더(WorkingDir)로 넘긴다.
// 강제 종료하지 않으며, 닫히지 않으면 안내하고 설치를 멈춘다.
function RunCloseScript(const AppDir: String; var ResultCode: Integer): Boolean;
var
  PsExe, Params, Script: String;
begin
  PsExe := ExpandConstant('{win}\Sysnative\WindowsPowerShell\v1.0\powershell.exe');
  if (not IsWin64) or (not FileExists(PsExe)) then
    PsExe := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  if not FileExists(PsExe) then
  begin
    ResultCode := -1;
    Result := False;
    Exit;
  end;
  Script := '$dir = $PWD.ProviderPath; ' +
    '$exe = [IO.Path]::GetFullPath((Join-Path $dir ''{#MyAppExeName}'')); ' +
    '$name = [IO.Path]::GetFileNameWithoutExtension(''{#MyAppExeName}''); ' +
    '$procs = @(Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object { try { $_.Path -and [string]::Equals([IO.Path]::GetFullPath($_.Path), $exe, [StringComparison]::OrdinalIgnoreCase) } catch { $false } }); ' +
    'if ($procs.Count -eq 0) { exit 0 }; ' +
    'foreach ($p in $procs) { $null = $p.CloseMainWindow() }; ' +
    'foreach ($p in $procs) { if (-not $p.WaitForExit(20000)) { exit 2 } }; ' +
    'exit 0';
  Params := '-NoProfile -NonInteractive -WindowStyle Hidden -Command "' + Script + '"';
  Result := Exec(PsExe, Params, AppDir, SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function NormalizedDir(const Dir: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Trim(Dir));
end;

function IsSystemDir(const Dir: String): Boolean;
var
  D: String;
begin
  D := NormalizedDir(Dir);
  Result := (D = '') or (Length(D) <= 3)
    or PathSame(D, NormalizedDir(ExpandConstant('{win}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{sys}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{syswow64}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{autopf}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{localappdata}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{commonappdata}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{userdocs}')))
    or PathSame(D, NormalizedDir(ExpandConstant('{userdesktop}')));
end;

function DirHasEntries(const Dir: String): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Dir) + '*', FindRec) then
  begin
    repeat
      if (FindRec.Name <> '.') and (FindRec.Name <> '..') then
        Result := True;
    until Result or (not FindNext(FindRec));
    FindClose(FindRec);
  end;
end;

// Inno Setup 은 [Setup] AppId 의 상수({...})를 확장해 "<확장된 AppId>_is1" 이름으로 제거 정보를 등록한다.
// 조회 키도 같은 규칙(ExpandConstant)으로 여기서 한 번만 만들어 등록 키와 어긋나지 않게 한다.
function UninstallRegistryKey: String;
begin
  Result := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + ExpandConstant('{#MyAppId}_is1');
end;

// 이 앱 ID 로 설치된 폴더인지 레지스트리의 제거 정보로 확인한다.
function InstalledByUs(const Dir: String): Boolean;
var
  Key, Value: String;
begin
  Result := False;
  Key := UninstallRegistryKey;
  if RegQueryStringValue(HKEY_CURRENT_USER, Key, 'InstallLocation', Value) then
    Result := (Value <> '') and PathSame(NormalizedDir(Value), NormalizedDir(Dir));
  if (not Result) and RegQueryStringValue(HKEY_CURRENT_USER, Key, 'UninstallString', Value) then
    Result := (Value <> '') and PathSame(NormalizedDir(ExtractFileDir(RemoveQuotes(Value))), NormalizedDir(Dir));
end;

// 설치 폴더가 비어 있거나 이 앱이 먼저 설치한 폴더일 때만 허용한다.
// 다른 파일이 있는 폴더에는 설치하지 않으므로 사용자 파일을 덮어쓰거나 제거 때 지우지 않는다.
function CheckInstallDir(const Dir: String): String;
begin
  Result := '';
  if IsSystemDir(Dir) then
  begin
    Result := '이 폴더에는 설치할 수 없습니다. 새 폴더를 선택해 주세요.';
    Exit;
  end;
  if DirExists(Dir) and DirHasEntries(Dir) and (not InstalledByUs(Dir)) then
    Result := '선택한 폴더에 다른 파일이 있습니다. 기존 파일을 덮어쓰지 않도록 새 폴더를 선택해 주세요.';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Problem: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    Problem := CheckInstallDir(WizardForm.DirEdit.Text);
    if Problem <> '' then
    begin
      MsgBox(Problem, mbError, MB_OK);
      Result := False;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  AppDir, Problem: String;
  ResultCode: Integer;
  Launched: Boolean;
begin
  Result := '';
  AppDir := ExpandConstant('{app}');
  Problem := CheckInstallDir(AppDir);
  if Problem <> '' then
  begin
    Result := Problem;
    Exit;
  end;
  if not FileExists(AddBackslash(AppDir) + '{#MyAppExeName}') then
    Exit;
  Launched := RunCloseScript(AppDir, ResultCode);
  if Launched and (ResultCode = 0) then
    Exit;
  if Launched and (ResultCode = 2) then
    Result := '{#MyAppName}가 실행 중입니다. 앱을 닫은 뒤 다시 설치해 주세요.'
  else
    Result := '실행 중인 {#MyAppName}를 확인하지 못했습니다. 앱을 닫은 뒤 다시 설치해 주세요.';
end;

// 설정 폴더에도 사용자가 저장한 영상이 있을 수 있다. 제거 시에도 그대로 둔다.
