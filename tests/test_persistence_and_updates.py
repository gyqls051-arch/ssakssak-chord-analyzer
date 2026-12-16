"""업데이트 알림 설정, 안전 저장·복구, 실사용 버그(5-1~5-4) 회귀 및 수명주기 테스트.

임시 설정 폴더만 사용하며 실제 %LOCALAPPDATA% 와 네트워크에 접속하지 않는다.
"""
import ast
import atexit
import ctypes
import ctypes.wintypes as wt
import gc
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
import tkinter as tk
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ssak_update

fake_analyze = types.ModuleType("analyze")
with mock.patch.dict(sys.modules, {"analyze": fake_analyze}):
    import gui

RELEASES = "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/latest"


def _sample_result(path: str, key: str = "C Major", chords=("C", "Am", "F", "G")) -> dict:
    segments = [(c, float(i * 2), float((i + 1) * 2)) for i, c in enumerate(chords)]
    lines = [
        "코드 진행 분석 결과 (참고용 근사치)",
        f"파일: {path}",
        f"길이: 0:0{len(chords) * 2}   추정 BPM: 120.0",
        f"추정 조성: {key}  (confidence: 0.91)",
        "",
        "코드 진행:",
        *[f"[0:0{int(t0)}-0:0{int(t1)}] {c}" for c, t0, t1 in segments],
        "",
        "감지된 흔한 코드 패턴: I-vi-IV-V",
    ]
    return {
        "segments": segments,
        "key": key,
        "confidence": 0.91,
        "duration": float(len(chords) * 2),
        "tempo": 120.0,
        "report_lines": lines,
    }


_SHARED_TK_ROOT = None


def _get_shared_root() -> tk.Tk:
    global _SHARED_TK_ROOT
    if _SHARED_TK_ROOT is None:
        _SHARED_TK_ROOT = tk.Tk()
        _SHARED_TK_ROOT.withdraw()

        def _cleanup():
            global _SHARED_TK_ROOT
            root, _SHARED_TK_ROOT = _SHARED_TK_ROOT, None
            if root is not None:
                try:
                    root.destroy()
                except tk.TclError:
                    pass

        atexit.register(_cleanup)
    return _SHARED_TK_ROOT


def _close_app(app):
    try:
        app.quit()
    finally:
        gc.collect()


def _make_real_app(tmp_dir: Path, *, start_ipc: bool = False, enable_drop: bool = False,
                   startup_files=()):
    """네트워크 없이 숨긴 실제 Tk Toplevel 창으로 App을 생성한다.

    Windows Tcl/Tk 8.6은 한 프로세스에서 tk.Tk()를 여러 번 생성·파괴할 때
    간헐적으로 tk.tcl 로드 오류가 나므로, 단일 공유 루트 아래 Toplevel을 사용한다.
    (완전 종료·재실행 수명주기 시험은 별도 프로세스의 tk.Tk()로 검증한다.)
    """
    root = tk.Toplevel(_get_shared_root())
    root.withdraw()
    captured_checks = []

    def fake_check(current, info_url, on_result, timeout=ssak_update.CHECK_TIMEOUT, **kwargs):
        captured_checks.append({
            "current": current,
            "info_url": info_url,
            "on_result": on_result,
            "kwargs": kwargs,
        })
        return None

    with mock.patch.object(ssak_update, "check_for_update", side_effect=fake_check), \
            mock.patch.object(gui.UpdateClient, "recover"):
        app = gui.App(root, config_dir=tmp_dir, start_ipc=start_ipc,
                      enable_drop=enable_drop, startup_files=startup_files,
                      enable_warmup=False)
    root.update_idletasks()
    return root, app, captured_checks


