"""2026-12-16 독립 리뷰 지적 6건의 회귀 테스트. 임시 설정 폴더만 쓰고 네트워크에 접속하지 않는다."""
import ctypes
import json
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_persistence_and_updates import (  # noqa: E402
    RELEASES, _close_app, _make_real_app, _sample_result, fake_analyze, gui, ssak_update,
)


def analyze_file(app, path, result=None, fn=None):
    """파일 선택 → 분석 시작 → 완료까지 실제 화면 흐름으로 돌린다."""
    fake_analyze.analyze = fn or (lambda input_path, **kw: result or _sample_result(input_path))
    app.set_file(str(path))
    app.on_analyze()
    deadline = time.monotonic() + 10
    while app.running and time.monotonic() < deadline:
        app._drain_queues()
        time.sleep(0.01)
    assert not app.running


def dense_result(path, count=1500):
    segments = [("Cmaj7" if i % 2 else "F#m7", i * 0.123456789, (i + 1) * 0.123456789) for i in range(count)]
    return {"segments": segments, "key": "C Major", "confidence": 0.9, "duration": segments[-1][2],
            "tempo": 120.0, "report_lines": [f"[{t0:.2f}-{t1:.2f}] {c} 코드 구간" for c, t0, t1 in segments]}


def shown_text(app):
    return app.text.get("1.0", "end")


class TempAppTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        self.cfg = self.dir / "cfg"

    def song(self, name, data=b"audio"):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def open_app(self, **kw):
        _root, app, checks = _make_real_app(self.cfg, **kw)
        self.addCleanup(lambda: None if app._closed else _close_app(app))
        return app, checks

    def lock_config(self):
        """설정 파일을 읽기 전용으로 만들어 실제 저장 실패를 일으킨다."""
        for path in self.cfg.glob("*.json"):
            path.chmod(stat.S_IREAD)
            self.addCleanup(path.chmod, stat.S_IREAD | stat.S_IWRITE)
        if sys.platform != "win32":
            patcher = mock.patch("os.replace", side_effect=PermissionError("read-only"))
            patcher.start()
            self.addCleanup(patcher.stop)


class HistoryStorageTest(TempAppTest):
    def test_ten_dense_songs_and_settings_survive_restart(self):
        app, _ = self.open_app()
        app.sevenths_var.set(False)
        app.on_toggle_sevenths()
        for i in range(10):
            path = self.song(f"빽빽한 곡 {i}.wav")
            analyze_file(app, path, dense_result(str(path), 4000))
        _close_app(app)
        self.assertGreater(sum(p.stat().st_size for p in self.cfg.glob("*.json")), 2 * 1024 * 1024)

        again, _ = self.open_app()
        self.assertFalse(again.sevenths_var.get())
        self.assertEqual(len(again.recent_combo["values"]), 10)
        self.assertEqual(len(again.result["segments"]), 4000)

    def test_damaging_one_file_keeps_the_other(self):
        app, _ = self.open_app()
        app.sevenths_var.set(False)
        app.on_toggle_sevenths()
        analyze_file(app, self.song("a.wav"))
        _close_app(app)
        recent = next(p for p in self.cfg.glob("*.json") if "a.wav" in p.read_text(encoding="utf-8"))
        saved = recent.read_bytes()

        recent.write_bytes(b"{broken")
        app, _ = self.open_app()
        self.assertFalse(app.sevenths_var.get())
        _close_app(app)

        recent.write_bytes(saved)
        (self.cfg / "state.json").write_bytes(b"{broken")
        app, _ = self.open_app()
        self.assertEqual(len(app.recent_combo["values"]), 1)

    def test_history_over_the_limit_drops_oldest_and_still_loads(self):
        path = self.dir / "recent.json"
        entries = [gui.build_recent_entry(f"C:/{i}.wav", dense_result("x", 100), True) for i in range(5)]
        with mock.patch.object(gui, "_MAX_RECENT_BYTES", 20_000):
            kept = gui.save_recent_analyses(path, entries)
            self.assertTrue(0 < len(kept) < 5)
            self.assertLessEqual(path.stat().st_size, 20_000)
            self.assertEqual(gui.load_recent_analyses(path), kept)
        self.assertEqual(kept, entries[:len(kept)])

    def test_oversized_song_is_skipped_without_erasing_existing_history(self):
        path = self.dir / "recent.json"
        huge = gui.build_recent_entry("C:/huge.wav", dense_result("x", 4000), True)
        small_entries = [gui.build_recent_entry(f"C:/small{i}.wav", _sample_result("x"), True) for i in range(3)]
        with mock.patch.object(gui, "_MAX_RECENT_BYTES", 20_000):
            kept = gui.save_recent_analyses(path, [huge, *small_entries])
            self.assertEqual(kept, small_entries)
            self.assertLessEqual(path.stat().st_size, 20_000)
            self.assertEqual(gui.load_recent_analyses(path), small_entries)

    def test_large_history_write_does_not_block_ui_thread(self):
        app, _ = self.open_app()
        original_save = gui.save_recent_analyses

        def slow_save(path, entries):
            time.sleep(0.4)
            return original_save(path, entries)

        with mock.patch.object(gui, "save_recent_analyses", side_effect=slow_save):
            started = time.monotonic()
            note = app._record_recent_analysis(
                str(self.dir / "long.wav"), dense_result("long.wav", 20_000), True
            )
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.2, f"history save blocked for {elapsed:.3f}s")
            self.assertEqual(note, "")

            recent_path = self.cfg / "recent.json"
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                app._drain_queues()
                if recent_path.exists():
                    break
                time.sleep(0.01)
            self.assertTrue(recent_path.exists())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and gui.load_recent_analyses(recent_path) != app._recent:
                app._drain_queues()
                time.sleep(0.01)
            self.assertEqual(gui.load_recent_analyses(recent_path), app._recent)

    def test_unpaired_surrogate_file_name_roundtrips(self):
        path = self.dir / "recent.json"
        entry = gui.build_recent_entry("C:/\ud800곡.wav", _sample_result("x"), True)
        gui.save_recent_analyses(path, [entry])
        self.assertEqual(gui.load_recent_analyses(path), [entry])


