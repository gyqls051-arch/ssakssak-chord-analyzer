# 싹싹곡분석

mp3/wav(및 flac/ogg) 파일을 분석해서 **코드 진행**과 **조성(키)**을 추출하는 도구입니다.
(m4a는 배포 실행 파일에 디코더가 포함되어 있지 않아 mp3/wav/flac/ogg로 변환한 뒤 사용해 주세요.)

> ⚠️ **참고용 근사치입니다.** 완벽한 정확도를 보장하지 않으며, 특히 디스토션 기타나
> 신스 레이어가 많은 밴드 음악은 정확도가 떨어질 수 있습니다. 실제 채보를 대체할
> 수 없습니다.

## 가장 쉬운 사용법 (GUI 프로그램)

**설치판 `SsakSsakChordAnalyzer-Setup.exe`**를 실행해 설치한 뒤 시작 메뉴나 바탕 화면의 `싹싹곡분석`을 여세요.
관리자 권한 없이 사용자 폴더(`%LOCALAPPDATA%\Programs\SsakSsakChordAnalyzer`)에 설치되고, 제거할 때 설정은 기본으로 남겨 둡니다.
설치 없이 쓰려면 **무설치판 `SsakSsakChordAnalyzer-Portable.zip`**의 압축을 풀고 `SsakSsakChordAnalyzer.exe`를 더블클릭하면 됩니다. 파이썬 설치가 필요 없습니다.
두 판 모두 같은 설정 폴더(`%LOCALAPPDATA%\SsakSsakChordAnalyzer`)를 쓰므로 무설치판에서 쓰던 설정과 최근 분석이 설치판에도 그대로 이어집니다.

1. **[음원 열기]** — mp3/wav/flac/ogg 파일 선택 (창 안으로 끌어다 놓기도 가능)
2. **[분석 시작]** — 버튼을 눌러야 분석 시작 (진행바로 6단계 진행 상황 표시)
3. 조성(스케일), BPM, 코드 진행이 칸으로 표시됨. **[글로 보기]**를 누르면 복사할 수 있는 글로 바뀜

설정(7th 코드 인식, 마지막 폴더, 창 크기)과 최근 분석 결과 최대 10개는 `%LOCALAPPDATA%\SsakSsakChordAnalyzer`에
자동 저장되어 다시 실행해도 유지되며, **최근 분석** 목록에서 다시 분석하지 않고 불러올 수 있습니다.
이미 앱이 열려 있을 때 exe 아이콘 위에 파일을 끌어다 놓으면 실행 중인 창으로 파일이 전달됩니다.
한 번에 한 곡만 엽니다. 여러 파일을 놓으면 열 수 있는 첫 곡을 열고, 나머지를 열지 않은 이유를 알려 줍니다.

파일은 자동으로 만들어지지 않습니다. 필요할 때만 아래쪽 저장 버튼으로 저장:

| 버튼 | 저장 내용 |
|---|---|
| 문서 | 분석 결과 텍스트 (.txt) |
| 이미지 | 코드 타임라인 그림 (.png) |
| MIDI | 코드 진행 미디 파일 (.mid) — DAW/미디 플레이어에서 재생 가능 |

저장 위치는 매번 직접 선택할 수 있습니다 (기본값: 음원 파일 옆). 저장이 끝나면 **[폴더 열기]**로 바로 이동합니다.
분석은 **[분석 중단]**으로 멈출 수 있으며, 진행 중이던 단계가 끝난 뒤 멈춥니다. 앱은 한 번에 하나만 실행됩니다.

### 업데이트

**[설정]**에서 시작 시 자동 업데이트 확인을 켜거나 끌 수 있습니다(기본 켜짐). 꺼도 안전 확인(사용 중지 안내)을 위해
시작 시 한 번 접속하며, 이 경우 새 버전 알림이나 내려받기는 실행하지 않습니다.
같은 화면의 **[업데이트 확인]** 버튼으로 언제든 수동 확인할 수 있고, 새 버전 안내에서 **7일 동안 안 보기** 또는
**이 버전 건너뛰기**를 선택할 수 있습니다. 인터넷이 없어도 분석 기능은 그대로 동작합니다.
설치판은 새 버전 안내에서 **지금 업데이트**로 앱 안에서 바꿀 수 있습니다(게시자가 서명한 업데이트 정보가 있을 때만 보입니다). 분석하거나 저장하는 중에는 시작하지 않고 이유를 알려 줍니다. 서명 정보가 없거나 무설치판이면
[공식 릴리스 페이지](https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/latest)를 여는 버튼을 보여 줍니다.
수동으로 받을 때는 **설치판**이면 `SsakSsakChordAnalyzer-Setup.exe`(설치 폴더와 제거 목록까지 갱신), **무설치판**이면 `SsakSsakChordAnalyzer-Portable.zip`을 받아 주세요.
받은 파일은 같은 페이지의 `SHA256SUMS.txt`로 확인할 수 있습니다.