class UpdateAlertPrefsTest(unittest.TestCase):
    def test_default_startup_auto_check_and_ui_notice(self):
        with tempfile.TemporaryDirectory() as td:
            root, app, checks = _make_real_app(Path(td))
            try:
                self.assertTrue(app.auto_update_var.get())
                self.assertEqual(len(checks), 1)
                self.assertIs(checks[0]["kwargs"]["client"], app._update_client)
                self.assertFalse(checks[0]["kwargs"]["manual"])
                self.assertTrue(checks[0]["kwargs"]["prefs"].auto_check_enabled)

                # 설정 화면 문구 확인: "꺼도 안전 확인을 위해 한 번 접속합니다"
                texts = []
                for child in root.winfo_children():
                    for sub in child.winfo_children():
                        try:
                            t = sub.cget("text")
                            if t:
                                texts.append(str(t))
                        except tk.TclError:
                            pass
                self.assertIn("시작 시 업데이트 확인", texts)
                self.assertIn("꺼도 안전 확인을 위해 한 번 접속합니다", texts)
            finally:
                _close_app(app)

    def test_auto_check_off_runs_safety_only_killswitch_and_ignores_new_versions(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td)
            ssak_update.set_auto_check_enabled(cfg / "update_prefs.json", False)

            root, app, checks = _make_real_app(cfg)
            try:
                self.assertFalse(app.auto_update_var.get())
                self.assertEqual(len(checks), 1)
                # 안전 확인 1회만 수행 (client=None, 내려받기 없음)
                self.assertIsNone(checks[0]["kwargs"]["client"])
                app.dialog = mock.Mock()
                app._update_client.begin = mock.Mock()

                # 새 버전·강제 업데이트·수동 안내는 모두 무시 (알리지도 내려받지도 않음)
                for kind in ("new_version", "force_update", "manual_update", "uptodate", "error"):
                    checks[0]["on_result"]({
                        "kind": kind,
                        "latest": "2.0.0",
                        "message": "새 버전",
                        "manual_url": RELEASES,
                    })
                    app._drain_queues()
                app.dialog.assert_not_called()
                app._update_client.begin.assert_not_called()

                # killswitch는 예외: 기존 사용 중지 안내를 그대로 표시
                checks[0]["on_result"]({
                    "kind": "killswitch",
                    "message": "치명적 결함이 발견되었습니다.",
                    "manual_url": RELEASES,
                })
                app._drain_queues()
                app.dialog.assert_called_once()
                title, heading, body, buttons = app.dialog.call_args.args
                self.assertEqual(title, "사용 중지 안내")
                self.assertIn("치명적 결함", body)
                btn_labels = [lbl for lbl, _ in buttons]
                self.assertNotIn("7일 동안 안 보기", btn_labels)
                self.assertNotIn("이 버전 건너뛰기", btn_labels)
            finally:
                _close_app(app)

    def test_manual_check_always_runs_shows_version_notes_and_suppression_actions(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td)
            prefs_path = cfg / "update_prefs.json"
            ssak_update.set_auto_check_enabled(prefs_path, False)

            root, app, _ = _make_real_app(cfg)
            try:
                app.dialog = mock.Mock()
                with mock.patch.object(ssak_update, "check_for_update") as check:
                    app.check_updates()
                self.assertTrue(check.call_args.kwargs["manual"])
                self.assertIs(check.call_args.kwargs["client"], app._update_client)

                # 수동 확인 결과에 버전 번호·변경 내용·7일 안 보기·이 버전 건너뛰기 표시
                on_result = check.call_args.args[2]
                on_result({
                    "kind": "manual_update",
                    "latest": "1.0.2",
                    "release_tag": "v1.0.2",
                    "message": "디지털 서명이 없어 수동 안내합니다.",
                    "release_notes": "- m4a 안내 정리\n- 최근 분석 저장",
                    "manual_url": RELEASES,
                    "required": False,
                })
                app._drain_queues()
                app.dialog.assert_called_once()
                _, heading, body, buttons = app.dialog.call_args.args
                self.assertIn("1.0.2", heading)
                self.assertIn(f"{gui.APP_VERSION} → 1.0.2", body)
                self.assertIn("최근 분석 저장", body)
                self.assertIn("시작 시 자동 업데이트 확인이 꺼져 있습니다", body)
                btn_map = dict(buttons)
                self.assertIn("공식 릴리스 페이지 열기", btn_map)
                self.assertIn("7일 동안 안 보기", btn_map)
                self.assertIn("이 버전 건너뛰기", btn_map)

                # "7일 동안 안 보기" 클릭 → update_prefs.json에 원자적 저장
                btn_map["7일 동안 안 보기"]()
                loaded = ssak_update.load_alert_prefs(prefs_path)
                self.assertTrue(loaded.is_snoozed())
                self.assertFalse(loaded.auto_check_enabled)

                # "이 버전 건너뛰기" 클릭 → skipped_version 저장
                btn_map["이 버전 건너뛰기"]()
                loaded2 = ssak_update.load_alert_prefs(prefs_path)
                self.assertEqual(loaded2.skipped_version, "1.0.2")
            finally:
                _close_app(app)

    def test_snooze_and_skip_suppress_auto_alerts_but_allow_newer_and_killswitch(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td)
            prefs_path = cfg / "update_prefs.json"
            ssak_update.skip_update_version(prefs_path, "1.0.2")

            root, app, checks = _make_real_app(cfg)
            try:
                app.dialog = mock.Mock()
                app._update_client.begin = mock.Mock()

                # 건너뛴 1.0.2 자동 알림은 표시하지 않고 내려받지도 않음
                checks[0]["on_result"]({
                    "kind": "manual_update",
                    "latest": "1.0.2",
                    "message": "새 버전",
                    "manual_url": RELEASES,
                    "required": False,
                })
                app._drain_queues()
                app.dialog.assert_not_called()

                checks[0]["on_result"]({
                    "kind": "new_version",
                    "latest": "1.0.2",
                    "release_tag": "v1.0.2",
                    "message": "새 버전",
                    "required": False,
                })
                app._drain_queues()
                app._update_client.begin.assert_not_called()

                # 더 새 버전(1.0.3)은 다시 알림
                checks[0]["on_result"]({
                    "kind": "manual_update",
                    "latest": "1.0.3",
                    "message": "더 새 버전",
                    "manual_url": RELEASES,
                    "required": False,
                })
                app._drain_queues()
                app.dialog.assert_called_once()
                app.dialog.reset_mock()

                # 7일 보류 중에도 killswitch 와 required=True 는 항상 표시
                ssak_update.snooze_update_alerts(prefs_path, days=7)
                app._update_prefs = ssak_update.load_alert_prefs(prefs_path)

                checks[0]["on_result"]({
                    "kind": "manual_update",
                    "latest": "1.0.4",
                    "message": "일반 업데이트",
                    "manual_url": RELEASES,
                    "required": False,
                })
                app._drain_queues()
                app.dialog.assert_not_called()

                checks[0]["on_result"]({
                    "kind": "killswitch",
                    "message": "긴급 중단",
                    "manual_url": RELEASES,
                })
                app._drain_queues()
                app.dialog.assert_called_once()
                app.dialog.reset_mock()

                # 알림 숨김 해제 버튼 동작 확인
                app.clear_update_suppression()
                cleared = ssak_update.load_alert_prefs(prefs_path)
                self.assertIsNone(cleared.snooze_until)
                self.assertIsNone(cleared.skipped_version)
            finally:
                _close_app(app)