class SaveFailureTest(TempAppTest):
    def test_clear_history_failure_is_reported_and_list_stays(self):
        app, _ = self.open_app()
        analyze_file(app, self.song("a.wav"))
        self.lock_config()
        app.clear_recent_analyses()
        self.assertIn("못했습니다", app.status_var.get())
        self.assertIn("a.wav", app.recent_combo["values"][0])
        self.assertEqual(str(app.clear_recent_btn.cget("state")), "normal")

    def test_auto_update_toggle_failure_reverts_checkbox(self):
        ssak_update.set_auto_check_enabled(self.cfg / "update_prefs.json", True)
        app, _ = self.open_app()
        self.lock_config()
        app.auto_update_var.set(False)
        app.on_toggle_auto_update()
        self.assertIn("못", app.status_var.get())
        self.assertTrue(app.auto_update_var.get())

    def test_clear_suppression_failure_keeps_button(self):
        ssak_update.skip_update_version(self.cfg / "update_prefs.json", "1.0.2")
        app, _ = self.open_app()
        self.lock_config()
        app.clear_update_suppression()
        self.assertIn("못했습니다", app.status_var.get())
        self.assertTrue(app.clear_suppression_btn.winfo_manager())

    def test_other_settings_failures_are_not_reported_as_success(self):
        ssak_update.set_auto_check_enabled(self.cfg / "update_prefs.json", True)
        app, _ = self.open_app()
        app.set_file(str(self.song("a.wav")))
        self.lock_config()
        for action in (app._snooze_updates, lambda: app._skip_update_version("1.0.2"), app.on_toggle_sevenths):
            app.status_var.set("")
            action()
            self.assertIn("못했습니다", app.status_var.get())

    def test_last_folder_save_failure_is_reported_when_picking_file(self):
        app, _ = self.open_app()
        self.assertTrue(app._save_state())
        self.lock_config()
        app.status_var.set("")
        app.set_file(str(self.song("new-folder.wav")))
        self.assertIn("마지막 폴더", app.status_var.get())

    def test_window_state_save_failure_is_reported_during_cleanup(self):
        app, _ = self.open_app()
        self.assertTrue(app._save_state())
        self.lock_config()
        app.status_var.set("")
        app._cleanup_resources()
        self.assertIn("창 크기와 앱 설정", app.status_var.get())

    def test_unsaved_analysis_is_reported(self):
        app, _ = self.open_app()
        analyze_file(app, self.song("a.wav"))
        self.lock_config()
        analyze_file(app, self.song("b.wav"))
        self.assertIn("저장하지 못해", app.status_var.get())