### 문제 보내기

**[설정]** 화면과 분석 실패 창의 **[문제 보내기]**를 누르면 브라우저로 신고 페이지만 열립니다. 앱 버전, Windows 버전, 짧은 오류 문구만 미리 채우고 파일 이름과 경로는 넣지 않습니다. 앱이 스스로 보내지는 않으며, 페이지에서 확인한 뒤 직접 보냅니다.


## 파이썬으로 직접 실행

```bash
pip install -r requirements.txt
python analyze.py --input song.mp3 --output chords.txt
```

mp3 파일을 다루려면 시스템에 `ffmpeg`(또는 audioread가 지원하는 디코더)이 설치되어
있어야 할 수 있습니다.

### 옵션

| 옵션 | 설명 | 기본값 |
|---|---|---|
| `--input` | 입력 오디오 파일 경로 (필수) | - |
| `--output` | 결과 텍스트 파일 경로 | `chords.txt` |
| `--sevenths` | 7th 코드(maj7, 7, m7)까지 확장 인식 | 꺼짐 (트라이어드만) |
| `--min-duration` | 스무딩 최소 지속 비트 수 (짧게 튀는 코드 제거) | `2` |
| `--visualize` | 코드 타임라인 PNG 이미지도 저장 | 꺼짐 |

### 예시

```bash
python analyze.py --input song.mp3 --output chords.txt --sevenths --visualize
```

## 동작 원리 (FMP 교과서 + librosa 공식 예제 표준 기법)

1. **오디오 로드** — `librosa.load`로 mp3/wav를 읽어들입니다.
2. **강화 크로마 추출** — 3단계 파이프라인:
   `librosa.effects.harmonic(margin=8)` 하모닉 분리 →
   `librosa.feature.chroma_cqt` CQT 크로마그램 →
   `librosa.decompose.nn_filter` + median filter로 노이즈/경과음 억제
3. **비트 검출** — 소리가 시작되는 간격으로 BPM을 추정한 뒤, 절반·두 배 등의 후보를 코드가 바뀌는
   간격과 저음(킥) 주기로 비교해 고릅니다. 찾은 비트들로 BPM을 다시 다듬어 MIDI 격자가 밀리지 않게 합니다.
   비트가 4개 미만이거나 비트 간격 중앙값이 1.5초를 넘으면(BPM<40 = 오검출 가능성)
   0.5초 균등 그리드로 자동 대체합니다.
4. **비트 단위 집계** — 비트 경계 사이의 평균 크로마를 계산합니다 (110 BPM보다 느리면 반 박 단위).
5. **코드 인식** — 24개(또는 `--sevenths` 시 60개) 코드 템플릿과의 코사인 유사도를
   softmax 확률로 변환한 뒤, **Viterbi 디코딩**(`librosa.sequence.viterbi_discriminative`,
   자기유지 확률 0.9)으로 시퀀스 전체를 한 번에 최적 추정합니다.
   에너지가 거의 없는 구간은 `N.C.`(무화음)로 표시합니다.
6. **후처리 스무딩** — Viterbi 후에도 남은 최소 지속(기본 2비트) 미만의 튐을
   인접 구간에 흡수시킵니다.
7. **조성 추정** — Krumhansl-Schmuckler 키 프로파일 알고리즘으로 곡 전체 크로마
   분포와 24개 키(장조 12 + 단조 12) 프로파일을 비교해 가장 근접한 키와
   confidence 점수를 계산합니다. 나란한조(예: C Major와 A Minor)와 점수가 비슷하면
   "C Major 또는 A Minor"처럼 둘 다 표시합니다.
8. **패턴 감지** — 추정된 키를 기준으로 코드를 로마 숫자 디그리로 변환한 뒤,
   `I-V-vi-IV`, `ii-V-I` 등 흔한 진행 패턴이 있는지 검사합니다.

## 유지보수

### 테스트 실행 (코드 수정 후 필수)

```bash
python test_analyze.py                  # 분석 엔진 (librosa 필요)
python -m unittest discover -s tests    # 화면 · 업데이트 · 배포 설정 (librosa 불필요)
python -m pytest tests/signing -q    # 서명 확인 · 서명 도구 (pytest 필요; unittest 로는 돌지 않는다)
```

`test_analyze.py` 테스트: 템플릿 생성, 코드 이름 파싱(샤프 루트 회귀 포함), 로마 숫자 변환,
조성 추정, 스무딩, 패턴 감지, 60~180 BPM 합성 음원의 빠르기·코드·MIDI 격자, 캐시를 쓸 수 없는 환경, 에러 처리.

### exe 재빌드

`build_exe.bat`을 더블클릭하면 가상환경 생성 → 의존성 설치 → 테스트 → 빌드까지
자동으로 진행됩니다 (수 분 소요). 결과물은 폴더 `dist/SsakSsakChordAnalyzer/`(그 안의 `SsakSsakChordAnalyzer.exe`)이고,
설치 파일은 `ISCC.exe installer.iss`로 만듭니다
(GitHub Releases에는 ASCII 파일명으로 배포).

