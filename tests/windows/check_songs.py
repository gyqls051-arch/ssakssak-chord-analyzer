"""알고 있는 노래를 분석해 맞은 비율을 재고, 내보낸 문서·MIDI·이미지를 열어 확인한다.

python tests/windows/check_songs.py --app <analyze.py 가 있는 폴더>
"""

import argparse
import contextlib
import io
import os
import pathlib
import sys
import tempfile
import time
import traceback

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import songs  # noqa: E402
from outputs import midi_chords, read_midi, read_report  # noqa: E402

BAD = []
GRID = []


def say(name, ok, detail=""):
    print(f"[{'OK  ' if ok else 'FAIL'}] {name}  {detail}", flush=True)
    if not ok:
        BAD.append(name)


def beat_scores(segments, truth, beat):
    """(코드 이름까지 맞은 비율, 7음을 빼고 장·단까지 맞은 비율, 뿌리음만 맞은 비율) — 박마다 가운데에서 잰다."""
    exact = triad = root = count = 0
    for name, start, end in truth:
        for b in range(round((end - start) / beat)):
            at = start + (b + 0.5) * beat
            got = next((c for c, s, e in segments if s <= at < e), "N.C.")
            count += 1
            exact += songs.same(got, name)
            triad += songs.same(got, name, triads_only=True)
            root += got != "N.C." and songs.parse(got)[0] == songs.parse(name)[0]
    return exact / count, triad / count, root / count


def tempo_word(got, want):
    for ratio, word in ((1, "맞음"), (2, "두 배"), (0.5, "절반"), (1.5, "1.5배"), (2 / 3, "2/3배"), (0.75, "3/4배"),
                        (4 / 3, "4/3배"), (3, "세 배"), (1 / 3, "1/3배")):
        if abs(got / want / ratio - 1) < 0.02:
            return word
    return "틀림"


def key_word(result, want):
    def split(k):
        root, quality = k.split()
        return songs.NOTE[root], quality
    got, want = split(result["key"]), split(want)
    if got == want:
        return "맞음"
    label = [split(k) for k in result.get("key_label", result["key"]).split(" 또는 ")]
    return "둘 중 하나" if want in label else "틀림"


def on_bar(starts, chord_beats):
    """코드가 시작하는 박 가운데 코드 길이의 격자에 놓인 비율 (첫 코드는 0초에서 시작하므로 뺀다)."""
    marks = [round(s) % chord_beats for s in starts[1:]]
    return max(marks.count(m) for m in set(marks)) / len(marks) if marks else 1.0


def drawn_names(analyze, segments, duration, source, png, label):
    """그림을 저장하면서 칸 안에 적힌 코드 이름을 함께 센다."""
    from unittest import mock
    from matplotlib.axes import Axes
    names, real = [], Axes.text

    def text(self, x, y, s, *args, **kwargs):
        names.append(s)
        return real(self, x, y, s, *args, **kwargs)
    with mock.patch.object(Axes, "text", text):
        ok = analyze.save_visualization(segments, duration, source, png, key_label=label)
    # 두 줄에 걸친 코드는 이름이 줄마다 한 번씩 나오므로 하나로 센다
    return ok, [n for i, n in enumerate(names) if i == 0 or n != names[i - 1]]


