# 제3자 구성요소 고지 (Third-Party Licenses)

싹싹곡분석(`SsakSsakChordAnalyzer.exe`)은 **tkinter** 화면으로 만든 앱이며,
아래 오픈소스 구성요소를 포함합니다. 앱 자체의 이용 조건은 `LICENSE`를 따르고,
각 구성요소에는 해당 라이선스가 우선합니다.

- 목록 기준: `requirements.txt`, 소스의 실제 import, PyInstaller 빌드 결과물(Python 3.13.6, librosa 0.11.0)의 포함 목록
- "확인 버전"은 배포 실행 파일을 만들 때 고정하는 버전입니다(`requirements-release.txt`).
- 각 구성요소(`scipy`, `numba`, `llvmlite`, `numpy`, `librosa`, `matplotlib`, `soundfile`, `audioread`, `midiutil`, `soxr` 및 하위 의존성)의 실제 라이선스 전문과 저작권 고지는 빌드 시점의 가상환경 메타데이터(`*.dist-info`)에서 `scripts/collect_licenses.py`로 수집해 릴리스 자산 `THIRD_PARTY_LICENSES_FULL.txt`(및 실행 파일 동봉)로 함께 배포합니다.

## 1. 실행 환경

| 구성요소 | 라이선스 | 용도 · 출처 |
|---|---|---|
| Python (CPython), tkinter | PSF-2.0 | 실행 환경과 화면 · <https://docs.python.org/3/license.html> |
| Tcl/Tk 8.6.15 | Tcl/Tk License (BSD 계열) | tkinter 화면 엔진 · <https://www.tcl-lang.org/software/tcltk/license.html> |
| OpenSSL 3.0.16 | Apache-2.0 | 업데이트 확인의 HTTPS · <https://www.openssl.org/source/license.html> |
| libffi | MIT | ctypes · <https://github.com/libffi/libffi> |
| zlib | Zlib | 압축 · <https://zlib.net/zlib_license.html> |
| Microsoft Visual C++ / Universal CRT, VCOMP | Microsoft 재배포 가능 코드 | C/C++ 실행 라이브러리 · <https://learn.microsoft.com/visualstudio/releases/2022/redistribution> |
| PyInstaller 부트로더 | GPL-2.0-or-later, 부트로더 예외 | 실행 파일 시작 코드. 예외 조항에 따라 앱에는 GPL이 적용되지 않음 · <https://pyinstaller.org/en/stable/license.html> |

## 2. 직접 사용하는 라이브러리 (`requirements.txt`)

| 패키지 | 확인 버전 | 라이선스 | 용도 · 출처 |
|---|---|---|---|
| librosa | 0.11.0 | ISC | 크로마 · 비트 · 조성 분석 · <https://github.com/librosa/librosa> |
| numpy | 2.4.6 | BSD-3-Clause (동봉 코드: 0BSD, MIT, Zlib, CC0-1.0) | 수치 연산 · <https://github.com/numpy/numpy> |
| scipy | 1.18.1 | BSD-3-Clause | 신호 처리 · <https://github.com/scipy/scipy> |
| soundfile | 0.14.0 | BSD-3-Clause | 오디오 읽기 · <https://github.com/bastibe/python-soundfile> |
| matplotlib | 3.11.2 | Matplotlib License (PSF 기반) | 코드 타임라인 PNG · <https://github.com/matplotlib/matplotlib> |
| pillow | 13.0.0 | MIT-CMU (HPND) | 화면의 그림과 배너 · <https://github.com/python-pillow/Pillow> |
| audioread | 3.1.0 | MIT | 오디오 읽기 대체 경로 · <https://github.com/beetbox/audioread> |
| midiutil | 1.2.1 | MIT | MIDI 저장 · <https://github.com/MarkCWirt/MIDIUtil> |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause (전문: `licenses/CRYPTOGRAPHY-APACHE-2.0.txt`, `licenses/CRYPTOGRAPHY-BSD-3.txt`) | 앱 안 업데이트의 서명 확인. 업데이트를 확인할 때만 불러옵니다 · <https://github.com/pyca/cryptography> |

