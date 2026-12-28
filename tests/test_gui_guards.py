"""librosa 없이 도는 화면·업데이트·배포 설정 테스트. 창을 띄우거나 네트워크에 접속하지 않는다."""
import collections
import io
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import types
import unittest
from unittest import mock
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ssak_update

fake_analyze = types.ModuleType("analyze")
with mock.patch.dict(sys.modules, {"analyze": fake_analyze}):
    import gui

RELEASES = "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/latest"


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


class Var:
    def __init__(self):
        self.value = ""

    def set(self, value):
        self.value = value


def make_app(running=False):
    """Tk 없이 App의 판단 로직만 쓴다."""
    app = gui.App.__new__(gui.App)
    app.root = mock.Mock()
    app.q, app._update_results = queue.Queue(), queue.Queue()
    app.running, app.exporting, app._closed = running, False, False
    app.result, app.last_input, app.last_saved = {}, "C:/음악/노래.mp3", None
    app._result_id = 0
    app._active_dialog = None
    app._dialog_queue = collections.deque()
    app._cancel = threading.Event()
    app._update_installing = app._update_requested = False
    app._pending_update = None
    app._update = mock.Mock()
    app._ui_calls = queue.Queue()
    app._update.usable_for.return_value = False
    app._update.signed_result.return_value = None
    app._killswitch = None
    app._last_update_info = None
    app._update_target = ""
    app.status_var, app.path_var, app.progress = Var(), Var(), {}
    app.scale = 1.0
    for name in ("open_btn", "analyze_btn", "cancel_btn", "doc_btn", "image_btn", "midi_btn",
                 "folder_btn", "update_btn"):
        setattr(app, name, mock.Mock())
    app.dialog = mock.Mock()
    return app


def labels(app):
    return [label for label, _ in app.dialog.call_args.args[3]]


class SingleInstanceTest(unittest.TestCase):
    def setUp(self):
        self.name = "SsakSsakChordTest." + uuid.uuid4().hex

    def test_second_holder_is_refused_until_release(self):
        first, second = gui.SingleInstance(self.name), gui.SingleInstance(self.name)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_other_process_is_refused(self):
        guard = gui.SingleInstance(self.name)
        self.assertTrue(guard.acquire())
        code = ("import sys,types;sys.modules['analyze']=types.ModuleType('analyze');"
                "import gui;print(gui.SingleInstance(sys.argv[1]).acquire())")

        def child():
            return subprocess.run([sys.executable, "-B", "-c", code, self.name], cwd=ROOT,
                                  capture_output=True, text=True, timeout=60, check=True).stdout.strip()
        try:
            self.assertEqual(child(), "False")
        finally:
            guard.release()
        self.assertEqual(child(), "True")

    def test_main_shows_notice_and_never_builds_app(self):
        with mock.patch.object(gui.SingleInstance, "acquire", return_value=False), \
                mock.patch.object(gui.tk, "Tk") as tk_root, \
                mock.patch.object(gui.ui_kit, "show_notice") as notice, \
                mock.patch.object(gui, "App") as app:
            gui.main()
        app.assert_not_called()
        self.assertIn("이미", notice.call_args.args[1])
        tk_root.return_value.destroy.assert_called_once()
        tk_root.return_value.mainloop.assert_not_called()


class UrlTest(unittest.TestCase):
    def test_allowed(self):
        for url in (
            RELEASES,
            "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases",
            "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/tag/v1.0.2",
            gui.OFFCUT_URL,
            "https://www.offcut.dev",
            "https://www.offcut.dev/",
        ):
            self.assertTrue(gui.is_allowed_url(url), url)

    def test_rejected(self):
        for url in (None, "", "http://www.offcut.dev/", "https://offcut.dev.evil.com/",
                    "https://www.offcut.dev@evil.com/", "https://www.offcut.dev:444/",
                    "https://www.offcut.dev\\@evil.com/", "https://www.offcut.dev/\n",
                    "https://www.offcut.dev/arbitrary", "https://www.offcut.dev/?utm_source=evil",
                    "https://www.offcut.dev/#frag",
                    "javascript:alert(1)", "file:///C:/Windows", "https://github.com/evil/x/releases/latest",
                    "https://github.com/gyqls051-arch/other-repo/releases/latest",
                    RELEASES + "?x=1", RELEASES + "/../../evil", "https://[bad"):
            self.assertFalse(gui.is_allowed_url(url), url)

    def test_release_url_is_strictly_scoped(self):
        self.assertTrue(gui.is_allowed_release_url(RELEASES))
        self.assertTrue(gui.is_allowed_release_url(
            "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases"))
        self.assertTrue(gui.is_allowed_release_url(
            "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/tag/v1.2.3"))
        for bad in (gui.OFFCUT_URL, "https://www.offcut.dev",
                    "https://github.com/gyqls051-arch/other/releases/latest",
                    RELEASES + "/../issues"):
            self.assertFalse(gui.is_allowed_release_url(bad), bad)

    def test_manual_dialog_rejects_offcut_as_release_url(self):
        app = make_app()
        app._on_update_result({"kind": "manual_update", "message": "m", "manual_url": gui.OFFCUT_URL})
        self.assertEqual(labels(app), ["닫기"])

    def test_open_url_never_passes_rejected_address_to_browser(self):
        with mock.patch.object(gui.webbrowser, "open", return_value=True) as browser:
            self.assertFalse(gui.open_url("https://evil.example/"))
            browser.assert_not_called()
            self.assertTrue(gui.open_url(RELEASES))
            browser.assert_called_once_with(RELEASES)