class SourceChangedTest(TempAppTest):
    def reopen(self):
        app, _ = self.open_app()
        text = shown_text(app)
        _close_app(app)
        return text

    def test_small_time_change_or_size_change_is_warned(self):
        song = self.song("a.wav")
        app, _ = self.open_app()
        analyze_file(app, song)
        _close_app(app)
        self.assertNotIn("변경되었을", self.reopen())
        st = song.stat()

        os.utime(song, ns=(st.st_atime_ns, st.st_mtime_ns + 500_000_000))
        self.assertIn("변경되었을", self.reopen())

        song.write_bytes(b"other audio")
        os.utime(song, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn("변경되었을", self.reopen())

    def test_change_during_analysis_is_warned(self):
        song = self.song("a.wav")
        app, _ = self.open_app()
        done = _sample_result(str(song))

        def replace_while_running(input_path, **kw):
            song.write_bytes(b"replaced while analysing")
            return done

        analyze_file(app, song, fn=replace_while_running)
        _close_app(app)
        self.assertIn("변경되었을", self.reopen())


class IpcIsolationTest(TempAppTest):
    def setUp(self):
        super().setUp()
        self.received = []
        self.server = gui._InstanceServer(self.dir / "instance.json", self.received.append)
        self.assertTrue(self.server.start())
        self.addCleanup(self.server.close)

    def raw(self, data):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=3) as s:
            s.sendall(data)
            try:
                return s.recv(128)
            except ConnectionError:
                return b""

    def focus(self):
        return gui.send_to_running_instance(self.dir)

    def test_bad_messages_before_auth_do_not_stop_the_server(self):
        for bad in ('{"token":"토큰"}\n'.encode(), b'{"token":"\\ud800"}\n', b"[" * 4000 + b"\n",
                    b"[" * 200_000 + b"\n", b"\xff\n", b"[]\n", b"1\n", b'{"token":null}\n', b"\n"):
            self.assertEqual(self.raw(bad), b"")
            self.assertTrue(self.focus(), bad[:20])
        self.assertEqual(len(self.received), 9)

    def test_slow_connections_neither_block_others_nor_live_forever(self):
        slow = [socket.create_connection(("127.0.0.1", self.server.port), timeout=3) for _ in range(3)]
        self.addCleanup(lambda: [s.close() for s in slow])
        stop = threading.Event()
        self.addCleanup(stop.set)

        def drip():
            while not stop.wait(0.3):
                for s in slow:
                    try:
                        s.sendall(b" ")
                    except OSError:
                        pass
        threading.Thread(target=drip, daemon=True).start()
        time.sleep(0.1)
        started = time.monotonic()
        self.assertTrue(self.focus())
        self.assertLess(time.monotonic() - started, 1.0)

        # 조금씩 계속 보내도 연결 전체 기한이 지나면 서버가 끊는다
        slow[0].settimeout(5)
        try:
            self.assertEqual(slow[0].recv(1), b"")
        except ConnectionError:
            pass

    def test_handler_error_is_contained(self):
        self.server._on_message = mock.Mock(side_effect=[RuntimeError("boom"), None])
        self.assertFalse(self.focus())
        self.assertTrue(self.focus())