def check_exports(analyze, result, source, folder, truth, bpm, chord_beats):
    stem = os.path.splitext(os.path.basename(source))[0]
    label = result.get("key_label", result["key"])
    segments = result["segments"]

    txt = os.path.join(folder, f"{stem}_chords.txt")
    ok = analyze.write_report(list(result["report_lines"]), txt)
    report = read_report(txt)
    same = [c for _, _, c in report["segments"]] == [c for c, _, _ in segments]
    clean = "Warning" not in report["text"] and "Traceback" not in report["text"]
    say(f"문서 {stem}", bool(ok) and same and clean and abs(report["bpm"] - result["tempo"]) < 0.06
        and report["key"] == label, f"코드 {len(report['segments'])}줄 BPM {report['bpm']} 조성 {report['key']}")

    mid = os.path.join(folder, f"{stem}_chords.mid")
    ok = analyze.save_midi(segments, mid, tempo_bpm=result["tempo"], key=result["key"])
    midi = read_midi(mid)
    chords = midi_chords(midi)
    want = [(songs.parse(c)[0], frozenset(songs.QUALITY[songs.parse(c)[1]])) for c, _, _ in segments if c != "N.C."]
    lengths = [round(e - s, 3) for s, e, _, _ in chords]
    say(f"MIDI {stem}", bool(ok) and [(r, q) for _, _, r, q in chords] == want
        and abs(midi["tempo"] / (result["tempo"] or 60) - 1) < 0.001 and midi["key"] is not None,
        f"코드 {len(chords)}개 템포 {midi['tempo']:.2f} 조표 {midi['key']} 악기 {midi['program']} 길이(박) {lengths}")
    grid = on_bar([s for s, _, _, _ in chords], chord_beats)
    GRID.append(grid)
    print(f"[격자] {stem} 마디에 맞게 시작하는 코드 {grid:.0%}")

    from PIL import Image
    png = os.path.join(folder, f"{stem}_chords.png")
    ok, names = drawn_names(analyze, segments, result["duration"], source, png, label)
    with Image.open(png) as image:
        image.load()
        colors = len(image.convert("RGB").getcolors(1 << 24))
        say(f"이미지 {stem}", bool(ok) and image.format == "PNG" and image.width >= 1200 and colors > 20
            and names == [c for c, _, _ in segments],
            f"{image.width}x{image.height}px 색 {colors}가지, 이름이 적힌 코드 {len(names)}/{len(segments)}")


