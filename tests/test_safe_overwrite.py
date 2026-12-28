"""덮어쓰는 저장이 중간에 실패해도 옛 파일이 남는지 확인한다."""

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


class SafeOverwriteTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "곡_chords.out"
        self.path.write_bytes(b"old")
        printing = mock.patch("builtins.print")
        printing.start()
        self.addCleanup(printing.stop)

    def saves(self, broken):
        """(이름, 저장 실행) 목록. broken 이면 절반만 쓰고 실패한다."""
        def write(f):
            f.write(b"half" if broken else b"new")
            if broken:
                raise OSError(28, "No space left on device")

        def savefig(path, **_options):
            with open(path, "wb") as f:
                write(f)

        midi = types.ModuleType("midiutil")
        midi.MIDIFile = mock.Mock(return_value=mock.Mock(writeFile=write))
        plt = mock.MagicMock(savefig=savefig)
        plt.subplots.return_value = (mock.MagicMock(), mock.MagicMock())
        drawing = types.ModuleType("matplotlib")
        drawing.use, drawing.pyplot = mock.Mock(), plt
        modules = {"midiutil": midi, "matplotlib": drawing, "matplotlib.pyplot": plt}
        lines = ["half", "\ud800"] if broken else ["new"]  # UTF-8로 적을 수 없는 글자에서 멈춘다
        segments = [("C", 0.0, 2.0)]
        return modules, (("문서", lambda: analyze.write_report(lines, str(self.path))),
                         ("MIDI", lambda: analyze.save_midi(segments, str(self.path))),
                         ("이미지", lambda: analyze.save_visualization(segments, 2.0, "a.wav", str(self.path))))

    def test_failed_save_keeps_the_old_file(self):
        modules, saves = self.saves(broken=True)
        for name, save in saves:
            with self.subTest(name), mock.patch.dict(sys.modules, modules):
                try:
                    self.assertFalse(save())
                except (OSError, UnicodeError):
                    pass
                self.assertEqual(self.path.read_bytes(), b"old")
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_finished_save_replaces_the_old_file(self):
        modules, saves = self.saves(broken=False)
        for name, save in saves:
            with self.subTest(name), mock.patch.dict(sys.modules, modules):
                self.path.write_bytes(b"old")
                self.assertTrue(save())
                self.assertEqual(self.path.read_bytes(), b"new")
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()
