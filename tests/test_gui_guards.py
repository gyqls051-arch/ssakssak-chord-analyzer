"""librosa 없이 도는 화면·업데이트·배포 설정 테스트. 창을 띄우거나 네트워크에 접속하지 않는다."""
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
import ssak_installer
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
    app._cancel = threading.Event()
    app._update_installing = app._update_requested = False
    app._pending_update = None
    app._update_client = mock.Mock()
    app.status_var, app.progress = Var(), {}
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
                mock.patch.object(gui.messagebox, "showinfo") as notice, \
                mock.patch.object(gui, "App") as app:
            gui.main()
        app.assert_not_called()
        self.assertIn("이미", notice.call_args.args[1])
        tk_root.return_value.destroy.assert_called_once()
        tk_root.return_value.mainloop.assert_not_called()


class UrlTest(unittest.TestCase):
    def test_allowed(self):
        for url in (RELEASES, gui.OFFCUT_URL, "https://www.offcut.dev"):
            self.assertTrue(gui.is_allowed_url(url), url)

    def test_rejected(self):
        for url in (None, "", "http://www.offcut.dev/", "https://offcut.dev.evil.com/",
                    "https://www.offcut.dev@evil.com/", "https://www.offcut.dev:444/",
                    "https://www.offcut.dev\\@evil.com/", "https://www.offcut.dev/\n",
                    "javascript:alert(1)", "file:///C:/Windows", "https://github.com/evil/x/releases/latest",
                    RELEASES + "/../../evil", "https://[bad"):
            self.assertFalse(gui.is_allowed_url(url), url)

    def test_open_url_never_passes_rejected_address_to_browser(self):
        with mock.patch.object(gui.webbrowser, "open", return_value=True) as browser:
            self.assertFalse(gui.open_url("https://evil.example/"))
            browser.assert_not_called()
            self.assertTrue(gui.open_url(RELEASES))
            browser.assert_called_once_with(RELEASES)


class UpdateTest(unittest.TestCase):
    def test_check_passes_client_for_preflight(self):
        app = make_app()
        with mock.patch.object(ssak_update, "check_for_update") as check:
            app.check_updates()
        self.assertIs(check.call_args.kwargs["client"], app._update_client)

    def test_new_version_passes_tag_and_hash(self):
        for kind in ("new_version", "force_update"):
            app = make_app()
            app._on_update_result({"kind": kind, "latest": "1.0.2", "release_tag": "v1.0.2", "sha256": "a" * 64})
            app._update_client.begin.assert_called_once_with("1.0.2", release_tag="v1.0.2", sha256="a" * 64)

    def test_call_matches_real_client_signature(self):
        with mock.patch.object(ssak_installer.Client, "_run"):
            client = ssak_installer.Client(
                ssak_installer.Config("ssakssak-chord-analyzer", "x.exe", "portable", "x"), "1.0.1", print)
            app = make_app()
            app._update_client = client
            app._on_update_result({"kind": "new_version", "latest": "1.0.2", "release_tag": "v1.0.2", "sha256": ""})
            client.worker.join(5)
        self.assertEqual(client.state, "preparing")

    def test_unsigned_app_gets_reason_and_release_button(self):
        """원격 정보부터 안내창까지: 서명 없는 앱은 내려받지 않고 수동 안내로 간다."""
        app = make_app()
        app._update_client = ssak_installer.Client(
            ssak_installer.Config("ssakssak-chord-analyzer", "x.exe", "portable", "x"), "1.0.1", print)
        unsigned = ssak_installer.UpdateError("x", reason="unsigned_current")
        with mock.patch.object(ssak_update, "fetch_version_json", return_value={"latest_version": "1.0.2"}), \
                mock.patch.object(ssak_installer, "_current_signer", side_effect=unsigned), \
                mock.patch.object(app._update_client, "begin") as begin:
            ssak_update.check_for_update("1.0.1", gui.VERSION_INFO_URL, app._update_results.put,
                                         client=app._update_client).join(5)
            app._on_update_result(app._update_results.get_nowait())
        begin.assert_not_called()
        _, heading, body, buttons = app.dialog.call_args.args
        self.assertIn("1.0.2", heading)
        self.assertIn("디지털 서명이 없어", body)
        with mock.patch.object(gui.webbrowser, "open", return_value=True) as browser:
            dict(buttons)["공식 릴리스 페이지 열기"]()
        browser.assert_called_once_with(RELEASES)

    def test_failure_offers_page_and_retry(self):
        app = make_app()
        app._update_installing = True
        app._on_update_result({"kind": "install_error", **ssak_installer.manual_update_info(
            "ssakssak-chord-analyzer", "hash_mismatch")})
        self.assertFalse(app._update_installing)
        self.assertEqual(labels(app), ["공식 릴리스 페이지 열기", "다시 시도", "닫기"])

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
        app._on_update_result({"kind": "install_ready"})
        app.dialog.assert_not_called()
        app.result["segments"] = [("C", 0, 1)]
        app.finish()
        app.dialog.assert_called_once()
        app._update_client.install.assert_not_called()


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


class PackagingTest(unittest.TestCase):
    def requirements(self):
        lines = [x.strip() for x in read("requirements.txt").splitlines()]
        return [x for x in lines if x and not x.startswith("#")]

    def test_requirements_are_bounded(self):
        for line in self.requirements():
            self.assertRegex(line, r"^[a-z0-9_-]+>=[\d.]+,<[\d.]+$")

    def test_requirements_cover_imports_and_notices(self):
        names = {re.match(r"[\w-]+", x)[0] for x in self.requirements()}
        imports = set(re.findall(r"^\s*(?:import|from) (\w+)", read("analyze.py") + read("gui.py"), re.M))
        local = {"analyze", "ssak_update", "ssak_installer", "version"}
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
        publish = workflow.split("gh release create", 1)[1].split("- name:", 1)[0]
        for asset in ("SsakSsakChordAnalyzer.exe", "SHA256SUMS.txt", "LICENSE", "THIRD_PARTY_LICENSES.md", "README.md"):
            self.assertIn(asset, publish)
        self.assertLess(workflow.index("sign_release.ps1"), workflow.index("Write SHA256SUMS"))

    def test_version_files_agree(self):
        version = re.search(r'APP_VERSION = "([^"]+)"', read("version.py"))[1]
        self.assertIn(f"'ProductVersion','{version}'", read("version_info.txt"))

    def test_shared_copies_match_source(self):
        common = ROOT.parent / "공용"
        if not common.is_dir():
            self.skipTest("공용 폴더가 없는 환경 (CI)")
        for source, copy in (("ssak_update.py",) * 2, ("ssak_installer.py",) * 2, ("FREEWARE_LICENSE.txt", "LICENSE")):
            self.assertEqual((common / source).read_bytes(), (ROOT / copy).read_bytes(), copy)

    def test_no_personal_account_in_sources(self):
        needles = ("rlagyqls" + "051", "@" + "gmail.com", "gh" + "p_", "github" + "_pat_")
        for path in ROOT.rglob("*"):
            rel = path.relative_to(ROOT)
            if path.is_file() and path.suffix in {".py", ".md", ".txt", ".yml", ".bat", ".ps1", ".json", ".ini"} \
                    and not any(part.startswith(".") and part != ".github" or part in {"dist", "build"} for part in rel.parts):
                text = path.read_text(encoding="utf-8")
                for needle in needles:
                    self.assertNotIn(needle, text, rel)


if __name__ == "__main__":
    unittest.main()
