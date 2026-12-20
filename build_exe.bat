@echo off
REM Build the GUI program (dist folder) from gui.py + analyze.py
REM Usage: double-click or run "build_exe.bat" in this folder.
REM Requires: Python 3 on PATH. Takes several minutes.

cd /d "%~dp0"

echo [1/4] Creating build venv...
python -m venv .build_venv || goto :error

echo [2/4] Installing dependencies (this takes a while)...
.build_venv\Scripts\python.exe -m pip install --quiet --upgrade pip || goto :error
.build_venv\Scripts\python.exe -m pip install --quiet -r requirements.txt -c requirements-release.txt pyinstaller==6.21.0 pytest==8.4.2 || goto :error

echo [3/4] Running tests...
.build_venv\Scripts\python.exe test_analyze.py || goto :error
.build_venv\Scripts\python.exe -m unittest discover -s tests || goto :error
.build_venv\Scripts\python.exe -m pytest tests\test_publisher_update.py tests\test_publisher_sign.py -q -p no:cacheprovider || goto :error

echo [4/4] Collecting licenses and building GUI exe...
.build_venv\Scripts\python.exe scripts\collect_licenses.py --output dist\THIRD_PARTY_LICENSES_FULL.txt --extra assets\brand\LUCIDE-LICENSE.txt --extra fonts\LICENSE --extra licenses\PYTHON-WINDOWS.txt --extra licenses\PYTHON-INCORPORATED.txt --extra licenses\AUDIO-LIBRARIES.txt || goto :error
.build_venv\Scripts\python.exe -m PyInstaller --noconfirm --onedir --windowed --version-file version_info.txt --icon "assets/brand/app.ico" --add-data "assets/brand;assets/brand" --add-data "assets/ui;assets/ui" --add-data "fonts;fonts" --add-data "dist/THIRD_PARTY_LICENSES_FULL.txt;." --name "SsakSsakChordAnalyzer" ^
  --collect-all librosa --collect-all soundfile --collect-all audioread ^
  --hidden-import matplotlib.backends.backend_agg gui.py || goto :error
.build_venv\Scripts\python.exe scripts\make_keep_list.py dist\SsakSsakChordAnalyzer || goto :error

echo.
echo Build OK: dist\SsakSsakChordAnalyzer\SsakSsakChordAnalyzer.exe  (build the installer with ISCC.exe installer.iss)
echo (You can rename it and delete .build_venv / build folders to save space.)
pause
exit /b 0

:error
echo.
echo BUILD FAILED. See messages above.
pause
exit /b 1