def check_title(analyze, name, folder):
    """그림 제목이 파일 이름 그대로인지, 수식을 끈 matplotlib 이 그린 기준 그림과 비교한다."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from PIL import Image
    png = os.path.join(folder, "title.png")
    segments = [("C", 0.0, 10.0), ("G", 10.0, 20.0)]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            ok = analyze.save_visualization(segments, 20.0, os.path.join(folder, name), png, key_label="C Major")
    except Exception as error:
        plt.close("all")
        say(f"$ 제목 {name}", False, f"저장 실패 {type(error).__name__}: {str(error).strip().splitlines()[0]}")
        return
    made = np.asarray(Image.open(png).convert("L"), dtype=float)
    fig = plt.figure(figsize=(12, 1), dpi=150)
    fig.text(0.5, 0.5, f"코드 타임라인 — {name}", ha="center", va="center", parse_math=False,
              fontsize=plt.rcParams["axes.titlesize"])
    fig.canvas.draw()
    want = np.asarray(fig.canvas.buffer_rgba())[..., :3].mean(axis=2)
    plt.close("all")

    def ink(a):
        ys, xs = np.nonzero(a < 200)
        return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    rows = np.nonzero((made < 200).any(axis=1))[0]
    last = rows[np.nonzero(np.diff(rows) > 3)[0][0]] if (np.diff(rows) > 3).any() else rows[-1]
    made, want = ink(made[:last + 1]), ink(want)
    say(f"$ 제목 {name}", bool(ok) and abs(made.shape[1] - want.shape[1]) <= 3 and abs(made.shape[0] - want.shape[0]) <= 2,
        f"그려진 제목 {made.shape[1]}x{made.shape[0]}px, 글자 그대로면 {want.shape[1]}x{want.shape[0]}px")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True)
    app = pathlib.Path(parser.parse_args().app).resolve()
    sys.path.insert(0, str(app))
    import analyze
    print("분석기:", analyze.__file__)

    table = []
    with tempfile.TemporaryDirectory(prefix="곡분석 확인 ") as folder:
        for name, song in songs.SONGS.items():
            y, truth = songs.make(**song)
            path = os.path.join(folder, f"{name}.{song['ext']}")
            songs.write(path, y, song.get("rate", songs.SR))
            for sevenths in (True, False):  # 앱의 처음 설정은 7th 켜짐
                mode = "7th 켬" if sevenths else "7th 끔"
                log, started = io.StringIO(), time.perf_counter()
                try:
                    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                        result = analyze.analyze(path, use_sevenths=sevenths)
                except (Exception, SystemExit):
                    say(f"분석 {name} ({mode})", False,
                        (log.getvalue() + traceback.format_exc()).strip().splitlines()[-1])
                    table.append((name, mode, None))
                    continue
                took = time.perf_counter() - started
                scores = beat_scores(result["segments"], truth, 60 / song["bpm"])
                tempo, key = tempo_word(result["tempo"], song["bpm"]), key_word(result, song["key"])
                table.append((name, mode, scores, tempo, key))
                print(f"[곡  ] {name} ({mode}, {song['ext']}) 코드 {scores[0]:.0%} / 장단 {scores[1]:.0%} / 뿌리 {scores[2]:.0%}"
                      f" | 조성 {song['key']} → {result.get('key_label', result['key'])} {key}"
                      f" | BPM {song['bpm']} → {result['tempo']:.2f} {tempo} | {took:.1f}초", flush=True)
                print("       정답", song["chords"], "| 앞 9개", " ".join(c for c, _, _ in result["segments"][:9]))
                if "RuntimeWarning" in log.getvalue():
                    say(f"경고 글 {name}", False, "분석 출력에 RuntimeWarning")
                if sevenths:
                    try:
                        with contextlib.redirect_stderr(sys.stdout):
                            check_exports(analyze, result, path, folder, truth, song["bpm"],
                                          song.get("chord_beats", 4))
                    except Exception as error:
                        say(f"내보내기 {name}", False, f"{type(error).__name__}: {error}")
        for name in ("봄날의 노래.mp3", "A$AP $테스트$ 노래.mp3", "A$AP 노래 $5.mp3", "$_^_$ 노래.mp3"):
            check_title(analyze, name, folder)

        from PIL import Image
        for minutes in (4, 60):
            png = os.path.join(folder, "long.png")
            chords = ("Cmaj7", "G#maj7", "A#m7", "F7")
            segments = [(chords[i % 4], i * 2.0, i * 2.0 + 2) for i in range(minutes * 30)]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    ok, names = drawn_names(analyze, segments, minutes * 60.0, "긴 곡.mp3", png, "C Minor")
                Image.MAX_IMAGE_PIXELS = None
                with Image.open(png) as image:
                    say(f"{minutes}분 곡 이미지", bool(ok) and len(names) == len(segments),
                        f"{image.width}x{image.height}px, 이름이 적힌 코드 {len(names)}/{len(segments)}")
            except Exception as error:
                say(f"{minutes}분 곡 이미지", False, f"{type(error).__name__}: {str(error)[:150]}")

    for mode in ("7th 켬", "7th 끔"):
        rows = [r for r in table if r[1] == mode]
        done = [r for r in rows if r[2]]
        mean = [sum(r[2][i] for r in done) / len(done) for i in range(3)]
        print(f"[합계] {mode}: 분석됨 {len(done)}/{len(rows)}, 박 평균 코드 {mean[0]:.1%} 장단 {mean[1]:.1%} 뿌리 {mean[2]:.1%}, "
              f"BPM 맞음 {sum(r[3] == '맞음' for r in done)}, 조성 맞음 {sum(r[4] == '맞음' for r in done)}"
              f" + 둘 중 하나 {sum(r[4] == '둘 중 하나' for r in done)}")
    print(f"[합계] MIDI 에서 마디에 맞게 시작하는 코드 평균 {sum(GRID) / max(1, len(GRID)):.1%}")
    print(f"실패 {len(BAD)}: {BAD}")
    sys.exit(bool(BAD))


if __name__ == "__main__":
    main()
