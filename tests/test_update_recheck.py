"""오래 둔 업데이트 안내에서 '지금 업데이트'를 누르면 조용히 한 번 다시 확인하고 이어 가는지 본다. 네트워크 · 설치는 가짜다."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import publisher_update as pu
import update_controller as uc

LATEST = "9.9.9"


class FakeSession:
    def __init__(self):
        self.started = []

    def start(self, expected=None):
        self.started.append(expected)
        return True


def make(code="ok", busy=lambda: ""):
    ctl = uc.UpdateController("1.0.0", ROOT / "no-such-cache", lambda fn: fn(), busy_reason=busy, run_async=False)
    probes, events = [], []

    class Updater:
        def probe(self, latest):
            probes.append(latest)
            return code

    ctl.updater = lambda: Updater()
    ctl._session = FakeSession()
    ctl.listener = lambda state, info: events.append((state, info))
    return ctl, probes, events


class RecheckTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(uc, "in_app_update_available", lambda: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stale_result_is_rechecked_quietly_and_download_continues(self):
        ctl, probes, events = make("ok")
        ctl._signed[LATEST] = (True, time.time() - 700)
        self.assertEqual(ctl.start(LATEST), "")
        self.assertEqual((probes, ctl._session.started, events), ([LATEST], [LATEST], []))

    def test_fresh_result_starts_at_once(self):
        ctl, probes, _ = make("ok")
        ctl._signed[LATEST] = (True, time.time())
        self.assertEqual(ctl.start(LATEST), "")
        self.assertEqual((probes, ctl._session.started), ([], [LATEST]))

    def test_recheck_that_fails_stops_with_reason_and_never_downloads(self):
        for code in ("no_channel", "not_ready", "bad_signature", "offline"):
            with self.subTest(code):
                ctl, probes, events = make(code)
                self.assertEqual(ctl.start(LATEST), "")
                self.assertEqual((probes, ctl._session.started), ([LATEST], []))
                self.assertEqual(events[0][0], "failed")
                self.assertTrue(events[0][1]["message"])
                self.assertIs(ctl.signed_result(LATEST), False)

    def test_recent_failure_is_not_repeated_on_every_click(self):
        ctl, probes, _ = make("ok")
        ctl._signed[LATEST] = (False, time.time())
        self.assertEqual(ctl.start(LATEST), pu.FRIENDLY["no_channel"])
        self.assertEqual((probes, ctl._session.started), ([], []))

    def test_busy_before_or_during_recheck_blocks_the_download(self):
        ctl, probes, _ = make("ok", busy=lambda: "분석하는 중이라")
        self.assertIn("분석", ctl.start(LATEST))
        self.assertEqual(probes, [])
        state = {"busy": ""}
        ctl, probes, events = make("ok", busy=lambda: state["busy"])

        class Late:
            def probe(self, latest):
                state["busy"] = "분석하는 중이라"
                return "ok"
        ctl.updater = lambda: Late()
        self.assertEqual(ctl.start(LATEST), "")
        self.assertEqual(ctl._session.started, [])
        self.assertEqual(events[0][0], "failed")
        self.assertIn("분석", events[0][1]["message"])

    def test_without_public_key_start_never_checks(self):
        ctl, probes, _ = make("ok")
        with mock.patch.object(uc, "in_app_update_available", lambda: False):
            self.assertEqual(ctl.start(LATEST), pu.FRIENDLY["no_channel"])
        self.assertEqual((probes, ctl._session.started), ([], []))


if __name__ == "__main__":
    unittest.main()