### 공용 설치 조각 사본 확인

`installer_common.iss`와 `tools/inno_sign.ps1`은 두 저장소에 같은 사본으로 둡니다. 릴리스 전에 두 저장소를 나란히 복제한 상위 폴더에서 아래 PowerShell 한 줄로 줄바꿈 차이를 무시해 비교하세요.

```powershell
$ErrorActionPreference='Stop'; $m='ssakssak-mouse-macro'; $c='ssakssak-chord-analyzer'; 'installer_common.iss','tools/inno_sign.ps1' | ForEach-Object { $a=(Get-Content -Raw (Join-Path $m $_)) -replace "`r`n","`n"; $b=(Get-Content -Raw (Join-Path $c $_)) -replace "`r`n","`n"; if ($a -ne $b) { throw "공용 사본이 다릅니다: $_" } }; '공용 사본이 같습니다'
```

### 파일 구조

| 파일 | 역할 |
|---|---|
| `analyze.py` | 분석 로직 전체 (CLI로도 단독 실행 가능) |
| `chord_names.py` | 코드·조성 이름 표기 (조성에 맞춘 샵/플랫) |
| `gui.py` | GUI 껍데기 — 분석은 analyze.py 를 그대로 호출 |
| `ui_kit.py` | 색, 글꼴, 그림, 공통 부품. 색은 여기 `LIGHT` · `DARK`에서만 바꿈 |
| `assets/ui`, `fonts` | 화면 그림과 글꼴 (실행 파일에 함께 들어감) |
| `test_analyze.py` | 분석 엔진 테스트 스위트 |
| `tests/test_gui_guards.py` | 단일 실행, 업데이트 안내, 주소 검증, 배포 설정 테스트 |
| `tests/test_new_look.py` | 화면 상태, 글자 대비, 묶음 파일 테스트 |
| `tests/test_unwritable_storage.py` | 설정 폴더 쓰기 거부, 최근 분석 비우기와 종료, 나란한조 표시 테스트 |
| `ssak_update.py`, `publisher_update.py`, `update_controller.py` | 싹싹김치 공용 업데이트 모듈의 사본 (여기서 고치지 않음). 앱마다 다른 값은 `update_product.py` |
| `THIRD_PARTY_LICENSES.md` | 포함된 오픈소스 고지 |
| `build_exe.bat` | 원클릭 빌드 스크립트 |
| `dist/SsakSsakChordAnalyzer/` | 배포용 GUI 프로그램(폴더형) |

### 주요 튜닝 상수 (analyze.py 상단)

| 상수 | 의미 | 기본값 |
|---|---|---|
| `SOFTMAX_GAMMA` | 유사도→확률 첨예도 (높을수록 단정적) | 12.0 |
| `SELF_TRANSITION` | Viterbi 자기유지 확률 (높을수록 코드 변화에 보수적) | 0.9 |
| `ENERGY_THRESHOLD` | 이보다 약한 구간은 N.C. 처리 | 1e-4 |
| `FALLBACK_GRID_SEC` | 비트 검출 실패 시 그리드 간격(초) | 0.5 |
| `MAX_BEAT_INTERVAL` | 비트 간격이 이보다 크면 오검출로 판단(초) | 1.5 |

## 출력 예시

```
============================================================
코드 진행 분석 결과 (참고용 근사치입니다)
============================================================
파일: song.mp3
길이: 3:24   추정 BPM: 120.5
추정 조성: C Major  (confidence: 0.87)
------------------------------------------------------------
[0:00-0:04] C  [0:04-0:08] Am  [0:08-0:12] F  [0:12-0:16] G
------------------------------------------------------------
감지된 흔한 코드 패턴: I-vi-IV-V

결과가 저장되었습니다: chords.txt
```

`chords.txt`에도 동일한 내용이 텍스트로 저장됩니다. `--visualize` 옵션을 주면
`<output파일명>_timeline.png`로 코드 타임라인 이미지도 함께 저장됩니다.

## 에러 처리

- 존재하지 않는 파일 경로 → 오류 메시지 출력 후 종료
- 지원하지 않는 확장자 → 오류 메시지 출력 후 종료
- 오디오 로드 실패(손상된 파일 등) → 오류 메시지 출력 후 종료
- 비트 검출 실패 시 0.5초 간격 균등 그리드로 자동 대체
- 설정 폴더에 쓸 수 없으면 한 번 알리고 저장 없이 동작
- 첫 분석 준비(numba 컴파일) 결과는 설정 폴더 안 `numba-cache`에 저장해 다음 실행부터 다시 씀 (지워도 다시 만들어짐)
- 계산 캐시(numba) 폴더에 쓸 수 없으면 캐시 없이 분석 (앱을 켤 때마다 첫 분석 준비가 길어짐)
