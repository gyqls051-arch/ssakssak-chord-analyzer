"""설정·캐시 폴더에 쓸 수 없는 PC, 최근 분석 비우기와 종료 순서의 회귀 테스트. 임시 폴더만 쓴다."""
import getpass
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_review_regressions import TempAppTest, analyze_file, gui, ssak_update  # noqa: E402
from test_persistence_and_updates import ROOT, _sample_result, fake_analyze  # noqa: E402


def deny_new_files(case, folder: Path):
    """폴더는 보이지만 파일을 만들 수 없게 한다. 시험이 끝나면 되돌린다."""
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        if os.geteuid() == 0:
            case.skipTest("root 는 권한 시험을 할 수 없음")
        folder.chmod(0o555)
        case.addCleanup(folder.chmod, 0o755)
        return
    user = f"{os.environ.get('USERDOMAIN', '.')}\\{getpass.getuser()}"
    subprocess.run(["icacls", str(folder), "/deny", f"{user}:(WD,AD)"], check=True, capture_output=True)
    case.addCleanup(subprocess.run, ["icacls", str(folder), "/remove:d", user], check=True, capture_output=True)


def pump(app, until, seconds=5):
    """화면을 돌리며 조건을 기다린다."""
    deadline = time.monotonic() + seconds
    while not until() and time.monotonic() < deadline:
        if not app._closed:
            app.root.update()
        time.sleep(0.01)
    return until()


class UnwritableConfigTest(TempAppTest):
    def test_app_opens_quickly_and_tells_once(self):
        deny_new_files(self, self.cfg)
        started = time.monotonic()
        with mock.patch.object(gui.App, "dialog") as dialog:
            app, _ = self.open_app(start_ipc=True)
            app._drain_queues()
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(dialog.call_count, 1)
            self.assertIn("저장할 수 없습니다", dialog.call_args.args[1])
            self.assertIn(str(self.cfg), dialog.call_args.args[2])

            # 저장은 안 돼도 분석은 되고, 설정을 바꿔도 멈추지 않는다
            started = time.monotonic()
            analyze_file(app, self.song("a.wav"))
            self.assertTrue(app.result["segments"])
            app.status_var.set("")
            app.on_toggle_sevenths()
            self.assertIn("저장하지 못했습니다", app.status_var.get())
            app.quit()
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(dialog.call_count, 1)
        self.assertEqual(list(self.cfg.iterdir()), [])

    def test_update_settings_do_not_hang(self):
        deny_new_files(self, self.cfg)
        app, _ = self.open_app()
        started = time.monotonic()
        for action in (app.on_toggle_auto_update, app.clear_update_suppression, app._snooze_updates,
                       lambda: app._skip_update_version("9.0.0")):
            app.status_var.set("")
            action()
            self.assertIn("못", app.status_var.get())
        self.assertLess(time.monotonic() - started, 5)

    def test_every_update_setting_is_checked_before_saving(self):
        # ssak_update 는 공용 사본이라 고치지 않는다. 저장 함수는 모두 _save_update_prefs 를 거쳐야 한다
        source = (ROOT / "gui.py").read_text(encoding="utf-8")
        for name in ("set_auto_check_enabled", "clear_alert_suppression", "snooze_update_alerts", "skip_update_version"):
            self.assertIn(f"ssak_update.{name}, ", source)
            self.assertNotIn(f"ssak_update.{name}(", source)
        self.assertNotIn("tempfile.mk", source.replace("tempfile.mkstemp 는", ""))

    def test_writable_config_has_no_notice(self):
        with mock.patch.object(gui.App, "dialog") as dialog:
            app, _ = self.open_app()
            app._drain_queues()
        dialog.assert_not_called()
        self.assertEqual(list(self.cfg.iterdir()), [])  # 시험 파일을 남기지 않는다

    def test_name_collision_is_retried_but_bounded(self):
        with mock.patch.object(gui.secrets, "token_hex", side_effect=["a", "a", "b"]):
            first, _ = gui._create_temp_file(self.dir, "x.")
            second, name = gui._create_temp_file(self.dir, "x.")
        os.close(first)
        os.close(second)
        self.assertTrue(name.endswith("x.b.tmp"))
        with mock.patch.object(gui.secrets, "token_hex", return_value="a"), self.assertRaises(FileExistsError):
            gui._create_temp_file(self.dir, "x.")