class UpdateTest(unittest.TestCase):
    def test_check_does_not_use_installer_client(self):
        app = make_app()
        with mock.patch.object(ssak_update, "check_for_update") as check:
            app.check_updates()
        self.assertNotIn("client", check.call_args.kwargs)

    def test_page_mode_new_version_opens_release_page_only(self):
        """공개 키가 비어 있는 동안(페이지 열기 방식)에는 내려받기를 시작하지 않고 안내만 한다."""
        for kind in ("new_version", "force_update"):
            app = make_app()
            app._on_update_result({"kind": kind, "latest": "1.99.2", "release_tag": "v1.99.2",
                                   "manual_url": RELEASES})
            app._update.start.assert_not_called()
            self.assertIn("공식 릴리스 페이지 열기", labels(app))
            self.assertNotIn(gui.App.UPDATE_LABEL, labels(app))

    def test_signed_installed_build_offers_update_button(self):
        app = make_app()
        app._update.signed_result.return_value = object()
        app._update.usable_for.return_value = True
        with mock.patch.object(gui, "in_app_update_available", return_value=True):
            app._on_update_result({"kind": "new_version", "latest": "1.99.2", "manual_url": RELEASES})
        self.assertIn(gui.App.UPDATE_LABEL, labels(app))
        dict(app.dialog.call_args.args[3])[gui.App.UPDATE_LABEL]()
        app._update.start.assert_called_once_with("1.99.2")

    def test_unverified_list_falls_back_to_release_page(self):
        app = make_app()
        app._update.signed_result.return_value = object()
        app._update.usable_for.return_value = False
        with mock.patch.object(gui, "in_app_update_available", return_value=True):
            app._on_update_result({"kind": "new_version", "latest": "1.99.2", "manual_url": RELEASES})
        self.assertIn("공식 릴리스 페이지 열기", labels(app))
        self.assertNotIn(gui.App.UPDATE_LABEL, labels(app))
        app._update.start.assert_not_called()

    def test_unknown_signed_list_is_probed_before_dialog(self):
        app = make_app()
        app._update.signed_result.return_value = None
        with mock.patch.object(gui, "in_app_update_available", return_value=True):
            app._on_update_result({"kind": "new_version", "latest": "1.99.2", "manual_url": RELEASES})
        app._update.probe.assert_called_once()
        app.dialog.assert_not_called()

    def test_refused_start_tells_the_reason(self):
        app = make_app()
        app._update.start.return_value = "분석하는 중이라 업데이트를 시작하지 않았어요. 분석이 끝난 뒤에 다시 눌러 주세요."
        app._begin_update("1.99.2")
        self.assertIn("분석하는 중", app.dialog.call_args.args[2])
        self.assertEqual(app.dialog.call_args.args[0], "업데이트를 시작하지 않았어요")

    def test_unknown_or_old_release_does_not_offer_a_download(self):
        for kind, latest in (("error", ""), ("manual_update", gui.APP_VERSION)):
            app = make_app()
            app._on_update_result({"kind": kind, "_manual": True, "latest": latest,
                                   "message": "m", "manual_url": RELEASES})
            text = app.dialog.call_args.args[2]
            self.assertNotIn(".exe", text)
            self.assertNotIn(".zip", text)
            self.assertNotIn("공식 릴리스 페이지 열기", labels(app))
            if kind == "error":
                self.assertEqual(labels(app), ["다시 시도", "닫기"])

    def test_new_release_link_targets_its_tag_without_claiming_a_specific_file(self):
        app = make_app()
        app._on_update_result({"kind": "manual_update", "latest": "1.99.2",
                               "message": "m", "manual_url": RELEASES})
        self.assertNotIn(".exe", app.dialog.call_args.args[2])
        with mock.patch.object(app, "visit") as visit:
            dict(app.dialog.call_args.args[3])["공식 릴리스 페이지 열기"]()
        visit.assert_called_once_with(RELEASES.replace("/latest", "/tag/v1.99.2"))

    def test_missing_metadata_is_not_a_network_failure(self):
        from urllib.error import HTTPError

        for status, reason in ((404, "metadata_unpublished"), (410, "metadata_unpublished"),
                               (503, "server_error")):
            results = []
            exc = HTTPError(gui.VERSION_INFO_URL, status, "unavailable", {}, None)
            with mock.patch.object(ssak_update, "fetch_version_json", side_effect=exc):
                worker = ssak_update.check_for_update(gui.APP_VERSION, gui.VERSION_INFO_URL, results.append)
                worker.join(timeout=3)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["reason"], reason)
            self.assertNotIn("인터넷 연결", results[0]["message"])
            self.assertFalse(results[0]["manual_url"])

    def test_failure_offers_page_and_retry(self):
        app = make_app()
        app._update_installing = True
        app._last_update_info = {"manual_url": RELEASES, "latest": "1.99.2"}
        app._on_update_flow_state("failed", {"code": "hash_mismatch", "message": "받은 파일이 달라요."})
        self.assertFalse(app._update_installing)
        self.assertEqual(labels(app), ["공식 릴리스 페이지 열기", "다시 시도", "닫기"])

    def test_changed_list_rechecks_instead_of_failing(self):
        app = make_app()
        with mock.patch.object(app, "check_updates") as recheck:
            app._on_update_flow_state("failed", {"code": "changed", "message": "x"})
        app._update.forget_signed.assert_called_once()
        recheck.assert_called_once()
        app.dialog.assert_not_called()

    def test_ready_dialog_refusal_reshows_ready_dialog(self):
        app = make_app()
        app._update.confirm_install.return_value = "분석하는 중이라 업데이트를 시작하지 않았어요."
        app._update.last_info = {}
        app._install_update()
        titles = [c.args[0] for c in app.dialog.call_args_list]
        self.assertEqual(titles, ["업데이트를 시작하지 않았어요", "업데이트 준비 완료"])

    def test_busy_reason_covers_analysis_and_saving(self):
        app = make_app()
        self.assertEqual(gui.App._update_busy_reason(app), "")
        app.running = True
        self.assertIn("분석하는 중이라 업데이트를 시작하지 않았어요", gui.App._update_busy_reason(app))
        app.running, app.exporting = False, True
        self.assertIn("파일을 저장하는 중이라 업데이트를 시작하지 않았어요", gui.App._update_busy_reason(app))

    def recent_save_app(self, save):
        """실제 저장 작업자와 실제 업데이트 진행 관리를 쓰는 앱. 디스크에 쓰는 함수만 save 로 바꾼다."""
        import update_controller
        patcher = mock.patch.object(gui, "save_recent_analyses", side_effect=save)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = make_app()
        app._recent_path = ROOT / "no-such-recent.json"
        app._recent_save_worker, app._recent_save_generation = None, 0
        app._update = update_controller.UpdateController(
            "1.0.1", ROOT / "no-such-cache", lambda fn: fn(), busy_reason=app._update_busy_reason, run_async=False)
        app._update.signed_result = mock.Mock(return_value=True)
        app._update._session = mock.Mock()
        available = mock.patch.object(update_controller, "in_app_update_available", return_value=True)
        available.start()
        self.addCleanup(available.stop)
        return app

    def finish_recent_save(self, app):
        self.assertTrue(app._last_recent_save["done"].wait(5))
        self.assertTrue(app._recent_save_worker._thread.is_alive())  # 저장이 끝나도 스레드는 다음 저장을 기다린다

    def record_analysis(self, app):
        app._record_recent_analysis("C:/음악/노래.mp3", {"segments": [("C", 0.0, 1.0)], "duration": 1.0}, True)
        self.addCleanup(app._recent_save_worker.close)
        self.assertIsInstance(app._recent_save_worker, gui._RecentSaveWorker)

    def test_update_starts_when_nothing_was_saved_yet(self):
        app = self.recent_save_app(lambda path, entries: entries)
        app._begin_update("1.99.2")
        app._update._session.start.assert_called_once_with("1.99.2")
        app.dialog.assert_not_called()

    def test_update_is_refused_while_recent_save_is_running(self):
        release = threading.Event()

        def slow_save(path, entries):
            release.wait(10)
            return entries
        app = self.recent_save_app(slow_save)
        self.record_analysis(app)
        self.addCleanup(release.set)  # 실패하더라도 작업자를 닫기 전에 저장을 풀어 준다
        app._begin_update("1.99.2")
        app._update._session.start.assert_not_called()
        self.assertIn("분석 결과를 저장하는 중이라 업데이트를 시작하지 않았어요", app.dialog.call_args.args[2])
        self.assertIn("분석 결과를 저장하는 중이라", app._update.confirm_install())
        self.assertIn("분석 결과를 저장하는 중이라", app._update.resume())

        release.set()
        self.finish_recent_save(app)
        app._begin_update("1.99.2")
        app._update._session.start.assert_called_once_with("1.99.2")

    def test_update_starts_after_recent_save_finished_or_failed(self):
        for save in (lambda path, entries: entries, mock.Mock(side_effect=PermissionError("read-only"))):
            app = self.recent_save_app(save)
            self.record_analysis(app)
            self.finish_recent_save(app)
            app._begin_update("1.99.2")
            app._update._session.start.assert_called_once_with("1.99.2")
            app.dialog.assert_not_called()

    def test_real_controller_refuses_to_start_and_install_while_busy(self):
        import update_controller
        for field, text in (("running", "분석하는 중"), ("exporting", "파일을 저장하는 중")):
            app = make_app()
            setattr(app, field, True)
            controller = update_controller.UpdateController(
                "1.0.1", ROOT / "no-such-cache", lambda fn: fn(), busy_reason=lambda: gui.App._update_busy_reason(app),
                run_async=lambda fn: None)
            self.assertIn(text, controller.start("1.99.2"))
            self.assertIn(text, controller.confirm_install())
            self.assertIn(text, controller.resume())

    def test_outcome_done_and_unfinished_are_announced(self):
        app = make_app()
        app._update.announce_outcome.return_value = "done"
        gui.App._announce_update_outcome(app)
        self.assertIn("업데이트했어요", app.status_var.value)
        app = make_app()
        app._update.announce_outcome.return_value = "unfinished"
        app._update.unfinished = "1.99.2"
        app.root.after.side_effect = lambda ms, fn: fn()
        gui.App._announce_update_outcome(app)
        self.assertEqual(labels(app), ["나중에", "공식 릴리스 페이지 열기", "다시 설치하기"])
        dict(app.dialog.call_args.args[3])["다시 설치하기"]()
        app._update.resume.assert_called_once()

    def test_resume_refusal_tells_the_reason(self):
        app = make_app()
        app._update.resume.return_value = "분석하는 중이라 업데이트를 시작하지 않았어요."
        gui.App._resume_update(app)
        self.assertIn("분석하는 중", app.dialog.call_args.args[2])
        self.assertFalse(app._update_installing)

    def test_untrusted_manual_url_hides_button(self):
        app = make_app()
        app._on_update_result({"kind": "manual_update", "message": "m", "manual_url": "https://evil.example/"})
        self.assertEqual(labels(app), ["닫기"])

    def test_required_version_is_stated(self):
        app = make_app()
        app._on_update_result({"kind": "manual_update", "latest": "2.0.0", "required": True,
                               "message": "m", "manual_url": RELEASES})
        self.assertIn("지원이 종료", app.dialog.call_args.args[2])

    def test_offline_is_silent_at_startup_but_not_on_request(self):
        error = {"kind": "error", "message": "연결 실패", "manual_url": RELEASES}
        app = make_app()
        app._on_update_result(error)
        app.dialog.assert_not_called()
        app._update_requested = True
        app._on_update_result(error)
        app.dialog.assert_called_once()

    def test_notice_waits_for_analysis(self):
        app = make_app(running=True)
        app._on_update_result({"kind": "new_version", "latest": "1.99.2", "manual_url": RELEASES})
        app.dialog.assert_not_called()
        app.result["segments"] = [("C", 0, 1)]
        app.finish()
        app.dialog.assert_called_once()
        app._update.start.assert_not_called()


