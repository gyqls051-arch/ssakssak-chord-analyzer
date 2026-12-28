"""MIDI 로 저장할 때 같은 길이의 코드가 곡의 첫 박 위치와 상관없이 같은 박 수로 적히는지 확인한다."""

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


def saved_beats(segments, bpm):
    """midiutil 없이 save_midi 가 적는 코드마다의 (시작 박, 길이)."""
    midi = types.ModuleType("midiutil")
    midi.MIDIFile = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"midiutil": midi}), mock.patch("builtins.print"), \
            tempfile.TemporaryDirectory() as folder:
        assert analyze.save_midi(segments, str(pathlib.Path(folder) / "곡.mid"), tempo_bpm=bpm)
    notes = [c.kwargs for c in midi.MIDIFile.return_value.addNote.call_args_list]
    return list(dict.fromkeys((n["time"], n["duration"]) for n in notes))


class MidiGridTest(unittest.TestCase):
    def test_four_beat_chords_stay_four_beats_for_any_first_beat(self):
        frame = 512 / 22050  # 코드 경계는 이 간격으로만 잡힌다
        for bpm in (90.0, 120.0, 150.0):
            bar = 240 / bpm
            for step in range(20):
                first = step / 20 * 60 / bpm
                times = [round((first + i * bar) / frame) * frame for i in range(33)]
                segments = [("CGAF"[i % 4], times[i], times[i + 1]) for i in range(32)]
                with self.subTest(bpm=bpm, first=first):
                    beats = saved_beats(segments, bpm)
                    self.assertEqual({length for _start, length in beats}, {4})
                    self.assertEqual([start - beats[0][0] for start, _length in beats], list(range(0, 128, 4)))

    def test_chords_read_half_a_beat_off_go_back_to_the_bar(self):
        # 110 BPM 보다 느리면 반 박 단위로 읽어 몇몇 코드가 반 박 일찍(-0.5)이나 늦게(+0.5) 잡힌다
        beat = 60 / 96
        for shift in (-0.5, 0.5):
            for first in (0.0, 0.1, 0.37, 0.5, 0.8):
                off = [shift if i % 3 == 1 else 0 for i in range(24)] + [0]
                jitter = [0.04 * (-1) ** (i // 2) for i in range(25)]
                times = [(first + i * 4 + off[i] + jitter[i] + 1) * beat for i in range(25)]
                segments = [("CGAF"[i % 4], times[i], times[i + 1]) for i in range(24)]
                with self.subTest(shift=shift, first=first):
                    beats = saved_beats(segments, 96.0)
                    self.assertEqual({(b[0] - a[0]) for a, b in zip(beats[1:], beats[2:])}, {4})

    def test_chords_on_the_grid_are_not_moved(self):
        self.assertEqual(saved_beats([("C", 0.05, 1.98), ("G", 1.98, 4.03)], 120.0), [(0, 4), (4, 4)])
        self.assertEqual(saved_beats([("C", 0.0, 2.0)], 120.0), [(0, 4)])


if __name__ == "__main__":
    unittest.main()
