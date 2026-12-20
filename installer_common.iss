; 싹싹김치 설치본 공용 조각 (Inno Setup 6 / ISPP).
; 두 저장소에 같은 사본이 있습니다. 고치면 함께 고쳐야 합니다.
; 사본 버전: 3 (앱 안 업데이트: 앱 종료 기다리기 · 완료 표시 · 앱 다시 켜기 · 소유권 해시 유지 · 링크 차단)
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
var
  SsakBackupDir: String;
  SsakManifestCount: Integer;
  SsakManifest: TArrayOfString;

const
  SSAK_MANIFEST_NAME = '.ssak-owned-files.txt';

function GetFileAttributesW(lpFileName: String): DWORD; external 'GetFileAttributesW@kernel32.dll stdcall';
const
  SSAK_INVALID_ATTR = $FFFFFFFF;

function PrepareTransitionBackup(const AppDir: String): String; forward;
procedure WriteOwnedManifest(const AppDir: String); forward;
procedure RemoveOwnedInstalledFiles(const AppDir: String); forward;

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
  WriteOwnedManifest(ExpandConstant('{app}'));
  RelaunchApp();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveOwnedInstalledFiles(ExpandConstant('{app}'));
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

function BackupBaseDir: String;
begin
#ifdef TestBackupDir
  Result := '{#TestBackupDir}';
#else
  Result := AddBackslash(ExpandConstant('{localappdata}')) + 'SsakKimchi\InstallBackup';
#endif
end;

function PathChainHasReparse(const Path: String): Boolean;
var
  Cur, Parent: String;
  Attr: DWORD;
begin
  Result := False;
  Cur := RemoveBackslashUnlessRoot(Trim(Path));
  while Cur <> '' do
  begin
    if DirExists(Cur) or FileExists(Cur) then
    begin
      Attr := GetFileAttributesW(Cur);
      if Attr = SSAK_INVALID_ATTR then
      begin
        Result := True;
        Exit;
      end;
      if (Attr and FILE_ATTRIBUTE_REPARSE_POINT) <> 0 then
      begin
        Result := True;
        Exit;
      end;
    end;
    Parent := ExtractFileDir(Cur);
    if (Parent = Cur) or (Parent = '') then
      Break;
    Cur := Parent;
  end;
end;

function TreeHasReparse(const Dir: String): Boolean;
var
  R: TFindRec;
  Child: String;