class StateTest(unittest.TestCase):
    def run_fake(self, func, cancel=None):
        q, result = queue.Queue(), {}
        fake_analyze.analyze = func
        worker = threading.Thread(target=gui.run_analysis, args=("노래.mp3", q, result, True, cancel))
        worker.start()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        return list(q.queue), result

    def test_system_exit_keeps_reason(self):
        def fail(**_):
            print("[오류] 오디오 로드 실패: bad header", file=sys.stderr)
            sys.exit(1)
        items, result = self.run_fake(fail)
        self.assertIs(items[-1], gui.DONE)
        self.assertIn("bad header", result["error"])

    def test_cancel_is_not_swallowed(self):
        cancel = threading.Event()

        def slow(**_):
            print("[1/6] 시작")
            cancel.set()
            try:
                print("[2/6] 다음 단계")
            except Exception:
                pass
            return {"segments": [1]}
        items, result = self.run_fake(slow, cancel)
        self.assertEqual(result, {"cancelled": True})
        self.assertNotIn("[2/6] 다음 단계", items)

    def test_failure_dialog_has_cause_fix_and_retry(self):
        app = make_app(running=True)
        app.result["error"] = "[오류] 오디오 로드 실패: x"
        app.finish()
        body = app.dialog.call_args.args[2]
        self.assertIn("예상 원인", body)
        self.assertIn("해결 방법", body)
        self.assertIn("다시 시도", labels(app))
        self.assertEqual(app.dialog.call_args.kwargs["detail"], app.result["error"])

    def test_cancelled_is_not_reported_as_failure(self):
        app = make_app(running=True)
        app.result["cancelled"] = True
        app.finish()
        app.dialog.assert_not_called()
        self.assertIn("중단", app.status_var.value)

    def test_close_during_analysis_asks_first(self):
        app = make_app(running=True)
        app.on_close()
        app.root.destroy.assert_not_called()
        self.assertEqual(labels(app), ["계속 분석하기", "중단하고 종료하기"])
        dict(app.dialog.call_args.args[3])["중단하고 종료하기"]()
        self.assertTrue(app._cancel.is_set())
        app.root.destroy.assert_called_once()

    def test_export_success_and_failure(self):
        for ok in (True, False):
            app = make_app()
            app._ask_save_path = lambda *a: "C:/out/노래.txt"
            with mock.patch("sys.stdout", new=io.StringIO()):
                app._export("문서", ".txt", [], lambda path: ok)
                app.q.get(timeout=5)()
            self.assertFalse(app.exporting)
            self.assertEqual(app.folder_btn.pack.called, ok)
            self.assertEqual(app.dialog.called, not ok)

    def test_poll_survives_handler_error(self):
        app = make_app()
        app.q.put(mock.Mock(side_effect=RuntimeError))
        with self.assertRaises(RuntimeError):
            app.poll_queue()
        app.root.after.assert_called_once()

    def test_shorten_middle(self):
        text = "C:/" + "가" * 200 + "/끝.mp3"
        self.assertEqual(len(gui.shorten_middle(text, 80)), 80)
        self.assertTrue(gui.shorten_middle(text, 80).endswith("/끝.mp3"))
        self.assertEqual(gui.shorten_middle("짧음"), "짧음")

    def test_export_retry_refuses_when_song_changed(self):
        app = make_app()
        app.last_input = "C:/음악/노래A.mp3"
        app.result = {"segments": [("C", 0, 1)], "report_lines": ["A 코드"]}
        ask = mock.Mock(return_value="D:/out/노래A_chords.txt")
        app._ask_save_path = ask
        saved = []

        def fail_save(path):
            saved.append(path)
            return False

        app._export("문서", ".txt", [], fail_save)
        app.q.get(timeout=5)()
        self.assertEqual(len(saved), 1)
        retry = dict(app.dialog.call_args.args[3])["다시 저장하기"]
        app.dialog.reset_mock()

        # 다른 곡으로 바뀐 뒤 이전 실패 창의 재시도를 누르면 거부·안내한다
        app.set_file("C:/음악/노래B.mp3")
        retry()
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(len(saved), 1)
        self.assertIn("바뀌어", app.status_var.value)
        self.assertEqual(app.dialog.call_args.args[0], "다시 저장할 수 없습니다")
        self.assertIn("노래A.mp3", app.dialog.call_args.args[2])

    def test_export_retry_refuses_when_same_song_reanalyzed(self):
        app = make_app()
        app.last_input = "C:/음악/노래A.mp3"
        app.result = {"segments": [("C", 0, 1)], "report_lines": ["A 코드"]}
        ask = mock.Mock(return_value="D:/out/노래A_chords.txt")
        app._ask_save_path = ask

        app._export("문서", ".txt", [], lambda path: False)
        app.q.get(timeout=5)()
        retry = dict(app.dialog.call_args.args[3])["다시 저장하기"]
        app.dialog.reset_mock()

        # 같은 파일이라도 새로 분석(result_id 변경)되면 이전 결과 재시도를 막는다
        app._result_id += 1
        app.result = {"segments": [("Am", 0, 1)], "report_lines": ["새 분석"]}
        retry()
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(app.dialog.call_args.args[0], "다시 저장할 수 없습니다")

    def test_export_retry_uses_failed_snapshot_when_unchanged(self):
        app = make_app()
        app.last_input = "C:/음악/노래A.mp3"
        app.result = {"segments": [("C", 0, 1)], "report_lines": ["원본"]}
        ask_calls = []

        def fake_ask(title, ext, filetypes, source_path=None, initial_path=None):
            ask_calls.append((source_path, initial_path))
            return "D:/out/first.txt" if len(ask_calls) == 1 else "D:/out/second.txt"

        app._ask_save_path = fake_ask
        written = []
        fake_analyze.write_report = lambda lines, path: (written.append((list(lines), path)), len(written) > 1)[1]

        app.export_doc()
        app.q.get(timeout=5)()
        retry = dict(app.dialog.call_args.args[3])["다시 저장하기"]
        # 원본 list가 바뀌어도 스냅샷을 유지한다
        app.result["report_lines"].append("변조")
        retry()
        app.q.get(timeout=5)()

        self.assertEqual(ask_calls[0], ("C:/음악/노래A.mp3", None))
        self.assertEqual(ask_calls[1], ("C:/음악/노래A.mp3", "D:/out/first.txt"))
        self.assertEqual(written[1], (["원본"], "D:/out/second.txt"))

    def test_worker_output_capture_isolates_other_threads(self):
        entered = threading.Event()
        release = threading.Event()
        sibling_out = io.StringIO()
        sibling_err = io.StringIO()
        sibling_done = threading.Event()

        def worker_fn(**_):
            print("[1/6] 워커 시작")
            entered.set()
            release.wait(5)
            print("[오류] 워커 오류", file=sys.stderr)
            sys.exit(1)

        def sibling_fn():
            entered.wait(5)
            print("타스레드 출력")
            print("[오류] 타스레드 오류", file=sys.stderr)
            release.set()
            sibling_done.set()

        q, result = queue.Queue(), {}
        fake_analyze.analyze = worker_fn
        with mock.patch("sys.stdout", sibling_out), mock.patch("sys.stderr", sibling_err):
            w = threading.Thread(target=gui.run_analysis, args=("노래.mp3", q, result, True))
            s = threading.Thread(target=sibling_fn)
            w.start()
            s.start()
            w.join(5)
            s.join(5)

        items = [x for x in q.queue if isinstance(x, str)]
        joined = "".join(items)
        self.assertIn("워커 시작", joined)
        self.assertNotIn("타스레드 출력", joined)
        self.assertNotIn("타스레드 오류", joined)
        self.assertEqual(result["error"], "[오류] 워커 오류")
        self.assertIn("타스레드 출력", sibling_out.getvalue())
        self.assertIn("타스레드 오류", sibling_err.getvalue())

    def test_export_capture_isolates_other_threads(self):
        app = make_app()
        app._ask_save_path = lambda *a: "C:/out/노래.txt"
        entered = threading.Event()
        release = threading.Event()
        other_out = io.StringIO()

        def failing_save(path):
            entered.set()
            release.wait(5)
            print("저장 실패 원인")
            return False

        def other_thread():
            entered.wait(5)
            print("남의 스레드 로그")
            release.set()

        with mock.patch("sys.stdout", other_out):
            app._export("문서", ".txt", [], failing_save)
            t = threading.Thread(target=other_thread)
            t.start()
            app.q.get(timeout=5)()
            t.join(5)

        detail = app.dialog.call_args.kwargs["detail"]
        self.assertIn("저장 실패 원인", detail)
        self.assertNotIn("남의 스레드 로그", detail)
        self.assertIn("남의 스레드 로그", other_out.getvalue())


