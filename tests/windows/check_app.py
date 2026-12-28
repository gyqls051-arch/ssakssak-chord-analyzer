"""설치된 실행 파일을 사람처럼 쓴다: 파일 넘기기, 단추 누르기, 저장 창, 끌어다 놓기. 저장된 파일을 열어 확인한다.

python tests/windows/check_app.py --source <같은 판의 소스 폴더: 단추 자리를 재는 데 쓴다>
"""

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import app_window as ui  # noqa: E402
import songs  # noqa: E402
from check_songs import beat_scores  # noqa: E402
from outputs import midi_chords, read_midi, read_report  # noqa: E402

LOCAL = pathlib.Path(os.environ["LOCALAPPDATA"])
EXE = LOCAL / "Programs" / "SsakSsakChordAnalyzer" / "SsakSsakChordAnalyzer.exe"
CONFIG = LOCAL / "SsakSsakChordAnalyzer"
BAD = []

PROBE = """
import json, os, sys, tkinter as tk
sys.path.insert(0, sys.argv[1])
import gui, ui_kit
ui_kit.prepare_process()
root = tk.Tk()
app = gui.App(root, config_dir=sys.argv[2], start_ipc=False, enable_drop=False, enable_warmup=False,
              startup_files=sys.argv[3:])
def report():
    root.update()
    out = {"size": [root.winfo_width(), root.winfo_height()], "status": app.status_var.get()}
    for name in ("analyze_btn", "doc_btn", "image_btn", "midi_btn", "listen_btn", "view_btn", "cards"):
        w = getattr(app, name)
        if w.winfo_ismapped():
            out[name] = [w.winfo_rootx() - root.winfo_rootx() + w.winfo_width() // 2,
                         w.winfo_rooty() - root.winfo_rooty() + w.winfo_height() // 2, str(w.cget("state")) if name != "cards" else ""]
    print("PROBE" + json.dumps(out)); sys.stdout.flush(); os._exit(0)
root.after(2500, report); root.mainloop()
"""


def say(name, ok, detail=""):
    print(f"[{'OK  ' if ok else 'FAIL'}] {name}  {detail}", flush=True)
    if not ok:
        BAD.append(name)
        ui.shot(name.replace(" ", "_"))


def places(source, *files):
    """같은 설정과 결과로 소스 판을 띄워 단추 자리를 잰다."""
    with tempfile.TemporaryDirectory() as tmp:
        config = pathlib.Path(tmp, "config")
        shutil.copytree(CONFIG, config, ignore=shutil.ignore_patterns("numba-cache", "updates", "instance.json"))
        run = subprocess.run([sys.executable, "-c", PROBE, str(source), str(config), *map(str, files)],
                             capture_output=True, text=True, encoding="utf-8", timeout=90)
    line = next((x for x in run.stdout.splitlines() if x.startswith("PROBE")), None)
    if not line:
        raise RuntimeError(run.stderr[-1500:])
    return json.loads(line[5:])


def recent():
    try:
        data = json.loads((CONFIG / "recent.json").read_text("utf-8"))
    except (OSError, ValueError):
        return []
    return next((v for v in data.values() if isinstance(v, list)), []) if isinstance(data, dict) else data


def wait_entry(path, seconds=240):
    until = time.time() + seconds
    while time.time() < until:
        for entry in recent():
            if os.path.normcase(entry.get("path") or entry.get("input") or "") == os.path.normcase(str(path)):
                return entry
        time.sleep(0.5)
    return None


def judge(step, entry, song, truth, started):
    if entry is None:
        say(step, False, f"결과가 저장되지 않음. 최근 분석 {[str(e)[:200] for e in recent()]}")
        return
    exact, triad, _ = beat_scores([tuple(s) for s in entry["segments"]], truth, 60 / song["bpm"])
    say(step, triad >= 0.8 and abs(entry["tempo"] / song["bpm"] - 1) < 0.02,
        f"코드 {exact:.0%} 장단 {triad:.0%}, 조성 {song['key']} → {entry.get('key_label') or entry['key']}, "
        f"BPM {song['bpm']} → {entry['tempo']:.2f}, {time.time() - started:.0f}초")