## 3. 위 라이브러리와 함께 포함되는 구성요소

| 구성요소 | 라이선스 | 출처 |
|---|---|---|
| numba | BSD-2-Clause | <https://github.com/numba/numba> |
| llvmlite (LLVM 포함) | BSD-2-Clause, Apache-2.0 WITH LLVM-exception | <https://github.com/numba/llvmlite> |
| scikit-learn | BSD-3-Clause | <https://github.com/scikit-learn/scikit-learn> |
| joblib | BSD-3-Clause | <https://github.com/joblib/joblib> |
| cloudpickle | BSD-3-Clause | <https://github.com/cloudpipe/cloudpickle> |
| threadpoolctl | BSD-3-Clause | <https://github.com/joblib/threadpoolctl> |
| narwhals | MIT | <https://github.com/narwhals-dev/narwhals> |
| soxr 1.2.0 (libsoxr 0.1.3 포함) | **LGPL-2.1-or-later** | <https://github.com/dofuuz/python-soxr> |
| libsndfile 1.2.2 | **LGPL-2.1-or-later** | <https://github.com/libsndfile/libsndfile> |
| mpg123 1.32.9 (libsndfile에 포함) | **LGPL-2.1** | <https://www.mpg123.de> |
| LAME 3.100 (libsndfile에 포함) | **LGPL-2.0-or-later** | <https://lame.sourceforge.io> |
| FLAC 1.4.3, Ogg 1.3.5, Vorbis 1.3.7, Opus 1.5.2 (libsndfile에 포함) | BSD-3-Clause | <https://xiph.org> |
| OpenBLAS (numpy · scipy에 포함) | BSD-3-Clause | <https://github.com/OpenMathLib/OpenBLAS> |
| GCC 런타임 (OpenBLAS에 포함) | GPL-3.0 WITH GCC-exception-3.1 | <https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html> |
| decorator | BSD-2-Clause | <https://github.com/micheles/decorator> |
| lazy-loader | BSD-3-Clause | <https://github.com/scientific-python/lazy-loader> |
| msgpack | Apache-2.0 | <https://github.com/msgpack/msgpack-python> |
| pooch | BSD-3-Clause | <https://github.com/fatiando/pooch> |
| platformdirs | MIT | <https://github.com/tox-dev/platformdirs> |
| packaging | Apache-2.0 OR BSD-2-Clause | <https://github.com/pypa/packaging> |
| requests | Apache-2.0 | <https://github.com/psf/requests> |
| urllib3 | MIT | <https://github.com/urllib3/urllib3> |
| certifi | MPL-2.0 | <https://github.com/certifi/python-certifi> |
| charset-normalizer | MIT | <https://github.com/jawah/charset_normalizer> |
| idna | BSD-3-Clause | <https://github.com/kjd/idna> |
| typing-extensions | PSF-2.0 | <https://github.com/python/typing_extensions> |
| cffi | MIT 계열 (2.1.1: MIT-0) (전문: `licenses/CFFI-LICENSE.txt`) | <https://github.com/python-cffi/cffi> |
| pycparser | BSD-3-Clause (전문: `licenses/PYCPARSER-BSD-3.txt`) | <https://github.com/eliben/pycparser> |
| contourpy | BSD-3-Clause | <https://github.com/contourpy/contourpy> |
| kiwisolver | BSD-3-Clause | <https://github.com/nucleic/kiwi> |
| cycler | BSD-3-Clause | <https://github.com/matplotlib/cycler> |
| fontTools | MIT | <https://github.com/fonttools/fonttools> |
| pyparsing | MIT | <https://github.com/pyparsing/pyparsing> |
| python-dateutil | Apache-2.0 / BSD-3-Clause | <https://github.com/dateutil/dateutil> |
| six | MIT | <https://github.com/benjaminp/six> |
| FreeType (matplotlib · Pillow에 포함) | FreeType License (FTL) | <https://freetype.org/license.html> |
| DejaVu · STIX 글꼴 (matplotlib에 포함) | Bitstream Vera 계열 / STIX Font License | <https://dejavu-fonts.github.io/License.html>, <https://www.stixfonts.org> |
| setuptools | MIT | <https://github.com/pypa/setuptools> |
| standard-aifc, standard-sunau, standard-chunk, audioop-lts (Python 3.13 빌드만) | PSF-2.0 | <https://github.com/youknowone/python-deadlib>, <https://github.com/AbstractUmbra/audioop> |
| Lucide 아이콘 (화면 안 작은 그림 `assets/ui/`) | ISC | `assets/brand/LUCIDE-LICENSE.txt` |
| Pretendard 1.3.9 글꼴 (Kil Hyung-jin) | SIL OFL-1.1 | 전문 `fonts/LICENSE`, 원본 그대로 포함 · <https://github.com/orioncactus/pretendard> |

