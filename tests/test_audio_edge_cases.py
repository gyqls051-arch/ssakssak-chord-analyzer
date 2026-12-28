"""샘플레이트가 아주 높거나 낮은 음원도 멈추거나 실패하지 않고 분석하는지 확인한다."""

import pathlib
import sys
import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