class ClearHistoryTest(TempAppTest):
    def app_with_history(self):
        app, _ = self.open_app()
        analyze_file(app, self.song("a.wav"))
        self.assertTrue(pump(app, lambda: app._last_recent_save["done"].is_set()))
        app._drain_queues()
        app.dialog = mock.Mock()
        return app

    def saved(self):
        return gui.load_recent_analyses(self.cfg / "recent.json")

    def slow_save(self, seconds, error=None):
        real = gui.save_recent_analyses

        def save(path, entries):
            time.sleep(seconds)
            if error:
                raise error
            return real(path, entries)
        patcher = mock.patch.object(gui, "save_recent_analyses", side_effect=save)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_read_only_history_is_never_reported_as_cleared(self):
        app = self.app_with_history()
        self.lock_config()
        app.clear_recent_analyses()
        self.assertIn("비우지 못했습니다", app.status_var.get())
        app._drain_queues()  # 뒤늦게 온 완료 알림이 실패 문구를 성공으로 덮으면 안 된다
        self.assertIn("비우지 못했습니다", app.status_var.get())
        self.assertEqual(len(app.recent_combo["values"]), 1)
        self.assertEqual(len(self.saved()), 1)

    def test_slow_failure_is_reported_and_list_returns(self):
        app = self.app_with_history()
        self.slow_save(0.4, PermissionError("read-only"))
        app.clear_recent_analyses()
        self.assertIn("비우는 중", app.status_var.get())
        self.assertTrue(pump(app, lambda: "못했습니다" in app.status_var.get()))
        self.assertEqual(len(app._recent), 1)

    def test_unexpected_error_does_not_leave_clearing_forever(self):
        app = self.app_with_history()
        self.slow_save(0, ValueError("boom"))
        app.clear_recent_analyses()
        self.assertIn("비우지 못했습니다", app.status_var.get())

    def test_closing_right_after_clear_waits_until_it_is_on_disk(self):
        app = self.app_with_history()
        self.slow_save(2.0)  # 예전에는 1.5초만 기다리고 닫혔다
        app.clear_recent_analyses()
        app.on_close()
        self.assertFalse(app._closed)
        self.assertEqual(len(self.saved()), 1)
        self.assertTrue(pump(app, lambda: app._closed))
        self.assertEqual(self.saved(), [])
        app.dialog.assert_not_called()

    def test_closing_tells_when_clear_failed(self):
        app = self.app_with_history()
        self.slow_save(0.4, PermissionError("read-only"))
        app.clear_recent_analyses()
        app.on_close()
        self.assertTrue(pump(app, lambda: app.dialog.called))
        self.assertFalse(app._closed)
        _title, heading, _body, buttons = app.dialog.call_args.args
        self.assertIn("비우지 못했습니다", heading)
        dict(buttons)["그대로 종료하기"]()
        self.assertTrue(app._closed)

    def test_closing_gives_up_waiting_and_asks(self):
        app = self.app_with_history()
        app.QUIT_WAIT_SECONDS = 0.2
        self.slow_save(1.5)
        app.clear_recent_analyses()
        app.on_close()
        self.assertTrue(pump(app, lambda: app.dialog.called, 1))
        self.assertIn("아직 끝나지 않았습니다", app.dialog.call_args.args[1])
        self.assertTrue(pump(app, lambda: app._last_recent_save["done"].is_set()))

    def test_known_failure_does_not_block_closing(self):
        app = self.app_with_history()
        self.lock_config()
        app.clear_recent_analyses()
        app.on_close()
        self.assertTrue(app._closed)
        app.dialog.assert_not_called()


class AmbiguousKeyTest(TempAppTest):
    LABEL = "C Major 또는 A Minor"

    def test_label_is_shown_saved_and_exported(self):
        result = {**_sample_result("a.wav"), "key_label": self.LABEL}
        app, _ = self.open_app()
        analyze_file(app, self.song("a.wav"), result)
        self.assertIn(self.LABEL, app.result_banner_var.get())
        self.assertIn(self.LABEL, app.recent_combo["values"][0])
        app.quit()

        app, _ = self.open_app()
        self.assertIn(f"추정 조성: {self.LABEL}", app.text.get("1.0", "end"))
        self.assertEqual(app.result["key"], "C Major")
        fake_analyze.save_visualization = mock.Mock(return_value=True)
        fake_analyze.save_midi = mock.Mock(return_value=True)
        self.addCleanup(delattr, fake_analyze, "save_visualization")
        self.addCleanup(delattr, fake_analyze, "save_midi")
        app._ask_save_path = lambda *a: str(self.dir / "out")
        for export in (app.export_image, app.export_midi):
            export()
            self.assertTrue(pump(app, lambda: not app.exporting))
        self.assertEqual(fake_analyze.save_visualization.call_args.kwargs["key_label"], self.LABEL)
        self.assertEqual(fake_analyze.save_midi.call_args.kwargs["key"], "C Major")

    def test_history_saved_by_older_version_still_shows_its_key(self):
        entry = gui.build_recent_entry("C:/a.wav", _sample_result("a.wav"), True)
        raw = gui._serialize_recent_entry(entry)
        del raw["key_label"]
        old = gui._sanitize_recent_entry(raw)
        self.assertIn("추정 조성: C Major  (", gui.format_result_text(old))


class FailureReasonTest(unittest.TestCase):
    def test_cache_problem_is_not_blamed_on_the_song(self):
        for raw in ("RuntimeError: cannot cache function '__o_fold': no locator available for file 'notation.py'",
                    "[오류] 오디오 로드 실패: cannot cache function 'x': no locator available",
                    "OSError: [Errno 28] No space left on device"):
            cause, action = gui.explain_failure(raw)
            self.assertNotIn("손상", cause)
            self.assertIn("폴더", cause)
            self.assertIn("공간", action)


if __name__ == "__main__":
    unittest.main()
