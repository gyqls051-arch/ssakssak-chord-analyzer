; 싹싹곡분석 설치본 (Inno Setup 6)
; 컴파일: ISCC.exe installer.iss
; 시험 빌드(다른 앱 ID·이름·폴더): ISCC.exe /DTestBuild=1 installer.iss
; ※ 한글이 깨지지 않도록 이 파일은 UTF-8(BOM)으로 저장한다.

#ifdef TestBuild
  ; 시험용 설치는 실제 앱과 겹치지 않도록 앱 ID·이름·설치 폴더·바로가기를 모두 다르게 쓴다.
  #define MyAppId "{{7A3D2C0B-8E5F-4B4D-9C62-0F3E1A8B7D45}"
  #define MyAppName "싹싹곡분석 시험"
  #define MyDirName "SsakSsakChordAnalyzer-Test"
  #define MyOutputBaseFilename "SsakSsakChordAnalyzer-Test-Setup"
  #define MyAppUserModelID "SsakKimchi.ChordAnalyzer.Test"
  #define MySettingsDirName "SsakSsakChordAnalyzer-Test"
#else
  ; AppId 는 앱 고유 식별자. 한 번 정한 뒤 바꾸지 않는다(바꾸면 업데이트가 아니라 별도 앱으로 설치된다).
  #define MyAppId "{{E5C2A9F1-3B7D-4C8E-9A16-2D7F4B8C1E63}"
  #define MyAppName "싹싹곡분석"
  #define MyDirName "SsakSsakChordAnalyzer"
  #define MyOutputBaseFilename "SsakSsakChordAnalyzer-Setup"
  #define MyAppUserModelID "SsakKimchi.ChordAnalyzer"
  ; 앱이 설정과 최근 분석을 저장하는 폴더(%LOCALAPPDATA%\SsakSsakChordAnalyzer). 무설치판과 같은 폴더를 이어 쓴다.
  #define MySettingsDirName "SsakSsakChordAnalyzer"
#endif

#define MyAppVersion "1.0.3"
#define MyAppPublisher "싹싹김치"
#define MyAppURL "https://www.ssakkimchi.com"
#define MyAppExeName "SsakSsakChordAnalyzer.exe"
#define MyRepoURL "https://github.com/gyqls051-arch/ssakssak-chord-analyzer"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyRepoURL}/issues
AppUpdatesURL={#MyRepoURL}/releases/latest
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 설치
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
VersionInfoTextVersion={#MyAppVersion}
VersionInfoCopyright=Copyright 2026 {#MyAppPublisher}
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

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕 화면에 바로 가기 만들기"; GroupDescription: "추가 아이콘:"

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
; 라이선스·제3자 고지·소스 안내는 설치 폴더에도 함께 둔다.
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD_PARTY_LICENSES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\THIRD_PARTY_LICENSES_FULL.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "fonts\LICENSE"; DestDir: "{app}\fonts"; Flags: ignoreversion
Source: "assets\brand\LUCIDE-LICENSE.txt"; DestDir: "{app}\assets\brand"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{#MyAppName} 지금 실행"; Flags: nowait postinstall skipifsilent

[Code]
// 설치 폴더({app}) 안에서 실행 중인 이 앱만 정리한다. 다른 곳의 무설치판은 건드리지 않는다.
// Restart Manager 가 닫지 못해 생기는 '모든 응용 프로그램을 자동으로 닫지 못했습니다' 오류를 막는다.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  AppDir, EscapedDir, PsExe, Script: String;
begin
  Result := '';
  AppDir := ExpandConstant('{app}');
  if FileExists(AppDir + '\{#MyAppExeName}') then
  begin
    PsExe := ExpandConstant('{win}\Sysnative\WindowsPowerShell\v1.0\powershell.exe');
    if (not IsWin64) or (not FileExists(PsExe)) then
      PsExe := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
    if FileExists(PsExe) then
    begin
      EscapedDir := AppDir;
      StringChangeEx(EscapedDir, '''', '''''', True);
      Script := '$d = [IO.Path]::GetFullPath(''' + EscapedDir + ''').TrimEnd(''\'') + ''\''; ' +
                '$p = Get-Process -Name ''SsakSsakChordAnalyzer'' -ErrorAction SilentlyContinue | ' +
                'Where-Object { $_.Path -and ([IO.Path]::GetFullPath($_.Path)).StartsWith($d, [StringComparison]::OrdinalIgnoreCase) }; ' +
                'if ($p) { $p | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 800 }';
      Exec(PsExe, '-NoProfile -NonInteractive -WindowStyle Hidden -Command "' + Script + '"',
           '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    end;
  end;
end;

var
  DeleteUserData: Boolean;

// 제거할 때 설정·기록 삭제 여부를 묻는다. 기본은 보존(아니요)이고, 조용한 제거에서도 보존한다.
function InitializeUninstall(): Boolean;
var
  Answer: Integer;
begin
  DeleteUserData := False;
  Result := True;
  if not UninstallSilent then
  begin
    Answer := MsgBox('설정과 최근 기록도 함께 삭제할까요?' + #13#10 + #13#10 +
      '아니요(기본)를 선택하면 설정과 최근 분석을 남겨 두어 다시 설치할 때 그대로 이어서 씁니다.',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2);
    DeleteUserData := (Answer = IDYES);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DeleteUserData then
    DelTree(ExpandConstant('{localappdata}\{#MySettingsDirName}'), True, True, True);
end;