def save_with(process, main, spot, ext, stem, folder):
    ui.click(main, *spot[:2])
    dialog = ui.wait_window(process.pid, lambda w: w[2] == "#32770", 15)
    if not dialog:
        print("   저장 창이 안 뜸:", ui.windows(process.pid))
        return None
    time.sleep(1.5)
    print("   저장 창:", dialog[1], "저장 단추 누름:", ui.press(dialog[0], "Save"))
    out = folder / f"{stem}_chords{ext}"
    until = time.time() + 60
    while not out.exists() and time.time() < until:
        time.sleep(0.3)
    time.sleep(1)
    extra = [w for w in ui.windows(process.pid) if w[2] != "TkTopLevel" or w[0] != main]
    if extra:
        print("   남은 창:", [(w[1], w[2], ui.child_texts(w[0])[:6]) for w in extra])
    return out if out.exists() else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    source = pathlib.Path(parser.parse_args().source).resolve()
    shutil.rmtree(CONFIG, ignore_errors=True)
    folder = pathlib.Path(tempfile.mkdtemp(prefix="내 노래 모음 "))
    made = {}
    for stem, name in (("봄날의 노래 (데모)", "C장조 팝"), ("두 번째 곡", "Eb장조 발라드"), ("끌어온 곡", "F샵단조 댄스")):
        song = songs.SONGS[name]
        y, truth = songs.make(**song)
        path = folder / f"{stem}.{song['ext']}"
        songs.write(str(path), y)
        made[stem] = (path, song, truth)

    first, song, truth = made["봄날의 노래 (데모)"]
    started = time.time()
    process = subprocess.Popen([str(EXE), str(first)], env={**os.environ, "SSAK_CHORD_AUTO_ANALYZE": "1"})
    window = ui.wait_window(process.pid, lambda w: w[2] == "TkTopLevel" and w[1], 90)
    entry = wait_entry(first, 150)
    judge("설치된 앱에서 첫 분석 (한글 폴더·이름)", entry, song, truth, started)
    if entry is None:
        print("   창:", ui.windows(process.pid), "설정 폴더:", sorted(p.name for p in CONFIG.glob("*")))
        process.kill()
        sys.exit(1)
    main_window = window[0]
    time.sleep(2)
    print("   창:", ui.windows(process.pid), ui.rect(main_window))
    spots = places(source)
    print("   단추 자리:", spots)
    stem = first.stem

    txt = save_with(process, main_window, spots["doc_btn"], ".txt", stem, folder)
    report = read_report(txt) if txt else None
    say("앱에서 문서 저장", bool(report and report["segments"]),
        report and f"코드 {len(report['segments'])}줄, BPM {report['bpm']}, 조성 {report['key']}")
    png = save_with(process, main_window, spots["image_btn"], ".png", stem, folder)
    if png:
        from PIL import Image
        with Image.open(png) as image:
            image.load()
            say("앱에서 이미지 저장", image.width >= 1200, f"{image.size} {len(image.convert('RGB').getcolors(1 << 24))}색")
    else:
        say("앱에서 이미지 저장", False)
    mid = save_with(process, main_window, spots["midi_btn"], ".mid", stem, folder)
    midi = read_midi(mid) if mid else None
    say("앱에서 MIDI 저장", bool(midi and midi["notes"]),
        midi and f"템포 {midi['tempo']:.2f}, 조표 {midi['key']}, 코드 {len(midi_chords(midi))}개, "
                 f"길이(박) {[e - s for s, e, _, _ in midi_chords(midi)]}")

    probe = """
import ctypes, time
w, h, t = ctypes.WinDLL("winmm"), ctypes.c_void_p(), time.time()
code = w.midiOutOpen(ctypes.byref(h), ctypes.c_uint(0xFFFFFFFF), None, None, 0)
print("열기", code, f"{time.time() - t:.1f}초", flush=True)
if code == 0:
    print("소리 보내기", w.midiOutShortMsg(h, 0x403C90), "닫기", w.midiOutReset(h), w.midiOutClose(h), flush=True)
    print("닫힌 뒤 보내기", w.midiOutShortMsg(h, 0x403C90))
"""
    try:
        direct = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, encoding="utf-8",
                                timeout=15).stdout.strip().replace("\n", " / ")
    except subprocess.TimeoutExpired as late:
        direct = f"15초 넘게 멈춤 {late.stdout or ''}"
    print("[참고] 앱 없이 MIDI 출력을 직접 열면:", direct)
    timeline = """
import sys, time
sys.path.insert(0, sys.argv[1])
import chord_player
p = chord_player.ChordPlayer([("C", 0, 2), ("G", 2, 4)], tempo=120, notes_fn=lambda c: [60, 64, 67])
p.play()
for _ in range(10):
    time.sleep(0.5)
    print(p.is_playing(), p.current_index(), repr(p.error), end=" | ")
"""
    print("[참고] 재생기만 따로 5초:", subprocess.run([sys.executable, "-c", timeline, str(source)], capture_output=True,
                                              text=True, encoding="utf-8", timeout=60).stdout)
    from PIL import ImageChops, ImageGrab

    def cards():
        left, top, width, height = ui.rect(main_window)
        return ImageGrab.grab((left, top + 180, left + width - 30, top + height - 130)).convert("RGB")
    # 방금 분석한 화면에서는 [글로 보기] 다음에 [코드 듣기] 가 온다. 최근 분석을 불러온 화면(자리를 잰 곳)과 순서가 반대다
    listen = max(spots["listen_btn"], spots["view_btn"])[:2]
    ui.user32.SetCursorPos(2, 2)
    time.sleep(0.5)
    still = [cards()]
    ui.click(main_window, *listen)
    ui.user32.SetCursorPos(2, 2)
    for wait in (1, 2, 2):
        time.sleep(wait)
        still.append(cards())
    extra = [w for w in ui.windows(process.pid) if w[0] != main_window]
    moved = [ImageChops.difference(x, y).getbbox() for x, y in zip(still, still[1:])]
    ui.shot("listen")
    devices = ui.ctypes.WinDLL("winmm").midiOutGetNumDevs()
    print(f"[참고] 코드 듣기: 이 PC 의 MIDI 출력 {devices}개, 새 창 {[w[1] for w in extra]}, 듣는 동안 카드 표시가 바뀐 자리 {moved}")
    if not direct.startswith("열기 0 "):
        say("소리 장치를 못 여는 PC 에서 코드 듣기를 누르면 안내 창", [w[1] for w in extra] == ["코드 듣기"], str(extra))
    else:
        say("코드 듣기 (카드 따라가기, 소리는 못 들음)", not extra and all(moved), "1초·3초·5초 화면을 견줌")
    if not extra:
        ui.click(main_window, *listen)
        time.sleep(1)
    for w in extra:
        ui.front(w[0])
        ui.key(0x1B)
        time.sleep(0.5)

    second, song, truth = made["두 번째 곡"]
    code = subprocess.run([str(EXE), str(second)], timeout=90).returncode
    time.sleep(2)
    say("열려 있을 때 파일을 넘기면 두 번째 앱은 끝남", code == 0 and process.poll() is None, f"종료 코드 {code}")
    spots = places(source, second)
    started = time.time()
    ui.click(main_window, *spots["analyze_btn"][:2])
    judge("넘긴 파일을 [분석 시작] 으로 분석", wait_entry(second, 60), song, truth, started)
    time.sleep(2)

    third, song, truth = made["끌어온 곡"]
    ui.drop(main_window, [third])
    time.sleep(2)
    spots = places(source, third)
    started = time.time()
    ui.click(main_window, *spots["analyze_btn"][:2])
    judge("끌어다 놓은 파일 분석", wait_entry(third, 60), song, truth, started)
    time.sleep(2)

    code = ui.close(process)
    say("닫기", code == 0, f"종료 코드 {code}")
    say("최근 분석 3개 남음", len(recent()) == 3, f"{len(recent())}개")
    left = sorted(p.name for p in folder.iterdir() if p.name.startswith(".ssak-"))
    say("임시 파일 안 남김", not left, str(left))
    print(f"실패 {len(BAD)}: {BAD}")
    sys.exit(bool(BAD))


if __name__ == "__main__":
    main()
