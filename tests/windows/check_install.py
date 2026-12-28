"""설치 → 실행 20초 → 닫기 → 다시 실행 → 덮어 설치 → 제거 → 다시 설치를 실제로 해 본다.

python tests/windows/check_install.py --setup <Setup.exe>
"""

import argparse
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import app_window as ui  # noqa: E402

APP = pathlib.Path(os.environ["LOCALAPPDATA"], "Programs", "SsakSsakChordAnalyzer")
EXE = APP / "SsakSsakChordAnalyzer.exe"
QUIET = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]
BAD = []


def say(name, ok, detail=""):
    print(f"[{'OK  ' if ok else 'FAIL'}] {name}  {detail}", flush=True)
    if not ok:
        BAD.append(name)


def install(setup, step):
    log = pathlib.Path(os.environ["RUNNER_TEMP"], "setup.log")
    started = time.time()
    code = subprocess.run([str(setup), *QUIET, f"/LOG={log}"], timeout=400).returncode
    files = sum(1 for p in APP.rglob("*") if p.is_file()) if APP.exists() else 0
    say(step, code == 0 and EXE.is_file(), f"종료 코드 {code}, 파일 {files}개, {time.time() - started:.0f}초")
    if code:
        print(log.read_text("utf-8", "replace")[-3000:])


def start(step, seconds=20):
    started = time.time()
    process = subprocess.Popen([str(EXE)])
    main = ui.wait_window(process.pid, lambda w: w[2] == "TkTopLevel" and w[1], 90)
    shown = time.time() - started
    time.sleep(seconds)
    left = ui.windows(process.pid)
    say(step, bool(main) and process.poll() is None and len(left) == 1,
        f"창 '{main and main[1]}' {shown:.1f}초에 뜸, {seconds}초 뒤 창 {[(w[1], ui.child_texts(w[0])) for w in left]}")
    code = ui.close(process)
    say(f"{step} 닫기", code == 0, f"종료 코드 {code}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", required=True)
    setup = pathlib.Path(parser.parse_args().setup).resolve()
    install(setup, "설치")
    start("첫 실행")
    start("다시 실행", 8)
    install(setup, "덮어 설치")
    start("덮어 설치 뒤 실행", 8)
    remover = next(iter(sorted(APP.glob("unins*.exe"))), None)
    say("제거기 있음", remover is not None, str(remover))
    if remover:
        code = subprocess.run([str(remover), *QUIET[:3]], timeout=300).returncode
        until = time.time() + 60
        while EXE.exists() and time.time() < until:
            time.sleep(1)
        time.sleep(3)
        left = [str(p.relative_to(APP)) for p in APP.rglob("*")][:8] if APP.exists() else []
        say("제거", code == 0 and not EXE.exists() and not left, f"종료 코드 {code}, 남은 것 {left}")
        settings = pathlib.Path(os.environ["LOCALAPPDATA"], "SsakSsakChordAnalyzer")
        print("   설정 폴더 남김:", settings.exists())
    install(setup, "제거 뒤 다시 설치")
    start("다시 설치 뒤 실행", 8)
    print(f"실패 {len(BAD)}: {BAD}")
    sys.exit(bool(BAD))


if __name__ == "__main__":
    main()