## 4. LGPL 구성요소와 소스

libsndfile 1.2.2, mpg123 1.32.9, LAME 3.100(세 가지는 `libsndfile_x64.dll` 하나에 들어 있음)과 libsoxr 0.1.3(`soxr_ext.pyd`)은 고치지 않고 씁니다.
이 부품들의 소스는 **실행 파일을 받는 같은 릴리스**의 [SsakSsakChordAnalyzer-1.0.4-lgpl-sources.zip](https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/download/v1.0.4/SsakSsakChordAnalyzer-1.0.4-lgpl-sources.zip)에서 받을 수 있습니다.
묶음에는 원저작자의 소스(함께 묶인 FLAC, Ogg, Vorbis, Opus 포함), DLL 을 만든 vcpkg 빌드 스크립트와 패치, 설정(`libsndfile-binaries`), 파일마다의 SHA256 이 들어 있습니다.

- `libsndfile_x64.dll`: `soundfile` 0.14.0 이 담아 배포하는 파일이며, `bastibe/libsndfile-binaries` 커밋 `a3e6f976`의 파일과 같습니다. vcpkg `2024.12.16`의 포트로 다시 만들 수 있습니다.
- libsoxr: PyPI 의 `soxr` 1.2.0 소스 배포본(`libsoxr/` 폴더)에서 빌드됩니다.

### 바꿔서 다시 만들기

앱의 소스와 빌드 스크립트는 <https://github.com/gyqls051-arch/ssakssak-chord-analyzer>에 있습니다. Windows 와 Python 3.13.6, C/C++ 빌드 도구(Visual Studio)가 필요합니다.

1. `build_exe.bat`을 한 번 실행해 빌드 환경 `.build_venv`를 만듭니다.
2. libsndfile, mpg123, LAME 을 바꾸려면 묶음의 안내(`BUILD.md`)대로 `sndfile.dll`을 새로 만들어 `.build_venv\Lib\site-packages\_soundfile_data\libsndfile_x64.dll`을 바꿉니다.
3. libsoxr 을 바꾸려면 `soxr` 소스를 고친 뒤 `.build_venv\Scripts\python.exe -m pip install --force-reinstall --no-deps <고친 폴더>`로 설치합니다.
4. `build_exe.bat`을 다시 실행합니다.

Windows 배포본은 폴더형입니다. 설치 폴더(또는 무설치 ZIP 을 푼 폴더)의 `_internal\` 안 파일을 호환되는 버전으로 직접 바꿔 넣어도 됩니다(새 설치 파일이 같은 경로의 포장 파일을 덮어쓰며, 설치기는 목록에 없는 파일을 임의로 지우지 않습니다).

이 목적의 교체와 디버깅을 위한 역공학은 제한하지 않습니다.

## 5. 포함하지 않는 것

- **ffmpeg**은 실행 파일에 들어 있지 않습니다. PC에 따로 설치된 경우 audioread가 m4a 등을 읽을 때 사용할 수 있습니다.
- `mido`(MIT)는 개발용 테스트에서만 선택적으로 쓰며 배포 파일에 들어가지 않습니다.
