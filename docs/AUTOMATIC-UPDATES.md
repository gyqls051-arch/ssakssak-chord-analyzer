# 앱 안 업데이트 (싹싹곡분석)

설치판 사용자가 "새 버전이 있어요" 안내에서 **지금 업데이트**를 누르면 앱이 새 설치 파일을 받아 확인하고, 설치한 뒤 앱을 다시 열어 준다.
싹싹창분할·싹싹다운로더와 같은 방식(Ed25519 서명 목록)이고, 확인·받기·설치 파일 실행 규칙은 **같은 파일** `publisher_update.py` 한 개다. 코드 서명 인증서는 쓰지 않는다.

## 파일 나누기
- `publisher_update.py` — 세 앱이 같은 파일을 쓴다. 표준 라이브러리와 `cryptography` 만 쓰고, `cryptography` 는 **업데이트를 확인할 때만** 불러온다(앱을 켤 때는 불러오지 않는다).
- `update_product.py` — **이 앱만의 값**(제품 `SsakSsakChordAnalyzer` · 저장소 · 설치 파일 이름 `SsakSsakChordAnalyzer-Setup.exe` · 서명 목록 주소 · 공개키 · 설치판 판별).
- `update_controller.py` — 화면 도구(Qt · tkinter)와 무관한 진행 관리: 서명된 목록 확인(probe) · 지난 시도 결과 판정 · 다시 설치하기 · **분석하는 중이거나 파일(문서 · 그림 · MIDI)이나 분석 결과를 저장하는 중이면 받기도 설치도 시작하지 않는다.**
- `scripts/publisher_sign.py` — 오너 PC 서명 도구. `gh` 2.102.0 이상을 확인하지 못하면 서명하지 않습니다. `scripts/make_keep_list.py` — 빌드 점검용 파일 목록(`keep-list.txt`) 만들기.
- `installer.iss` + `installer_common.iss` — 앱 종료 기다리기(최대 60초) · 설치 폴더의 알 수 없는 파일 보존 · 완료 표시(`install-complete.txt`) · 그 **다음에** 앱 다시 켜기. 제거 시에도 설정 폴더는 지우지 않습니다.

## 켜지는 조건
공개키(`update_product.py` 의 `PUBLIC_KEY`)가 채워져 있고, 설치판(옆에 `unins000.exe/.dat` 짝)이며, 서명된 `updates/stable.json` 이 안내한 버전을 가리킬 때만 **지금 업데이트** 단추가 보인다. 공개키가 비어 있거나 서명 목록이 없거나 만료되면 오류 없이 지금처럼 "공식 릴리스 페이지에서 직접 받기"만 보인다. 무설치판(ZIP)은 언제나 페이지 열기다.

## 업데이트를 시작하지 않는 때
분석하는 중이거나 파일(문서 · 그림 · MIDI)이나 분석 결과를 저장하는 중이면 받기도 설치도 시작하지 않는다. 시작할 때와 설치할 때 두 번 확인하고, 안 하면 이유를 화면에 보여 준다.

## 설치 순서
서명된 목록 확인 → 설치 파일 받기 → 크기 · SHA256 · 버전 확인 → 설정 저장 → 확인한 설치 파일 실행(`/SILENT /NORESTART /CLOSEAPPLICATIONS /RELAUNCH=…`) → 앱 종료. 파일 바꾸기와 오류 안내는 Inno 설치 프로그램이 한다. 설치 프로그램은 완료 표시를 쓴 **뒤** 앱을 다시 켠다. 앱은 다음 시작에서 완료 표시가 지금 버전과 같을 때만 "업데이트했어요"를 알린다. 표시가 없으면 받은 설치 파일을 남기고 "다시 설치하기"를 보여 준다.

## 서명 방식: 릴리스할 때 오너 PC 에서 한 번, 만료 1년
GitHub 가 자동으로 서명하지 않는다. 서명 열쇠는 이 앱 전용이고 오너 PC 의 DPAPI 파일(`%LOCALAPPDATA%\SsakKimchi\publisher-keys\SsakSsakChordAnalyzer.key.dpapi`)에만 있다. 저장소 · GitHub 비밀값 · 환경변수에 두지 않는다.

### 열쇠 만들기 (한 번만)
```powershell
pip install -r requirements.txt
python scripts/publisher_sign.py keygen --patch update_product.py
```
공개키 64자리가 화면에 나오고 `update_product.py` 의 `PUBLIC_KEY` 에 채워진다. 공개키가 든 버전은 사용자가 한 번 **직접 설치**해야 앱 안 업데이트가 켜진다.

### 릴리스할 때 (매번)
1. 태그를 올리면 `release.yml` 이 설치 파일 · 무설치 ZIP · `SHA256SUMS.txt` 를 만들고 설치 파일의 **빌드 증명(attestation)** 을 남긴다(초안 → 공개).
2. 오너가 릴리스 페이지에서 `SsakSsakChordAnalyzer-Setup.exe` 를 받아 둔다. `SHA256SUMS.txt` 에는 **해시와 파일 이름만** 있고 크기는 없다.
3. `python scripts/publisher_sign.py inspect --setup .\SsakSsakChordAnalyzer-Setup.exe` 로 크기와 SHA256 을 읽고, SHA256 을 `SHA256SUMS.txt` 의 해당 줄과 눈으로 맞춰 본다.
4. 확인한 값을 직접 넣어 서명한다(`gh` 2.102.0 이상인지 먼저 확인하고, `gh attestation verify` 로 이 파일이 우리 저장소의 그 태그 커밋에서 `release.yml` 이 만든 것인지도 확인한다):
```powershell
python scripts/publisher_sign.py sign --version <버전> --size <바이트> --sha256 <소문자64자리> --source <태그의커밋40자리> --setup .\SsakSsakChordAnalyzer-Setup.exe
```
5. 만들어진 `updates/stable.json` 을 확인하고 **직접** 커밋해서 올린다. 올리기 전의 사용자는 "공식 릴리스 페이지에서 직접 받기"를 본다. 서명 만료는 1년이다.

## 처음 한 번 직접 설치해야 하는 사람
이 판부터 설치판이 폴더형(`_internal` 포함)이다. 예전 단일 exe 설치판을 쓰던 사람은 새 설치 파일을 한 번 직접 실행해 올려야 한다(같은 AppId 라 설정과 기록은 그대로다).