class FakeWidget:
    def __init__(self, master=None, **kwargs):
        self.master = master
        self.kwargs = kwargs
        self.packed = []
        self.inserted = []
        self.state = kwargs.get("state")
        self.bindings = {}
        self.protocols = {}
        self.grabbed = False
        self.released = False
        self.destroyed = False
        self.title_text = ""

    def withdraw(self): pass
    def title(self, text): self.title_text = text
    def transient(self, root): pass
    def resizable(self, w, h): pass
    def pack(self, **kwargs): self.packed.append(kwargs)
    def pack_forget(self): pass
    def bind(self, ev, fn): self.bindings[ev] = fn
    def protocol(self, name, fn): self.protocols[name] = fn
    def focus_set(self): pass
    def update_idletasks(self): pass
    def winfo_reqwidth(self): return 300
    def winfo_reqheight(self): return 200
    def geometry(self, spec): self.geometry_spec = spec
    def deiconify(self): pass
    def grab_set(self): self.grabbed = True
    def grab_release(self): self.released = True
    def destroy(self): self.destroyed = True
    def insert(self, idx, text): self.inserted.append(text)
    def config(self, **kwargs): self.kwargs.update(kwargs)


class ModalDialogTest(unittest.TestCase):
    def _make_real_dialog_app(self):
        app = make_app()
        app.dialog = types.MethodType(gui.App.dialog, app)
        app.root.winfo_rootx.return_value = 100
        app.root.winfo_rooty.return_value = 100
        app.root.winfo_width.return_value = 760
        app.root.winfo_height.return_value = 560
        return app

    def test_modals_queue_without_grab_collision_and_flush_pending_update(self):
        app = self._make_real_dialog_app()
        windows = []
        buttons_by_win = {}

        def make_toplevel(root):
            w = FakeWidget(root)
            windows.append(w)
            buttons_by_win[w] = {}
            return w

        def make_button(parent, **kwargs):
            b = FakeWidget(parent, **kwargs)
            # 현재 열린 창에 버튼 등록
            if windows:
                buttons_by_win[windows[-1]][kwargs.get("text")] = kwargs.get("command")
            return b

        with mock.patch.object(gui.tk, "Toplevel", side_effect=make_toplevel), \
                mock.patch.object(gui.ttk, "Frame", side_effect=lambda *a, **kw: FakeWidget(*a, **kw)), \
                mock.patch.object(gui.ttk, "Label", side_effect=lambda *a, **kw: FakeWidget(*a, **kw)), \
                mock.patch.object(gui.ttk, "Button", side_effect=make_button), \
                mock.patch.object(gui, "ScrolledText", side_effect=lambda *a, **kw: FakeWidget(*a, **kw)):
            # 1) 저장 실패 창 표시
            app._export_done("문서", "C:/out/a.txt", "disk full", lambda: None)
            self.assertEqual(len(windows), 1)
            self.assertEqual(windows[0].title_text, "저장 실패")
            self.assertTrue(windows[0].grabbed)

            # 2) 실패 창이 열려 있는 동안 업데이트 안내 + 추가 모달 도착 → grab을 뺏지 않고 대기
            app._on_update_result({"kind": "manual_update", "latest": "2.0.0",
                                   "message": "새 버전", "manual_url": RELEASES})
            app.dialog("추가 알림", "두 번째 창", "내용", [("확인", None)])
            self.assertEqual(len(windows), 1)
            self.assertIs(app._active_dialog, windows[0])
            self.assertIsNotNone(app._pending_update)
            self.assertEqual(len(app._dialog_queue), 1)

            # 3) 저장 실패 창 닫기 → 대기하던 두 번째 모달 순차 표시
            buttons_by_win[windows[0]]["닫기"]()
            self.assertTrue(windows[0].released)
            self.assertTrue(windows[0].destroyed)
            self.assertEqual(len(windows), 2)
            self.assertEqual(windows[1].title_text, "추가 알림")
            self.assertTrue(windows[1].grabbed)

            # 4) 두 번째 모달 닫기 → 대기하던 업데이트 안내 안전하게 표시
            buttons_by_win[windows[1]]["확인"]()
            self.assertEqual(len(windows), 3)
            self.assertEqual(windows[2].title_text, "새 버전 안내")
            self.assertTrue(windows[2].grabbed)

            # 5) 업데이트 안내 닫기 → 모든 모달 정리
            buttons_by_win[windows[2]]["닫기"]()
            self.assertIsNone(app._active_dialog)

    def test_long_release_notes_uses_bounded_scrolled_text(self):
        app = self._make_real_dialog_app()
        scrolled_boxes = []
        pack_order = []

        def make_frame(*a, **kw):
            w = FakeWidget(*a, **kw)
            orig_pack = w.pack
            def track_pack(**pkw):
                pack_order.append(("frame", pkw))
                orig_pack(**pkw)
            w.pack = track_pack
            return w

        def make_scrolled(*a, **kw):
            w = FakeWidget(*a, **kw)
            scrolled_boxes.append(w)
            orig_pack = w.pack
            def track_pack(**pkw):
                pack_order.append(("scrolled", pkw))
                orig_pack(**pkw)
            w.pack = track_pack
            return w

        long_notes = "\n".join(f"- 변경사항 {i}: 긴 설명 문장입니다." for i in range(40))
        with mock.patch.object(gui.tk, "Toplevel", side_effect=lambda *a, **kw: FakeWidget(*a, **kw)), \
                mock.patch.object(gui.ttk, "Frame", side_effect=make_frame), \
                mock.patch.object(gui.ttk, "Label", side_effect=lambda *a, **kw: FakeWidget(*a, **kw)), \
                mock.patch.object(gui.ttk, "Button", side_effect=lambda *a, **kw: FakeWidget(*a, **kw)), \
                mock.patch.object(gui, "ScrolledText", side_effect=make_scrolled):
            app._manual_dialog("새 버전 안내", "새 버전(v2.0.0)이 있습니다", {
                "kind": "manual_update",
                "message": "수동으로 받아 주세요.",
                "release_notes": long_notes,
                "manual_url": RELEASES,
            })

        self.assertEqual(len(scrolled_boxes), 1)
        box = scrolled_boxes[0]
        self.assertLessEqual(box.kwargs["height"], gui.App.MAX_DIALOG_BODY_LINES)
        self.assertEqual(box.kwargs["state"], "disabled")
        self.assertIn("변경사항 39", "".join(box.inserted))
        # 하단 버튼 바(side='bottom')가 본문 ScrolledText보다 먼저 pack된다
        bottom_idx = next(i for i, (kind, pkw) in enumerate(pack_order) if kind == "frame" and pkw.get("side") == "bottom")
        body_idx = next(i for i, (kind, _) in enumerate(pack_order) if kind == "scrolled")
        self.assertLess(bottom_idx, body_idx)