begin
  Result := False;
  if not FindFirst(AddBackslash(Dir) + '*', R) then
    Exit;
  try
    repeat
      if (R.Name <> '.') and (R.Name <> '..') then
      begin
        if (R.Attributes and FILE_ATTRIBUTE_REPARSE_POINT) <> 0 then
        begin
          Result := True;
          Exit;
        end;
        if (R.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          Child := AddBackslash(Dir) + R.Name;
          if TreeHasReparse(Child) then
          begin
            Result := True;
            Exit;
          end;
        end;
      end;
    until not FindNext(R);
  finally
    FindClose(R);
  end;
end;

function CopyBackupTree(const Src, Dst: String): Boolean;
var
  R: TFindRec;
  S, D: String;
begin
  Result := False;
  if not ForceDirectories(Dst) then
    Exit;
  if FindFirst(AddBackslash(Src) + '*', R) then
  begin
    try
      repeat
        if (R.Name <> '.') and (R.Name <> '..') then
        begin
          if (R.Attributes and FILE_ATTRIBUTE_REPARSE_POINT) <> 0 then
            Exit;
          S := AddBackslash(Src) + R.Name;
          D := AddBackslash(Dst) + R.Name;
          if (R.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          begin
            if not CopyBackupTree(S, D) then
              Exit;
          end
          else if not FileCopy(S, D, False) then
            Exit;
        end;
      until not FindNext(R);
    finally
      FindClose(R);
    end;
  end;
  Result := True;
end;

function PrepareTransitionBackup(const AppDir: String): String;
var
  Base, Stamp, Candidate, Info: String;
  I: Integer;
begin
  Result := '';
  SsakBackupDir := '';
  if (not DirExists(AppDir)) or (not DirHasEntries(AppDir)) then
    Exit;
  Base := BackupBaseDir;
  if PathChainHasReparse(Base) then
  begin
    Result := '백업 경로에 링크(정션)가 있어 기존 파일을 안전하게 보관할 수 없습니다. 지원 안내를 확인해 주세요.';
    Exit;
  end;
  if not ForceDirectories(Base) then
  begin
    Result := '기존 파일을 백업할 폴더를 만들지 못해 설치를 멈췄습니다. 설치 폴더의 파일을 먼저 다른 위치에 복사해 주세요.';
    Exit;
  end;
  if PathChainHasReparse(Base) then
  begin
    Result := '백업 경로에 링크(정션)가 있어 기존 파일을 안전하게 보관할 수 없습니다. 지원 안내를 확인해 주세요.';
    Exit;
  end;
  Stamp := GetDateTimeString('yyyymmddhhnnss', '-', '_');
  Candidate := AddBackslash(Base) + 'inno-' + Stamp;
  I := 1;
  while DirExists(Candidate) do
  begin
    Inc(I);
    Candidate := AddBackslash(Base) + 'inno-' + Stamp + '-' + IntToStr(I);
  end;
  if not CopyBackupTree(AppDir, AddBackslash(Candidate) + 'files') then
  begin
    Result := '기존 파일을 백업하지 못해 설치를 멈췄습니다. 설치 폴더의 파일을 먼저 다른 위치에 복사해 주세요.';
    Exit;
  end;
  Info := '이 폴더는 설치 전 기존 설치 폴더의 파일을 그대로 복사한 백업입니다.' + #13#10 +
    '설치가 실패하거나 원래 파일이 필요하면 files 폴더의 내용을 설치 폴더로 되돌려 놓으세요.' + #13#10 +
    '원래 설치 폴더: ' + AppDir + #13#10;
  SaveStringToFile(AddBackslash(Candidate) + 'README.txt', Info, False);
  Log('SsakBackupDir=' + Candidate);
  SsakBackupDir := Candidate;
end;

function IsUninstallerFile(const Rel: String): Boolean;
var
  Low: String;
begin
  Low := LowerCase(Rel);
  Result := (Pos('\\', Low) = 0) and (Copy(Low, 1, 5) = 'unins')
    and ((ExtractFileExt(Low) = '.exe') or (ExtractFileExt(Low) = '.dat'));
end;

function IsSafeRelativePath(const Rel: String): Boolean;
var
  Rest, Seg: String;
  P: Integer;
begin
  Result := False;
  if (Rel = '') or (Rel[1] = '\') or (Rel[1] = '/') or (Pos(':', Rel) > 0) then
    Exit;
  Rest := Rel;
  while Rest <> '' do
  begin
    P := Pos('\', Rest);
    if P = 0 then
    begin
      Seg := Rest;
      Rest := '';
    end
    else
    begin
      Seg := Copy(Rest, 1, P - 1);
      Rest := Copy(Rest, P + 1, Length(Rest));
    end;
    if (Seg = '') or (Seg = '.') or (Seg = '..') then
      Exit;
  end;
  Result := True;
end;

procedure AddManifestLine(const Rel, Hash: String);
begin
  SetArrayLength(SsakManifest, SsakManifestCount + 1);
  SsakManifest[SsakManifestCount] := Rel + #9 + Hash;
  Inc(SsakManifestCount);
end;

procedure ScanOwnedFiles(const Dir, RelDir, BackupFilesDir: String);
var
  R: TFindRec;
  Rel, Full, BFull, Hash, BHash: String;
begin
  if not FindFirst(AddBackslash(Dir) + '*', R) then
    Exit;
  try
    repeat
      if (R.Name <> '.') and (R.Name <> '..') then
      begin
        if RelDir = '' then
          Rel := R.Name
        else
          Rel := RelDir + '\' + R.Name;
        Full := AddBackslash(Dir) + R.Name;
        if (R.Attributes and FILE_ATTRIBUTE_REPARSE_POINT) <> 0 then
          Log('Manifest: skipped link ' + Rel)
        else if (R.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          ScanOwnedFiles(Full, Rel, BackupFilesDir)
        else if not ((RelDir = '') and ((CompareText(R.Name, SSAK_MANIFEST_NAME) = 0) or IsUninstallerFile(R.Name))) then
        begin
          try
            Hash := LowerCase(GetSHA256OfFile(Full));
          except
            Hash := '';
          end;
          if Hash = '' then
            Log('Manifest: unreadable ' + Rel)
          else
          begin
            if BackupFilesDir = '' then
              AddManifestLine(Rel, Hash)
            else
            begin
              BFull := AddBackslash(BackupFilesDir) + Rel;
              if not FileExists(BFull) then
                AddManifestLine(Rel, Hash)
              else
              begin
                try
                  BHash := LowerCase(GetSHA256OfFile(BFull));
                except
                  BHash := '';
                end;
                if BHash <> Hash then
                  AddManifestLine(Rel, Hash);
              end;
            end;
          end;
        end;
      end;
    until not FindNext(R);
  finally
    FindClose(R);
  end;
end;

procedure WriteOwnedManifest(const AppDir: String);
var
  ManifestPath, BackupFilesDir, Content: String;
  I: Integer;
begin
  ManifestPath := AddBackslash(AppDir) + SSAK_MANIFEST_NAME;
  if PathChainHasReparse(AppDir) or TreeHasReparse(AppDir) then
  begin
    Log('Manifest: skipped because of reparse point');
    Exit;
  end;
  if SsakBackupDir <> '' then
    BackupFilesDir := AddBackslash(SsakBackupDir) + 'files'
  else
    BackupFilesDir := '';
  SetArrayLength(SsakManifest, 1);
  SsakManifest[0] := '# ssak-owned-v1';
  SsakManifestCount := 1;
  ScanOwnedFiles(AppDir, '', BackupFilesDir);
  Content := '';
  for I := 0 to SsakManifestCount - 1 do
    Content := Content + SsakManifest[I] + #13#10;
  if not SaveStringToFile(ManifestPath, Content, False) then
    Log('Manifest: write failed');
end;

procedure RemoveEmptyDirs(const Dir: String);
var
  R: TFindRec;
  HasEntries: Boolean;
begin
  if not FindFirst(AddBackslash(Dir) + '*', R) then
    Exit;
  try
    repeat
      if (R.Name <> '.') and (R.Name <> '..') then
      begin
        if ((R.Attributes and FILE_ATTRIBUTE_REPARSE_POINT) = 0)
          and ((R.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) then
          RemoveEmptyDirs(AddBackslash(Dir) + R.Name);
      end;
    until not FindNext(R);
  finally
    FindClose(R);
  end;
  HasEntries := False;
  if FindFirst(AddBackslash(Dir) + '*', R) then
  begin
    try
      repeat
        if (R.Name <> '.') and (R.Name <> '..') then
          HasEntries := True;
      until HasEntries or (not FindNext(R));
    finally
      FindClose(R);
    end;
  end;
  if not HasEntries then
    RemoveDir(Dir);
end;

procedure RemoveOwnedInstalledFiles(const AppDir: String);
var
  Lines: TArrayOfString;
  I, P: Integer;
  Line, Rel, Hash, Full, ManifestPath: String;
begin
  ManifestPath := AddBackslash(AppDir) + SSAK_MANIFEST_NAME;
  if (not FileExists(ManifestPath)) or PathChainHasReparse(ManifestPath) then
    Exit;
  if not LoadStringsFromFile(ManifestPath, Lines) then
  begin
    Log('Uninstall: manifest unreadable; files kept');
    Exit;
  end;
  if (GetArrayLength(Lines) = 0) or (Lines[0] <> '# ssak-owned-v1') then
  begin
    Log('Uninstall: manifest header mismatch; files kept');
    Exit;
  end;
  for I := 1 to GetArrayLength(Lines) - 1 do
  begin
    Line := Lines[I];
    if Trim(Line) = '' then
      Continue;
    P := Pos(#9, Line);
    if P <= 0 then
      Continue;
    Rel := Copy(Line, 1, P - 1);
    Hash := LowerCase(Copy(Line, P + 1, Length(Line)));
    if (not IsSafeRelativePath(Rel)) or (Length(Hash) <> 64) then
    begin
      Log('Uninstall: bad manifest entry');
      Continue;
    end;
    Full := AddBackslash(AppDir) + Rel;
    if PathChainHasReparse(Full) then
    begin
      Log('Uninstall: kept linked path ' + Rel);
      Continue;
    end;
    if FileExists(Full) and (not DirExists(Full)) then
    begin
      try
        if LowerCase(GetSHA256OfFile(Full)) = Hash then
        begin
          if not DeleteFile(Full) then
            Log('Uninstall: failed to delete ' + Rel);
        end
        else
          Log('Uninstall: kept changed file ' + Rel);
      except
        Log('Uninstall: unreadable file kept ' + Rel);
      end;
    end;
  end;
  if not PathChainHasReparse(ManifestPath) then
    DeleteFile(ManifestPath);
  if not PathChainHasReparse(AppDir) then
    RemoveEmptyDirs(AppDir);
end;

// 설치 폴더가 비어 있거나 이 앱이 먼저 설치한 폴더일 때만 허용한다.
// 다른 파일이 있는 폴더에는 설치하지 않고, 링크(정션)는 따라가지 않는다.
// 덮어쓰기 전 기존 파일은 백업하고, 제거는 해시가 일치하는 소유 파일만 지운다.
function CheckInstallDir(const Dir: String): String;
begin
  Result := '';
  if IsSystemDir(Dir) then
  begin
    Result := '이 폴더에는 설치할 수 없습니다. 새 폴더를 선택해 주세요.';
    Exit;
  end;
  if PathChainHasReparse(Dir) then
  begin
    Result := '설치 경로에 링크(정션)가 포함되어 있어 안전하게 설치할 수 없습니다. 다른 폴더를 선택해 주세요.';
    Exit;
  end;
  if DirExists(Dir) and TreeHasReparse(Dir) then
  begin
    Result := '설치 폴더 안에 링크(정션)가 있어 안전하게 설치할 수 없습니다. 링크를 분리한 뒤 다시 시도해 주세요.';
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
  if FileExists(AddBackslash(AppDir) + '{#MyAppExeName}') then
  begin
    Launched := RunCloseScript(AppDir, ResultCode);
    if not (Launched and (ResultCode = 0)) then
    begin
      if Launched and (ResultCode = 2) then
        Result := '{#MyAppName}가 실행 중입니다. 앱을 닫은 뒤 다시 설치해 주세요.'
      else
        Result := '실행 중인 {#MyAppName}를 확인하지 못했습니다. 앱을 닫은 뒤 다시 설치해 주세요.';
      Exit;
    end;
  end;
  Result := PrepareTransitionBackup(AppDir);
end;

// 설정 폴더에도 사용자가 저장한 영상이 있을 수 있다. 제거 시에도 그대로 둔다.