class M4aSupportTest(unittest.TestCase):
    def test_m4a_not_advertised_in_gui_or_analyze_or_readme(self):
        self.assertNotIn(".m4a", gui.SUPPORTED_AUDIO_EXTS)
        for _label, pattern in gui.AUDIO_FILETYPES:
            self.assertNotIn("m4a", pattern.lower())

        tree = ast.parse((ROOT / "analyze.py").read_text(encoding="utf-8"))
        exts = None
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "SUPPORTED_EXTS":
                        exts = ast.literal_eval(node.value)
        self.assertEqual(exts, (".mp3", ".wav", ".flac", ".ogg"))

        cause, action = gui.explain_failure("[오류] 지원하지 않는 포맷입니다: .m4a (mp3/wav/flac/ogg 지원)")
        self.assertIn("디코더", cause)
        self.assertNotIn("m4a", action.lower())
        self.assertIn("wav", action.lower())

        _cause2, action2 = gui.explain_failure("[오류] 지원하지 않는 포맷입니다: .wma")
        self.assertNotIn("m4a", action2.lower())

    def test_dropping_m4a_rejects_with_guidance_and_keeps_state(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            m4a = Path(td) / "voice.m4a"
            m4a.write_bytes(b"fake-m4a")
            root, app, _ = _make_real_app(cfg)
            try:
                app.handle_dropped_files([str(m4a)])
                self.assertIsNone(app.last_input)
                self.assertIn("m4a", app.status_var.get().lower())
            finally:
                _close_app(app)


class StatePersistenceTest(unittest.TestCase):
    def test_atomic_save_and_corruption_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "state.json"
            saved = gui.save_app_state(state_path, {
                "use_sevenths": False,
                "last_dir": str(Path(td)),
                "window_geometry": {"width": 900, "height": 620, "x": 100, "y": 80},
            })
            self.assertFalse(saved["use_sevenths"])
            # 임시 파일 잔여 없음
            self.assertEqual([p.name for p in Path(td).iterdir()], ["state.json"])

            loaded = gui.load_app_state(state_path)
            self.assertFalse(loaded["use_sevenths"])
            self.assertEqual(loaded["window_geometry"], {"width": 900, "height": 620, "x": 100, "y": 80})

            # 다양한 손상 형태에서 안전 기본값으로 복구
            for corrupt in (
                b"{broken json",
                b"[]",
                b"\xff\xfe\x00\x01",
                b'{"use_sevenths": "nope", "window_geometry": {"width": true, "height": 500}}',
            ):
                state_path.write_bytes(corrupt)
                recovered = gui.load_app_state(state_path)
                self.assertEqual(recovered, gui.default_app_state())

            # 크기 상한 초과 파일도 안전 복구
            state_path.write_bytes(b" " * (gui._MAX_STATE_BYTES + 10))
            self.assertEqual(gui.load_app_state(state_path), gui.default_app_state())

            # 최근 분석은 별도 파일: 저장한 그대로 읽히고, 손상되면 빈 목록
            recent_path = Path(td) / "recent.json"
            entry = gui.build_recent_entry(str(Path(td) / "song.wav"), _sample_result("song.wav"), False, (7, 9))
            self.assertEqual(gui.save_recent_analyses(recent_path, [entry]), [entry])
            self.assertEqual(gui.load_recent_analyses(recent_path), [entry])
            for corrupt in (b"{broken", b"[]", b'{"recent_analyses": ["bad"]}', b"[" * 100_000):
                recent_path.write_bytes(corrupt)
                self.assertEqual(gui.load_recent_analyses(recent_path), [])

            # update_prefs.json 손상 복구도 확인
            prefs_path = Path(td) / "update_prefs.json"
            prefs_path.write_bytes(b"{corrupt")
            prefs = ssak_update.load_alert_prefs(prefs_path)
            self.assertEqual(prefs, ssak_update.UpdateAlertPrefs())

    def test_recent_analyses_deduplicates_and_caps_at_10(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            root, app, _ = _make_real_app(cfg)
            try:
                for i in range(12):
                    p = str(Path(td) / f"song_{i:02d}.wav")
                    app._record_recent_analysis(p, _sample_result(p, key="C Major"), True)
                recent = app._recent
                self.assertEqual(len(recent), gui.MAX_RECENT_ANALYSES)
                self.assertTrue(recent[0]["path"].endswith("song_11.wav"))
                self.assertTrue(recent[-1]["path"].endswith("song_02.wav"))

                # 이미 있는 곡을 다시 분석하면 중복 없이 맨 앞으로 이동
                re_path = str(Path(td) / "song_05.wav")
                app._record_recent_analysis(re_path, _sample_result(re_path, key="A Minor"), False)
                recent2 = app._recent
                self.assertEqual(len(recent2), gui.MAX_RECENT_ANALYSES)
                self.assertEqual(recent2[0]["path"], re_path)
                self.assertEqual(recent2[0]["key"], "A Minor")
                self.assertEqual(sum(1 for e in recent2 if e["path"] == re_path), 1)
            finally:
                _close_app(app)

    def test_full_real_tk_lifecycle_with_temp_config_dir(self):
        """실행 → 핵심 작업(분석) → 설정 변경 → 완전 종료 → 별도 프로세스 재실행 → 상태 유지 통합 검증."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg = base / "temp_config"
            song_dir = base / "music"
            song_dir.mkdir()
            song = song_dir / "demo_track.wav"
            song.write_bytes(b"RIFF0000WAVE")
            exported_txt = base / "exported.txt"

            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["SSAK_CHORD_CONFIG_DIR"] = str(cfg)

            session1 = textwrap.dedent(f"""
                import pathlib, sys, time, tkinter as tk, types
                from unittest import mock

                sys.path.insert(0, {str(ROOT)!r})
                fake_analyze = types.ModuleType("analyze")
                def fake_run(input_path, output_path=None, use_sevenths=True):
                    print("[1/6] 오디오 로드 중")
                    print("[6/6] 결과 정리 중")
                    return {{
                        "segments": [("G", 0.0, 2.0), ("D", 2.0, 4.0), ("Em", 4.0, 6.0), ("C", 6.0, 8.0)],
                        "key": "G Major",
                        "confidence": 0.91,
                        "duration": 8.0,
                        "tempo": 120.0,
                        "report_lines": ["코드 진행 분석 결과", f"파일: {{input_path}}", "추정 조성: G Major"],
                    }}
                fake_analyze.analyze = fake_run
                sys.modules["analyze"] = fake_analyze
                import ssak_update, gui

                root = tk.Tk()
                root.attributes("-alpha", 0.0)
                with mock.patch.object(ssak_update, "check_for_update", return_value=None), \\
                     mock.patch.object(gui.UpdateClient, "recover"):
                    app = gui.App(root, start_ipc=False, enable_drop=False, enable_warmup=False)
                root.update()

                app.set_file({str(song)!r})
                app.on_analyze()
                deadline = time.monotonic() + 5.0
                while app.running and time.monotonic() < deadline:
                    app._drain_queues()
                    root.update()
                    time.sleep(0.02)
                assert not app.running
                assert app.result.get("key") == "G Major"
                assert str(app.doc_btn.cget("state")) == "normal"

                # 설정 변경: 7th 끄기, 자동 업데이트 확인 끄기, 창 크기 변경
                app.sevenths_var.set(False)
                app.on_toggle_sevenths()
                app.auto_update_var.set(False)
                app.on_toggle_auto_update()
                root.geometry("920x640+120+80")
                root.update()
                app.quit()
            """)
            r1 = subprocess.run([sys.executable, "-B", "-c", session1],
                                env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r1.returncode, 0, f"session1 failed:\nSTDOUT:\n{r1.stdout}\nSTDERR:\n{r1.stderr}")

            self.assertTrue((cfg / "state.json").is_file())
            self.assertTrue((cfg / "update_prefs.json").is_file())

            session2 = textwrap.dedent(f"""
                import pathlib, sys, time, tkinter as tk, types
                from unittest import mock

                sys.path.insert(0, {str(ROOT)!r})
                fake_analyze = types.ModuleType("analyze")
                fake_analyze.write_report = lambda lines, path: (
                    pathlib.Path(path).write_text("\\n".join(lines), encoding="utf-8"), True
                )[1]
                sys.modules["analyze"] = fake_analyze
                import ssak_update, gui

                checks = []
                def fake_check(current, info_url, on_result, timeout=4.0, **kwargs):
                    checks.append(kwargs)
                    return None

                root = tk.Tk()
                root.withdraw()
                with mock.patch.object(ssak_update, "check_for_update", side_effect=fake_check), \\
                     mock.patch.object(gui.UpdateClient, "recover"):
                    app = gui.App(root, start_ipc=False, enable_drop=False, enable_warmup=False)
                root.update_idletasks()

                assert app.sevenths_var.get() is False
                assert app.auto_update_var.get() is False
                assert len(checks) == 1 and checks[0].get("client") is None
                assert app._state["last_dir"] == {str(song_dir)!r}
                assert app._state["window_geometry"]["width"] == 920
                assert app._state["window_geometry"]["height"] == 640
                assert app.result.get("key") == "G Major"
                assert app.result_input == {str(song)!r}
                assert str(app.doc_btn.cget("state")) == "normal"
                assert str(app.image_btn.cget("state")) == "normal"
                assert str(app.midi_btn.cget("state")) == "normal"
                assert "demo_track.wav" in app.result_banner_var.get()

                app._ask_save_path = lambda *a: {str(exported_txt)!r}
                app.export_doc()
                deadline = time.monotonic() + 5.0
                while app.exporting and time.monotonic() < deadline:
                    app._drain_queues()
                    root.update()
                    time.sleep(0.02)
                app.quit()
            """)
            r2 = subprocess.run([sys.executable, "-B", "-c", session2],
                                env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r2.returncode, 0, f"session2 failed:\nSTDOUT:\n{r2.stdout}\nSTDERR:\n{r2.stderr}")
            self.assertTrue(exported_txt.is_file())
            self.assertIn("G Major", exported_txt.read_text(encoding="utf-8"))


class PreservePreviousResultTest(unittest.TestCase):
    def test_selecting_another_file_preserves_previous_result_and_banner(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            song_a = Path(td) / "songA.mp3"
            song_b = Path(td) / "songB.mp3"
            song_a.write_bytes(b"a")
            song_b.write_bytes(b"b")
            fake_analyze.analyze = lambda input_path, **kw: _sample_result(input_path, key="C Major")

            root, app, _ = _make_real_app(cfg)
            try:
                app.set_file(str(song_a))
                app.on_analyze()
                deadline = time.monotonic() + 5.0
                while app.running and time.monotonic() < deadline:
                    app._drain_queues()
                    time.sleep(0.02)

                # 다른 파일 선택만 했을 때 이전 결과가 유지됨
                app.set_file(str(song_b))
                self.assertEqual(app.last_input, str(song_b))
                self.assertEqual(app.result_input, str(song_a))
                self.assertEqual(app.result.get("key"), "C Major")
                self.assertEqual(str(app.doc_btn.cget("state")), "normal")
                self.assertEqual(str(app.image_btn.cget("state")), "normal")
                self.assertEqual(str(app.midi_btn.cget("state")), "normal")
                banner = app.result_banner_var.get()
                self.assertIn("songA.mp3", banner)
                self.assertIn("songB.mp3", banner)

                # 내보내기 기본 원본 경로도 결과의 곡(songA)을 사용
                self.assertEqual(app._result_source(), str(song_a))
            finally:
                _close_app(app)

    def test_failed_new_analysis_restores_previous_result(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            song_a = Path(td) / "songA.mp3"
            song_b = Path(td) / "songB.mp3"
            song_a.write_bytes(b"a")
            song_b.write_bytes(b"b")

            def analyze_fn(input_path, **kw):
                if input_path == str(song_a):
                    print("[6/6] 완료")
                    return _sample_result(input_path, key="F Major")
                print("[오류] 오디오 로드 실패: corrupt", file=sys.stderr)
                sys.exit(1)

            fake_analyze.analyze = analyze_fn
            root, app, _ = _make_real_app(cfg)
            try:
                app.dialog = mock.Mock()
                app.set_file(str(song_a))
                app.on_analyze()
                deadline = time.monotonic() + 5.0
                while app.running and time.monotonic() < deadline:
                    app._drain_queues()
                    time.sleep(0.02)
                self.assertEqual(app.result.get("key"), "F Major")

                # 두 번째 곡 분석 실패 시 이전 곡 결과 복원 + 실패 안내 표시
                app.set_file(str(song_b))
                app.on_analyze()
                deadline = time.monotonic() + 5.0
                while app.running and time.monotonic() < deadline:
                    app._drain_queues()
                    time.sleep(0.02)

                self.assertEqual(app.result.get("key"), "F Major")
                self.assertEqual(app.result_input, str(song_a))
                self.assertEqual(str(app.doc_btn.cget("state")), "normal")
                app.dialog.assert_called_once()
                self.assertIn("songB.mp3", app.dialog.call_args.args[1])
            finally:
                _close_app(app)


class DragDropAndIpcTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows 전용 WM_DROPFILES 테스트")
    def test_win32_wm_dropfiles_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            song = Path(td) / "드롭 테스트.mp3"
            song.write_bytes(b"mp3")

            root, app, _ = _make_real_app(cfg, enable_drop=True)
            try:
                self.assertIsNotNone(app._drop_target)
                hwnd = app._drop_target._hwnd
                self.assertTrue(hwnd)

                user32 = ctypes.WinDLL("user32", use_last_error=True)
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
                user32.SendMessageW.restype = ctypes.c_ssize_t
                kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
                kernel32.GlobalAlloc.restype = ctypes.c_void_p
                kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
                kernel32.GlobalLock.restype = ctypes.c_void_p
                kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
                kernel32.GlobalUnlock.restype = wt.BOOL

                payload = struct.pack("<IiiII", 20, 0, 0, 0, 1) + (str(song) + "\0\0").encode("utf-16-le")
                hmem = kernel32.GlobalAlloc(0x0042, len(payload))
                ptr = kernel32.GlobalLock(hmem)
                ctypes.memmove(ptr, payload, len(payload))
                kernel32.GlobalUnlock(hmem)

                user32.SendMessageW(hwnd, gui._Win32DropTarget.WM_DROPFILES, hmem, 0)
                deadline = time.monotonic() + 0.5
                while app.last_input != str(song) and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)

                self.assertEqual(app.last_input, str(song))
            finally:
                _close_app(app)

    def test_ipc_handoff_to_running_app_and_rejects_bad_token(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            song = Path(td) / "second_launch.wav"
            song.write_bytes(b"wav")

            root, app, _ = _make_real_app(cfg, start_ipc=True)
            try:
                self.assertTrue((cfg / "instance.json").is_file())
                ok = gui.send_to_running_instance(cfg, [str(song)])
                self.assertTrue(ok)
                app._drain_queues()
                self.assertEqual(app.last_input, str(song))

                # 잘못된 토큰은 거부
                info = json.loads((cfg / "instance.json").read_text(encoding="utf-8"))
                import socket
                with socket.create_connection(("127.0.0.1", info["port"]), timeout=1.0) as s:
                    s.sendall(b'{"token":"wrong","action":"open","path":"x.wav"}\n')
                    self.assertEqual(s.recv(128), b"")
            finally:
                _close_app(app)
            # 종료 후 instance.json 정리됨
            self.assertFalse((cfg / "instance.json").exists())

    def test_main_handoff_skips_duplicate_messagebox_when_delivered(self):
        with tempfile.TemporaryDirectory() as td:
            song = Path(td) / "dropped.mp3"
            song.write_bytes(b"mp3")
            with mock.patch.object(sys, "argv", ["gui.py", str(song)]), \
                    mock.patch.object(gui.SingleInstance, "acquire", return_value=False), \
                    mock.patch.object(gui, "send_to_running_instance", return_value=True) as send_fn, \
                    mock.patch.object(gui.tk, "Tk") as tk_root, \
                    mock.patch.object(gui.ui_kit, "show_notice") as notice, \
                    mock.patch.object(gui, "App") as app_cls:
                gui.main()
            send_fn.assert_called_once()
            self.assertEqual(send_fn.call_args.args[1], [str(song)])
            notice.assert_not_called()
            app_cls.assert_not_called()
            tk_root.return_value.destroy.assert_called_once()


class OffcutBannerTest(unittest.TestCase):
    def test_bundled_banner_asset_and_packaging_specs(self):
        banner = ROOT / "assets" / "brand" / "banner.png"
        self.assertTrue(banner.is_file())
        data = banner.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (1680, 200))
        # PyInstaller 빌드 설정이 assets/brand 폴더를 동봉한다
        for spec_name in ("SsakSsakChordAnalyzer.spec", "build_exe.bat", ".github/workflows/release.yml"):
            self.assertIn("assets/brand", (ROOT / spec_name).read_text(encoding="utf-8"), spec_name)

    def test_banner_renders_offline_with_ad_badge_alt_text_ratio_and_exact_url(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            # 모든 네트워크 접속을 차단한 상태에서도 배너가 표시되어야 한다
            with mock.patch("socket.create_connection", side_effect=OSError("offline")), \
                    mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
                root, app, _ = _make_real_app(cfg)
                try:
                    self.assertIsNotNone(app._ad_banner_photo)
                    pw, ph = app._ad_banner_photo.width(), app._ad_banner_photo.height()
                    self.assertGreater(pw, 0)
                    self.assertGreater(ph, 0)
                    self.assertAlmostEqual(pw / ph, 1680 / 200, delta=0.35)

                    self.assertEqual(app.ad_badge.cget("text"), "AD")
                    alt = app.ad_banner_label.cget("text")
                    self.assertEqual(alt, gui.OFFCUT_ALT_TEXT)
                    self.assertIn("AD", alt)
                    for forbidden in ("자매", "패밀리", "같은 개발자", "우리가 만든"):
                        self.assertNotIn(forbidden, alt)

                    self.assertEqual(gui.OFFCUT_URL, "https://www.offcut.dev/")
                    with mock.patch.object(gui.webbrowser, "open", return_value=True) as browser:
                        app.visit(gui.OFFCUT_URL)
                    browser.assert_called_once_with("https://www.offcut.dev/")

                    # 이미지 누락 시에도 크래시 없이 대체 텍스트로 폴백
                    app._ad_banner_path = Path(td) / "missing_banner.png"
                    app._update_ad_banner_image(700)
                    self.assertIsNone(app._ad_banner_photo)
                    self.assertEqual(app.ad_banner_label.cget("text"), gui.OFFCUT_ALT_TEXT)
                finally:
                    _close_app(app)

    def test_banner_does_not_overlap_functional_controls_at_default_min_and_large(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            root, app, _ = _make_real_app(cfg)
            try:
                root.attributes("-alpha", 0.0)
                root.deiconify()

                controls = [
                    app.open_btn, app.analyze_btn, app.doc_btn, app.image_btn,
                    app.midi_btn, app.recent_combo, app.cancel_btn, app.progress,
                    app.result_banner, app.text, app.auto_update_check, app.update_btn,
                ]

                for w, h in ((760, 560), (640, 420), (1100, 720)):
                    root.geometry(f"{w}x{h}+60+60")
                    root.update()
                    app._update_ad_banner_image(app.adbar.winfo_width() or w)
                    root.update()

                    ad_y = app.adbar.winfo_y()
                    ad_h = app.adbar.winfo_height()
                    self.assertGreater(ad_h, 20)
                    self.assertLessEqual(ad_y + ad_h, root.winfo_height() + 2)

                    # AD 배지와 배너 이미지가 겹치지 않고 둘 다 보임
                    self.assertGreater(app.ad_badge.winfo_width(), 10)
                    self.assertLessEqual(
                        app.ad_badge.winfo_x() + app.ad_badge.winfo_width(),
                        app.ad_banner_label.winfo_x() + 1,
                    )

                    # 모든 기능 위젯이 배너 위에 위치하며 겹치지 않음
                    for ctrl in controls:
                        top_y = ctrl.winfo_rooty()
                        bot_y = top_y + ctrl.winfo_height()
                        ad_root_y = app.adbar.winfo_rooty()
                        self.assertGreater(ctrl.winfo_width(), 0)
                        self.assertGreater(ctrl.winfo_height(), 0)
                        self.assertLessEqual(bot_y, ad_root_y + 1)

                    # 결과 텍스트 영역도 최소 창 크기에서 충분히 확보됨
                    self.assertGreaterEqual(app.text.winfo_height(), 80)

                    # 배너 이미지 비율 유지 확인
                    self.assertIsNotNone(app._ad_banner_photo)
                    pw, ph = app._ad_banner_photo.width(), app._ad_banner_photo.height()
                    self.assertAlmostEqual(pw / ph, 1680 / 200, delta=0.35)
            finally:
                _close_app(app)


if __name__ == "__main__":
    unittest.main()