class PackagingTest(unittest.TestCase):
    def requirements(self):
        lines = [x.strip() for x in read("requirements.txt").splitlines()]
        return [x for x in lines if x and not x.startswith("#")]

    def test_requirements_are_bounded(self):
        for line in self.requirements():
            self.assertRegex(line, r"^[a-z0-9_-]+>=[\d.]+,<[\d.]+$")

    def test_requirements_cover_imports_and_notices(self):
        names = {re.match(r"[\w-]+", x)[0] for x in self.requirements()}
        imports = set(re.findall(r"^\s*(?:import|from) (\w+)", read("analyze.py") + read("gui.py") + read("ui_kit.py"), re.M))
        imports = {{"PIL": "pillow"}.get(name, name) for name in imports}
        local = {"analyze", "chord_names", "chord_player", "report_link", "ssak_update", "publisher_update", "update_controller",
                 "update_product", "ui_kit", "version"}
        self.assertLessEqual(imports - set(sys.stdlib_module_names) - local, names)
        notices = read("THIRD_PARTY_LICENSES.md")
        for name in names:
            self.assertRegex(notices, rf"(?m)^\| {re.escape(name)} \|")

    def test_notices_match_this_app(self):
        notices = read("THIRD_PARTY_LICENSES.md")
        for wrong in ("PySide6", "Qt", "pynput", "mss", "pyautogui"):
            self.assertIsNone(re.search(rf"\b{wrong}\b", notices), wrong)
        for need in ("tkinter", "numba", "llvmlite", "libsndfile", "soxr", "LGPL-2.1"):
            self.assertIn(need, notices)

    def test_pyinstaller_pin_is_the_same_everywhere(self):
        pins = [re.findall(r"pyinstaller==([\d.]+)", read(p))
                for p in ("build_exe.bat", ".github/workflows/release.yml")]
        self.assertEqual(len(pins[0]), 1)
        self.assertEqual(pins[0], pins[1])

    def test_release_version_and_assets(self):
        workflow = read(".github/workflows/release.yml")
        self.assertIsNone(re.search(r'-Version\s+"?\d', workflow))
        self.assertIn("scripts/collect_licenses.py", workflow)
        self.assertIn('THIRD_PARTY_LICENSES_FULL.txt;.', workflow)
        self.assertIn("THIRD_PARTY_LICENSES_FULL.txt", read("THIRD_PARTY_LICENSES.md"))
        checksums = workflow.split("Write SHA256SUMS", 1)[1].split("- name:", 1)[0]
        self.assertIn("THIRD_PARTY_LICENSES_FULL.txt", checksums)
        publish = workflow.split("gh release create", 1)[1].split("- name:", 1)[0]
        for asset in ("SsakSsakChordAnalyzer-Portable.zip", "SsakSsakChordAnalyzer-Setup.exe", "SHA256SUMS.txt", "LICENSE",
                      "THIRD_PARTY_LICENSES.md", "THIRD_PARTY_LICENSES_FULL.txt", "README.md"):
            self.assertIn(asset, publish)
        self.assertLess(workflow.index("scripts/collect_licenses.py"), workflow.index("pyinstaller --noconfirm"))
        self.assertLess(workflow.index("sign_release.ps1"), workflow.index("Write SHA256SUMS"))

    def test_version_files_agree(self):
        version = re.search(r'APP_VERSION = "([^"]+)"', read("version.py"))[1]
        self.assertIn(f"'ProductVersion','{version}'", read("version_info.txt"))

    def test_shared_copies_match_source(self):
        common = ROOT.parent / "공용"
        if not common.is_dir():
            self.skipTest("공용 폴더가 없는 환경 (CI)")
        for source, copy in (("ssak_update.py",) * 2, ("FREEWARE_LICENSE.txt", "LICENSE")):
            self.assertEqual((common / source).read_bytes(), (ROOT / copy).read_bytes(), copy)

    def test_no_personal_account_in_sources(self):
        needles = ("@" + "gmail.com", "gh" + "p_", "github" + "_pat_")
        for path in ROOT.rglob("*"):
            rel = path.relative_to(ROOT)
            if path.is_file() and path.suffix in {".py", ".md", ".txt", ".yml", ".bat", ".ps1", ".json", ".ini"} \
                    and not any(part.startswith(".") and part != ".github" or part in {"dist", "build"} for part in rel.parts):
                text = path.read_text(encoding="utf-8")
                for needle in needles:
                    self.assertNotIn(needle, text, rel)

    def test_win32_drop_target_never_calls_tk_inside_wndproc(self):
        """WM_DROPFILES 콜백 안에서 root.after()를 부르면 CPython 3.13/Tkinter에서 GIL 오류로 즉시 종료된다."""
        src = read("gui.py")
        wndproc_block = src.split("def _wndproc(", 1)[1].split("cb = WNDPROC(", 1)[0]
        self.assertNotIn("_root.after", wndproc_block)
        self.assertIn("_enqueue_drop", wndproc_block)

        received = []
        root = mock.Mock()
        root.after.return_value = "timer-1"
        target = gui._Win32DropTarget(root, received.append)
        target._installed = True
        target._enqueue_drop(["C:/music/테스트 곡.wav"])
        # 큐에 넣는 동안에는 Tcl/Tk API를 부르지 않는다.
        root.after.assert_not_called()
        target._poll_pending()
        self.assertEqual(received, [["C:/music/테스트 곡.wav"]])
        root.after.assert_called_once_with(target.POLL_MS, target._poll_pending)
        target.uninstall()
        root.after_cancel.assert_called_once_with("timer-1")
        self.assertFalse(target._installed)

    @unittest.skipUnless(sys.platform == "win32", "Windows 전용 WM_DROPFILES mainloop 회귀 시험")
    def test_win32_drop_during_real_mainloop_does_not_abort(self):
        """실제 Tk mainloop(GIL 해제 상태) 중 PostMessageW(WM_DROPFILES)가 와도 종료되지 않고 전달된다."""
        import subprocess
        probe = (
            "import ctypes, ctypes.wintypes as wt, struct, sys, threading, time, tkinter as tk\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            # 이 파일의 다른 시험처럼 analyze(librosa 필요)는 가짜로 둔다. 진짜를 부르면 librosa 가 없는 PC 에서는 시험이 가져오기에서 죽는다.
            "sys.modules['analyze'] = __import__('types').ModuleType('analyze')\n"
            "import gui\n"
            "root = tk.Tk()\n"
            "root.withdraw()\n"
            "got = []\n"
            "def on_drop(paths):\n"
            "    got.extend(paths)\n"
            "    root.after(10, root.destroy)\n"
            "dt = gui._Win32DropTarget(root, on_drop)\n"
            "assert dt.install()\n"
            "hwnd = dt._hwnd\n"
            "def post_drop():\n"
            "    time.sleep(0.12)\n"
            "    u32 = ctypes.WinDLL('user32', use_last_error=True)\n"
            "    k32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
            "    u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]\n"
            "    k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]; k32.GlobalAlloc.restype = ctypes.c_void_p\n"
            "    k32.GlobalLock.argtypes = [ctypes.c_void_p]; k32.GlobalLock.restype = ctypes.c_void_p\n"
            "    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]\n"
            "    payload = struct.pack('<IiiII', 20, 0, 0, 0, 1) + ('C:/drop_test.wav\\0\\0').encode('utf-16-le')\n"
            "    hmem = k32.GlobalAlloc(0x0042, len(payload))\n"
            "    ctypes.memmove(k32.GlobalLock(hmem), payload, len(payload))\n"
            "    k32.GlobalUnlock(hmem)\n"
            "    u32.PostMessageW(hwnd, gui._Win32DropTarget.WM_DROPFILES, hmem, 0)\n"
            "threading.Thread(target=post_drop, daemon=True).start()\n"
            "root.after(4000, root.destroy)\n"
            "root.mainloop()\n"
            "dt.uninstall()\n"
            "assert got == ['C:/drop_test.wav'], f'got={got!r}'\n"
        )
        proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"rc={proc.returncode} stderr={proc.stderr}")