class FileHandoffTest(TempAppTest):
    def test_long_korean_path_is_delivered(self):
        app, _ = self.open_app(start_ipc=True)
        folder = self.dir
        for _ in range(7):
            folder = folder / ("가나다라마바사아자차" * 20)
        song = folder / "긴 경로의 곡.wav"
        self.assertGreater(len(str(song).encode("utf-8")), 4096)
        with mock.patch.object(sys, "argv", ["gui.py", str(song)]), \
                mock.patch.object(gui, "default_config_dir", return_value=self.cfg), \
                mock.patch.object(gui.SingleInstance, "acquire", return_value=False), \
                mock.patch.object(gui.tk, "Tk"), \
                mock.patch.object(gui.os.path, "isfile", return_value=True), \
                mock.patch.object(gui.ui_kit, "show_notice") as notice:
            gui.main()
            app._drain_queues()
        notice.assert_not_called()
        self.assertEqual(app.last_input, str(song))

    def test_second_launch_with_many_files_explains_what_opened(self):
        files = [self.dir / "memo.txt", self.song("a.wav"), self.song("b.mp3")]
        files[0].write_text("x")
        app, _ = self.open_app(start_ipc=True)
        app.dialog = mock.Mock()
        with mock.patch.object(sys, "argv", ["gui.py", *map(str, files)]), \
                mock.patch.object(gui, "default_config_dir", return_value=self.cfg), \
                mock.patch.object(gui.SingleInstance, "acquire", return_value=False), \
                mock.patch.object(gui.tk, "Tk"), \
                mock.patch.object(gui.ui_kit, "show_notice"):
            gui.main()
        app._drain_queues()
        self.check_explained(app, files)

    def check_explained(self, app, files):
        self.assertEqual(app.last_input, str(files[1]))
        _, heading, body, _ = app.dialog.call_args.args
        self.assertIn("a.wav", heading)
        self.assertIn("memo.txt: 지원하지 않는 형식", body)
        self.assertIn("b.mp3: 한 번에 한 곡만", body)

    def test_first_launch_with_many_files(self):
        files = [self.dir / "memo.txt", self.song("a.wav"), self.song("b.mp3")]
        files[0].write_text("x")
        with mock.patch.object(sys, "argv", ["gui.py", *map(str, files)]), \
                mock.patch.object(gui, "default_config_dir", return_value=self.cfg), \
                mock.patch.object(gui.SingleInstance, "acquire", return_value=True), \
                mock.patch.object(gui.tk, "Tk"), mock.patch.object(gui.tk, "PhotoImage"), \
                mock.patch.object(gui, "App") as app_cls:
            gui.main()
        startup = {k: v for k, v in app_cls.call_args.kwargs.items() if k.startswith("startup")}
        self.assertEqual(startup, {"startup_files": [str(p) for p in files]})
        app, _ = self.open_app(**startup)
        app.dialog = mock.Mock()
        app._drain_queues()
        self.check_explained(app, files)

    def test_files_dropped_while_busy_are_reported(self):
        app, _ = self.open_app()
        app.running = True
        try:
            app.handle_dropped_files([str(self.song("a.wav")), str(self.song("b.wav"))])
        finally:
            app.running = False
        self.assertIsNone(app.last_input)
        self.assertIn("2개를 열지 않았습니다", app.status_var.get())

    @unittest.skipUnless(sys.platform == "win32", "Windows 전용 WM_DROPFILES 테스트")
    def test_window_drop_receives_every_file(self):
        import ctypes.wintypes as wt
        files = [self.dir / "memo.txt", self.song("a.wav"), self.song("b.mp3")]
        files[0].write_text("x")
        app, _ = self.open_app(enable_drop=True)
        app.dialog = mock.Mock()
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        payload = struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(map(str, files)) + "\0\0").encode("utf-16-le")
        hmem = kernel32.GlobalAlloc(0x0042, len(payload))
        ctypes.memmove(kernel32.GlobalLock(hmem), payload, len(payload))
        kernel32.GlobalUnlock(hmem)
        user32.SendMessageW(app._drop_target._hwnd, gui._Win32DropTarget.WM_DROPFILES, hmem, 0)
        deadline = time.monotonic() + 0.5
        while app.last_input != str(files[1]) and time.monotonic() < deadline:
            app.root.update()
            time.sleep(0.01)
        self.check_explained(app, files)


class KillswitchPriorityTest(TempAppTest):
    STOP = {"kind": "killswitch", "message": "치명적 결함이 있습니다.", "manual_url": RELEASES}
    ERROR = {"kind": "error", "message": "연결 실패", "manual_url": RELEASES, "_manual": True}

    def safety_app(self):
        ssak_update.set_auto_check_enabled(self.cfg / "update_prefs.json", False)
        app, checks = self.open_app()
        app.dialog = mock.Mock()
        return app, checks[0]["on_result"]

    def test_pending_stop_notice_survives_later_results(self):
        for later in (self.ERROR, {"kind": "uptodate", "_manual": True}, {"kind": "force_update", "latest": "9.0.1"},
                      {"kind": "new_version", "latest": "9.0.0", "_manual": True}):
            with self.subTest(later["kind"]):
                app, safety = self.safety_app()
                app._update = mock.Mock()
                app.running = True
                safety(dict(self.STOP))
                app._drain_queues()
                app._update_results.put(dict(later))
                app._drain_queues()
                app.running = False
                app._show_pending_update()
                app.dialog.assert_called_once()
                self.assertEqual(app.dialog.call_args.args[0], "사용 중지 안내")
                app._update.start.assert_not_called()
                _close_app(app)

    def test_later_failure_never_says_the_app_is_fine_to_use(self):
        app, safety = self.safety_app()
        safety(dict(self.STOP))
        app._drain_queues()
        app._update_results.put(dict(self.ERROR))
        app._drain_queues()
        body = app.dialog.call_args.args[2]
        self.assertNotIn("계속 사용할 수 있습니다", body)
        self.assertIn("치명적 결함", body)

    def test_stop_notice_comes_before_queued_dialogs(self):
        app, _ = self.safety_app()
        app._open_dialog = mock.Mock()
        app._dialog_queue.append(("저장 실패", "h", "b", [], "", None))
        app._pending_update = dict(self.STOP)
        app._show_next_dialog()
        app._open_dialog.assert_not_called()
        self.assertEqual(app.dialog.call_args.args[0], "사용 중지 안내")


if __name__ == "__main__":
    unittest.main()
