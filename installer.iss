; 싹싹곡분석 설치본 (Inno Setup 6)
; 컴파일: ISCC.exe installer.iss
; 시험 빌드(다른 앱 ID·이름·폴더): ISCC.exe /DTestBuild=1 installer.iss
; 서명 빌드(앱 exe 를 먼저 서명한 뒤 제거기·설치 파일도 서명): ISCC.exe /DSigned=1 /Sssak=<서명 명령> installer.iss
; 공용 설치 규칙과 [Code] 는 installer_common.iss 에 있다. 이 파일은 앱마다 다른 값과 파일 목록만 적는다.
; ※ 한글이 깨지지 않도록 이 파일은 UTF-8(BOM)으로 저장한다.

#ifdef TestBuild
  ; 시험용 설치는 실제 앱과 겹치지 않도록 앱 ID·이름·설치 폴더·바로가기를 모두 다르게 쓴다.
  #define MyAppId "{{7A3D2C0B-8E5F-4B4D-9C62-0F3E1A8B7D45}"
  #define MyAppName "싹싹곡분석 시험"
  #define MyDirName "SsakSsakChordAnalyzer-Test"
  #define MyOutputBaseFilename "SsakSsakChordAnalyzer-Test-Setup"
  #define MyAppUserModelID "SsakKimchi.ChordAnalyzer.Test"
  #define MySettingsDirName "SsakSsakChordAnalyzer-Test"
  ; 앱의 단일 실행 잠금 이름(gui.py 의 SingleInstance 이름 앞에 Local\). 앱 안 업데이트 때 앱이 끝나기를 기다리는 데 쓴다.
  ; 시험용은 오너가 쓰는 실제 앱을 기다리지 않도록 이름이 다르다. 시험 앱은 SSAK_CHORD_INSTANCE_NAME 으로 같은 이름을 쓴다.
  #define MyAppMutex "Local\SsakSsakChordAnalyzer.SingleInstance.Test"
#else
  ; AppId 는 앱 고유 식별자. 한 번 정한 뒤 바꾸지 않는다(바꾸면 업데이트가 아니라 별도 앱으로 설치된다).
  #define MyAppId "{{E5C2A9F1-3B7D-4C8E-9A16-2D7F4B8C1E63}"
  #define MyAppName "싹싹곡분석"
  #define MyDirName "SsakSsakChordAnalyzer"
  #define MyOutputBaseFilename "SsakSsakChordAnalyzer-Setup"
  #define MyAppUserModelID "SsakKimchi.ChordAnalyzer"
  ; 앱이 설정과 최근 분석을 저장하는 폴더(%LOCALAPPDATA%\SsakSsakChordAnalyzer). 무설치판과 같은 폴더를 이어 쓴다.
  #define MySettingsDirName "SsakSsakChordAnalyzer"
  #define MyAppMutex "Local\SsakSsakChordAnalyzer.SingleInstance"
#endif

#define MyAppVersion "1.0.4"
#define MyAppExeName "SsakSsakChordAnalyzer.exe"
; 폴더형 빌드 결과(dist\SsakSsakChordAnalyzer\). 빌드 점검용 파일 목록(keep-list.txt)도 그 안에 있다(scripts\make_keep_list.py).
#define MyDistDir "SsakSsakChordAnalyzer"
#define MyRepoURL "https://github.com/gyqls051-arch/ssakssak-chord-analyzer"
; 제거 확인 문구에 쓰는 기록 이름. 앱이 %LOCALAPPDATA% 에 저장하는 것.
#define MyDataName "최근 기록"

#include "installer_common.iss"

[Files]
Source: "dist\{#MyDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs uninsneveruninstall
; 라이선스·제3자 고지·소스 안내는 설치 폴더에도 함께 둔다.
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion uninsneveruninstall
Source: "THIRD_PARTY_LICENSES.md"; DestDir: "{app}"; Flags: ignoreversion uninsneveruninstall
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion uninsneveruninstall
Source: "dist\THIRD_PARTY_LICENSES_FULL.txt"; DestDir: "{app}"; Flags: ignoreversion uninsneveruninstall
Source: "licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs uninsneveruninstall
Source: "fonts\LICENSE"; DestDir: "{app}\fonts"; Flags: ignoreversion uninsneveruninstall
Source: "assets\brand\LUCIDE-LICENSE.txt"; DestDir: "{app}\assets\brand"; Flags: ignoreversion uninsneveruninstall