if __name__ == "__main__":
    unittest.main()


class ExportPathGuardTest(unittest.TestCase):
    def test_export_refuses_install_folder_programs_folder_and_windows(self):
        env = {"LOCALAPPDATA": r"C:\Users\tester\AppData\Local", "SystemRoot": r"C:\Windows"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(gui.sys, "frozen", True, create=True), \
                mock.patch.object(gui.sys, "executable", r"C:\Users\tester\AppData\Local\Programs\SsakSsakChordAnalyzer\SsakSsakChordAnalyzer.exe"):
            install = r"C:\Users\tester\AppData\Local\Programs\SsakSsakChordAnalyzer"
            self.assertTrue(gui.save_path_problem(install + r"\_internal\out.mid"))
            self.assertTrue(gui.save_path_problem(install + r"\out.txt"))
            self.assertTrue(gui.save_path_problem(r"C:\Users\tester\AppData\Local\Programs\other\out.txt"))
            self.assertTrue(gui.save_path_problem(r"C:\Windows\out.txt"))
            self.assertIsNone(gui.save_path_problem(r"C:\Users\tester\Music\out.txt"))
            self.assertIsNotNone(gui.save_path_problem(""))

    def test_export_blocks_unsafe_destination_before_saving(self):
        app = make_app()
        with mock.patch.object(gui.sys, "frozen", True, create=True), \
                mock.patch.object(gui.sys, "executable", r"C:\Apps\Chord\SsakSsakChordAnalyzer.exe"), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\tester\AppData\Local"}):
            app._ask_save_path = lambda *a: r"C:\Apps\Chord\_internal\out.mid"
            saved = []
            with mock.patch("sys.stdout", new=io.StringIO()):
                app._export("MIDI", ".mid", [], lambda path: saved.append(path) or True)
            self.assertEqual(saved, [])
            self.assertFalse(app.exporting)
            self.assertTrue(app.dialog.called)
            self.assertIn("저장 위치로 사용할 수 없습니다", app.status_var.value)
            self.assertIn("저장할 수 없습니다", app.dialog.call_args.args[1])
