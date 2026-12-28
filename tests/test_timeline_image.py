"""코드 타임라인 이미지: 코드 이름이 보이고, 긴 음원도 그림 크기 한도를 넘지 않는지 확인한다."""

import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_loaded = sys.modules.pop("analyze", None)  # 다른 시험이 넣은 가짜 모듈과 섞이지 않게 한다
import analyze  # noqa: E402
if _loaded is not None:
    sys.modules["analyze"] = _loaded


def draw(segments, duration, name="song.wav"):
    """matplotlib 없이 save_visualization 이 그리는 것을 기록한다."""
    plt, fig, ax = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()
    plt.subplots.return_value = (fig, ax)
    plt.savefig = lambda path, **_options: pathlib.Path(path).write_bytes(b"png")
    package = types.ModuleType("matplotlib")
    package.use, package.pyplot = mock.Mock(), plt
    with mock.patch.dict(sys.modules, {"matplotlib": package, "matplotlib.pyplot": plt}), \
            mock.patch("builtins.print"), tempfile.TemporaryDirectory() as folder:
        ok = analyze.save_visualization(segments, duration, name, str(pathlib.Path(folder) / "song.png"))
    draw.title = ax.set_title.call_args.args[0]
    return ok, plt.subplots.call_args.kwargs["figsize"], [c.args[2] for c in ax.text.call_args_list]


class TimelineImageTest(unittest.TestCase):
    def test_one_chord_per_bar_shows_every_name(self):
        for chords in (("C", "G", "Am", "F"), ("Cmaj7", "G#maj7", "A#m7", "F7")):
            segments = [(chords[i % 4], i * 2.0, i * 2.0 + 2) for i in range(120)]  # 4분, 120 BPM
            ok, _size, names = draw(segments, 240.0)
            self.assertTrue(ok)
            self.assertEqual(names, [c for c, _, _ in segments])

    def test_very_long_audio_stays_within_image_limit(self):
        for hours in (0.6, 2, 10):
            seconds = hours * 3600
            _ok, size, _names = draw([("C", 0.0, seconds)], seconds)
            self.assertLess(max(size) * 150, 65536)

    def test_rows_cover_every_second_once(self):
        segments = [("C", 0.0, 59.0), ("G", 59.0, 130.5), ("Am", 130.5, 150.0)]
        _row_sec, rows = analyze.timeline_rows(segments, 150.0)
        self.assertEqual(rows, [[("C", 0, 59.0), ("G", 59.0, 60)], [("G", 0, 60)],
                                [("G", 0, 10.5), ("Am", 10.5, 30.0)]])
        self.assertEqual(len(analyze.timeline_rows([("C", 0.0, 0.0)], 0.0)[1]), 1)

    def test_dollar_signs_in_the_song_name_are_not_math(self):
        ok, _size, _names = draw([("C", 0.0, 2.0)], 2.0, name="A$AP - $_^_$ 라이브.mp3")
        self.assertTrue(ok)
        self.assertEqual(draw.title, r"코드 타임라인 — A\$AP - \$_^_\$ 라이브.mp3")  # matplotlib 은 \$ 를 글자 $ 로 그린다


if __name__ == "__main__":
    unittest.main()
