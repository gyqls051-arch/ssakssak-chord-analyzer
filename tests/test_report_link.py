"""'문제 보내기': 주소에 개인 정보가 안 들어가는지, 길이 제한, 한글. 브라우저를 열지 않는다."""
from pathlib import Path
import sys
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_persistence_and_updates import gui  # noqa: E402
from test_review_regressions import TempAppTest  # noqa: E402

report_link = gui.report_link
SECRET_RAW = ('Traceback (most recent call last):\n  File "C:\\Users\\minsu\\app\\gui.py", line 1\n'
              "FileNotFoundError: 파일을 찾을 수 없습니다: C:\\Users\\minsu\\Music\\내 비밀 노래.mp3 "
              "minsu@example.com https://youtu.be/abc?token=abcdef123456")
SECRETS = ("minsu", "Users", "Music", "비밀", "노래.mp3", "example.com", "youtu", "abcdef", "token", "\\")


def values(url):
    base, _, fragment = url.partition("#")
    assert base == "https://www.ssakkimchi.com/report.html", base
    return dict(urllib.parse.parse_qsl(fragment)), fragment


class UrlTest(unittest.TestCase):
    def test_only_allowed_fields_and_no_personal_data(self):
        cause, _ = gui.explain_failure(SECRET_RAW)
        url = report_link.build_url("1.0.3", "Windows 11 build 26200", "file-access",
                                    report_link.failure_summary(SECRET_RAW, cause))
        got, _ = values(url)
        self.assertEqual(set(got), {"v", "app", "av", "os", "kind", "err"})
        self.assertEqual((got["v"], got["app"], got["av"]), ("1", "chord-analyzer", "1.0.3"))
        self.assertIn("FileNotFoundError", got["err"])
        for secret in SECRETS:
            self.assertNotIn(secret, urllib.parse.unquote_plus(url))

    def test_long_korean_error_is_cut_to_the_limit(self):
        got, fragment = values(report_link.build_url("1.0.3", "Windows 10 build 19045", "other", "가" * 2000))
        self.assertLessEqual(len(fragment), 1600)
        self.assertGreater(len(got["err"]), 100)
        self.assertEqual(set(got["err"]), {"가"})
        got, _ = values(report_link.build_url("1.0.3", "W" * 200, "other", "a" * 2000))
        self.assertEqual((len(got["err"]), len(got["os"])), (600, 80))

    def test_only_this_page_is_allowed(self):
        self.assertTrue(gui.is_allowed_url(report_link.build_url("1.0.3", "Windows 11", "other", "한글 오류")))
        for url in ("https://www.ssakkimchi.com/", "https://www.ssakkimchi.com/report.html?a=1",
                    "https://www.ssakkimchi.com/report.html.evil#v=1", "https://ssakkimchi.com/report.html#v=1"):
            self.assertFalse(gui.is_allowed_url(url), url)


class ButtonTest(TempAppTest):
    def test_settings_button_opens_the_page(self):
        app, _ = self.open_app()
        with mock.patch.object(gui.webbrowser, "open", return_value=True) as opened:
            app.report_btn.invoke()
        got, _ = values(opened.call_args.args[0])
        self.assertEqual((got["av"], got["kind"], got.get("err", "")), (gui.APP_VERSION, "other", ""))

    def test_failed_analysis_dialog_sends_fixed_text_only(self):
        app, _ = self.open_app()
        app.dialog = mock.Mock()
        app._worker_result = {"error": SECRET_RAW}
        app._analyzing_input = "C:/Users/minsu/Music/내 비밀 노래.mp3"
        app.finish()
        buttons = dict(app.dialog.call_args.args[3])
        with mock.patch.object(gui.webbrowser, "open", return_value=True) as opened:
            buttons["문제 보내기"]()
        url = opened.call_args.args[0]
        self.assertEqual(values(url)[0]["kind"], "file-access")
        for secret in SECRETS:
            self.assertNotIn(secret, urllib.parse.unquote_plus(url))

    def test_no_browser_copies_and_says_so(self):
        app, _ = self.open_app()
        with mock.patch.object(gui.webbrowser, "open", return_value=False), \
                mock.patch.object(app.root, "clipboard_clear"), \
                mock.patch.object(app.root, "clipboard_append") as copied:
            app.send_report()
        self.assertIn("report.html#", copied.call_args.args[0])
        self.assertIn("열지 못했습니다", app.status_var.get())


if __name__ == "__main__":
    unittest.main()
