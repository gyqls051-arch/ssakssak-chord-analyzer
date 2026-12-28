"""샘플레이트가 아주 높거나 낮은 음원도 멈추거나 실패하지 않고 분석하는지 확인한다."""

import pathlib
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_loaded = sys.modules.pop("analyze", None)  # 다른 시험이 넣은 가짜 모듈과 섞이지 않게 한다
import analyze  # noqa: E402
if _loaded is not None:
    sys.modules["analyze"] = _loaded
import numpy as np  # noqa: E402


class AudioEdgeCaseTest(unittest.TestCase):
    def test_beat_tracking_of_high_rate_audio_is_quick(self):
        frame_rate, bpm = 192000 / 512, 70.0
        envelope = np.random.default_rng(0).random(int(frame_rate * 90)) * 0.1
        beats = (np.arange(0.5, 89, 60 / bpm) * frame_rate).astype(int)
        envelope[beats] += 5
        started = time.perf_counter()
        found = analyze._track_beats_dp(envelope, bpm, frame_rate)
        self.assertLess(time.perf_counter() - started, 6)
        self.assertGreaterEqual(len(found), len(beats) - 2)  # 맨 앞뒤 비트는 잘라 낼 수 있다
        self.assertLessEqual(max(np.abs(beats - frame).min() for frame in found), 1)

    def analyzed_rate(self, rate):
        """음원의 샘플레이트가 rate 일 때 크로마를 뽑는 샘플레이트."""
        class Reached(Exception):
            pass

        engine = mock.Mock()
        engine.load.return_value = (np.zeros(rate, dtype=np.float32), rate)
        engine.resample.side_effect = lambda y, orig_sr, target_sr: np.zeros(target_sr, dtype=np.float32)
        engine.get_duration.return_value = 1.0
        with tempfile.TemporaryDirectory() as folder:
            song = pathlib.Path(folder) / "녹음.wav"
            song.write_bytes(b"RIFF")
            with mock.patch.object(analyze, "librosa", engine), mock.patch("builtins.print"), \
                    mock.patch.object(analyze, "make_numba_cache_optional"), \
                    mock.patch.object(analyze, "extract_enhanced_chroma", side_effect=Reached) as extract:
                self.assertRaises(Reached, analyze.analyze, str(song))
        return extract.call_args.args[1]

    def test_phone_recording_is_raised_above_the_chroma_limit(self):
        # librosa 의 CQT 크로마는 C1 에서 7옥타브까지 보므로 절반(나이퀴스트)이 이보다 낮으면 오류를 낸다
        top_note = 440 * 2 ** ((24 - 69) / 12) * 2 ** 7
        for rate in (6000, 8000, 11025, 16000, 22050, 44100, 44099, 192000):
            with self.subTest(rate):
                self.assertGreater(self.analyzed_rate(rate) / 2, top_note)

    def test_two_equally_common_chord_lengths_give_no_warning(self):
        noise = np.random.default_rng(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # 경고 글은 결과의 '글로 보기'에 그대로 섞인다
            tempo = analyze.choose_tempo(120.0, noise.random(3000), noise.random(3000), 22050 / 512,
                                         np.array([2.0, 2.0, 4.0, 4.0]))
        self.assertGreater(tempo, 0)


if __name__ == "__main__":
    unittest.main()
