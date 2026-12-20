"""새 화면: 상태마다 보이는 것, 작은 창, 글자 대비, 실행 파일에 묶이는 것. 네트워크에 접속하지 않는다."""
from dataclasses import fields
import os
from pathlib import Path
import re
import sys
import threading
import tkinter as tk
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_persistence_and_updates import ROOT, _sample_result, fake_analyze, gui  # noqa: E402
from test_review_regressions import TempAppTest, analyze_file, dense_result  # noqa: E402

ui_kit = gui.ui_kit
LONG = "2026 봄 정기연주회 실황 녹음 최종본 진짜최종 (보컬 빼고 기타 반주만 남긴 버전) v12_master_edit.wav"


class ScreenTest(TempAppTest):
    def show(self, width=960, height=700, **kw):
        app, _ = self.open_app(**kw)
        app.root.attributes("-alpha", 0.0)
        app.root.geometry(f"{app.px(width)}x{app.px(height)}+0+0")
        app.root.deiconify()
        app.root.update()
        return app

    def primary(self, app):
        return [b.cget("text") for b in (app.open_btn, app.analyze_btn, app.midi_btn, app.doc_btn, app.image_btn)
                if "Primary" in b.cget("style")]

    def on_top(self, app):
        """겹쳐 둔 본문 셋 가운데 맨 앞에 있는 것."""
        front = app.body.winfo_children()[-1]  # Tk 는 쌓인 순서대로 알려 준다
        return {str(app.text.frame): "text", str(app.cards): "cards", str(app.guide): "guide"}[str(front)]

    def test_only_the_next_button_is_pink(self):
        app = self.show()
        self.assertEqual(self.primary(app), ["음원 열기"])
        app.set_file(str(self.song("a.wav")))
        self.assertEqual(self.primary(app), ["분석 시작"])
        analyze_file(app, self.song("a.wav"))
        self.assertEqual(self.primary(app), ["MIDI"])
        self.assertEqual(app.analyze_btn.cget("text"), "다시 분석")
        app.set_file(str(self.song("a.wav")))  # 같은 곡을 또 골라도 안내와 단추 이름이 같다
        self.assertIn("[다시 분석]", app.status_var.get())
        app.set_file(str(self.song("b.wav")))
        self.assertEqual(self.primary(app), ["분석 시작"])

    def test_window_icon_has_every_size(self):
        app = self.show()
        # App 이 첫 창을 만들 때 스스로 앱 그림을 붙인다 (캡처·시험에서도 기본 깃털이 남지 않는다)
        self.assertEqual([i.width() for i in app.root._brand_icon], [16, 20, 24, 32, 40, 48, 64, 128, 256])
        ui_kit.set_window_icon(app.root)
        self.assertEqual([i.width() for i in app.root._brand_icon], [16, 20, 24, 32, 40, 48, 64, 128, 256])

    def test_dialog_uses_brand_icon_and_title_bar_style(self):
        app = self.show()
        win = app.dialog("시험 안내", "제목", "본문", [("확인", None)])
        self.assertIsNotNone(win)
        self.assertTrue(win._ssak_title_bar_bound)
        win.event_generate("<Escape>")
        app.root.update()

    def test_short_path_keeps_file_and_folder_names(self):
        path = "C:/Users/user/AppData/Local/Temp/ssak-chord-capture-song-abc/테스트 곡.wav"
        self.assertEqual(gui._short_path(path), "ssak-chord-capture-song-abc/테스트 곡.wav")
        self.assertEqual(gui._short_path("C:/a.wav"), "a.wav")
        self.assertEqual(gui._short_path(""), "")

    def test_header_shows_short_path_and_tooltip_has_full_path(self):
        app = self.show()
        path = str(self.song("테스트 곡.wav"))
        analyze_file(app, path)
        app.root.update()
        shown = app.path_label.cget("text")
        self.assertNotIn(os.path.dirname(os.path.dirname(path)), shown)
        self.assertTrue(shown.endswith("/테스트 곡.wav") or shown == "테스트 곡.wav", shown)
        self.assertEqual(app._full_path, path)
        self.assertEqual(app._path_tooltip._text_getter(), path)

    def test_first_screen_puts_open_button_and_steps_in_the_middle(self):
        app = self.show()
        self.assertTrue(app.guide_cta.winfo_ismapped())
        self.assertEqual(app.guide_cta.cget("text"), "음원 열기")
        self.assertTrue(app.guide_steps.winfo_ismapped())
        for word in ("열기", "분석", "저장"):
            self.assertIn(word, app.guide_steps.cget("text"))
        app.set_file(str(self.song("a.wav")))
        app.root.update()
        self.assertFalse(app.guide_cta.winfo_ismapped())
        self.assertTrue(app.guide_steps.winfo_ismapped())

    def test_header_and_notice_tell_which_song_is_shown(self):
        app = self.show()
        self.assertFalse(app.result_banner.winfo_manager())
        analyze_file(app, self.song("a.wav"), {**_sample_result("a.wav"), "key_label": "C Major 또는 A Minor"})
        self.assertEqual(app.title_label.cget("text"), "a")
        self.assertEqual(app.key_label.cget("text"), "C Major 또는 A Minor")
        self.assertFalse(app.result_banner.winfo_manager())
        app.set_file(str(self.song("b.wav")))
        self.assertEqual(app.title_label.cget("text"), "a")  # 보이는 코드는 아직 a 의 것이다
        self.assertTrue(app.result_banner.winfo_manager())
        self.assertIn("b.wav", app.result_banner_var.get())

    def test_body_follows_state_and_view_button(self):
        app = self.show()
        self.assertEqual(self.on_top(app), "guide")
        go = threading.Event()
        self.addCleanup(go.set)

        def slow(**_):
            go.wait(10)
            return _sample_result("a.wav")
        fake_analyze.analyze = slow
        app.set_file(str(self.song("a.wav")))
        app.on_analyze()
        app.root.update()
        self.assertEqual(self.on_top(app), "guide")
        self.assertTrue(app.cancel_btn.winfo_ismapped() and app.progress.winfo_ismapped())
        self.assertFalse(app.analyze_btn.winfo_ismapped())
        app.q.put("[1/6] 오디오 로드 중: C:/아주 긴/위치/a.wav\n")  # 위치는 곡 이름 아래에만 보인다
        app._drain_queues()
        self.assertEqual(app.guide_text.cget("text"), "진행 중 (1/6) — 오디오 로드 중")
        app.q.put("[3/6] 비트 감지 중\n")
        app._drain_queues()
        self.assertIn("3/6", app.guide_text.cget("text"))
        go.set()
        while app.running:
            app._drain_queues()
        app.root.update()
        self.assertEqual(self.on_top(app), "cards")
        self.assertTrue(app.analyze_btn.winfo_ismapped())
        self.assertFalse(app.cancel_btn.winfo_ismapped() or app.progress.winfo_ismapped())
        app.view_btn.invoke()
        app.root.update()
        self.assertEqual(self.on_top(app), "text")

    def test_every_chord_can_be_reached_and_only_visible_ones_are_drawn(self):
        app = self.show()
        analyze_file(app, self.song("a.wav"), dense_result("a.wav", 4000))
        app.root.update()
        canvas = app.cards.canvas

        def drawn():
            return [canvas.itemcget(i, "text") for i in canvas.find_withtag("card") if canvas.type(i) == "text"]
        self.assertLess(len(canvas.find_all()), 300)
        self.assertIn("0:00 - 0:00", drawn())
        canvas.event_generate("<End>")
        app.cards._scroll("moveto", 1)
        end = gui._format_time(app.result["segments"][-1][2])
        self.assertTrue(any(t.endswith(end) for t in drawn()))
        self.assertIn("근사치", canvas.itemcget("note", "text"))

    def test_nothing_is_cut_at_any_size(self):
        app = self.show()
        analyze_file(app, self.song(LONG), {**_sample_result(LONG), "key_label": "D# Major 또는 C Minor"})
        app._export_done("이미지", "C:/" + LONG, "", None)
        buttons = (app.open_btn, app.settings_btn, app.recent_combo, app.clear_recent_btn, app.view_btn, app.analyze_btn,
                   app.listen_btn, app.listen_volume, app.sevenths_check, app.doc_btn, app.image_btn, app.midi_btn,
                   app.folder_btn, app.key_label, app.meta_label, app.title_label)
        for size in ((640, 420), (760, 560), (860, 600), (960, 700), (1500, 900)):
            app.root.geometry("{}x{}".format(*map(app.px, size)))
            app.root.update()
            right, bottom = app.root.winfo_rootx() + app.root.winfo_width(), app.adbar.winfo_rooty()
            for w in buttons:
                try:
                    label = str(w.cget("text"))
                except tk.TclError:
                    label = w.winfo_class()
                with self.subTest(size=size, widget=label):
                    self.assertTrue(w.winfo_ismapped())
                    self.assertGreaterEqual(w.winfo_width(), w.winfo_reqwidth())
                    self.assertLessEqual(w.winfo_rootx() + w.winfo_width(), right)
                    self.assertLessEqual(w.winfo_rooty() + w.winfo_height(), bottom)
            self.assertLessEqual(app.meta_label.winfo_rootx() + app.meta_label.winfo_width(), app.recent_combo.winfo_rootx())
            self.assertGreaterEqual(app.cards.canvas.winfo_height(), app.px(80))

    def test_settings_page_fits_the_smallest_window(self):
        app = self.show(640, 420)
        app._skip_update_version("9.0.0")
        app._warn_settings_not_saved()
        app._active_dialog.event_generate("<Escape>")
        app.settings_btn.invoke()
        app.root.update()
        self.assertFalse(app.main.winfo_ismapped())
        self.assertEqual(str(app.report_btn.cget("style")), "Line.TButton")
        for w in (app.auto_update_check, app.update_btn, app.clear_suppression_btn, app.settings_close_btn,
                  app.storage_warning, app.report_btn):
            self.assertTrue(w.winfo_ismapped())
            self.assertGreaterEqual(w.winfo_width(), w.winfo_reqwidth())
            self.assertLessEqual(w.winfo_rooty() + w.winfo_height(), app.adbar.winfo_rooty())
        app.set_file(str(self.song("a.wav")))  # 파일을 놓으면 본 화면으로 돌아온다
        app.root.update()
        self.assertTrue(app.main.winfo_ismapped())

    def test_failures_are_red(self):
        app = self.show()
        for text, style in (("최근 분석 목록을 비우지 못했습니다", "Danger.TLabel"), ("문서 저장 실패", "Danger.TLabel"),
                            ("최근 분석 목록을 비웠습니다", "Muted.TLabel")):
            app.status_var.set(text)
            self.assertEqual(app.status_label.cget("style"), style)

    def test_keyboard_reaches_every_control(self):
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        reached, widget = [], app.root
        for _ in range(40):
            widget = widget.tk_focusNext()
            if widget in reached:
                break
            reached.append(widget)
        # 보이는 순서대로, 광고는 끝. 뒤에 가려진 글 칸에는 들르지 않는다
        self.assertEqual([w for w in reached if w is not app.root], [
            app.open_btn, app.settings_btn, app.recent_combo, app.clear_recent_btn, app.view_btn, app.sevenths_check,
            app.analyze_btn, app.listen_btn, app.listen_volume, app.cards.canvas, app.doc_btn, app.image_btn,
            app.midi_btn, app.ad_banner_label])


class ThemeTest(unittest.TestCase):
    def test_contrast(self):
        for t in (ui_kit.LIGHT, ui_kit.DARK):
            for front, back in (("ink", "bg"), ("ink", "band"), ("ink", "pill"), ("ink", "pill_hover"), ("muted", "bg"),
                                ("muted", "band"), ("ink", "point_soft"), ("point_ink", "point"),
                                ("point_ink", "point_hover"), ("danger", "bg"), ("faint", "band")):
                self.assertGreaterEqual(ui_kit.contrast(getattr(t, front), getattr(t, back)), 4.5 if front != "faint" else 4,
                                        (t.dark, front, back))
            for mark in ("point_strong", "switch_off", "border"):
                self.assertGreaterEqual(ui_kit.contrast(getattr(t, mark), t.bg), 3, (t.dark, mark))

    def test_colors_live_only_in_the_theme(self):
        self.assertIsNone(re.search(r'"#[0-9a-fA-F]{6}"', (ROOT / "gui.py").read_text(encoding="utf-8")))
        self.assertEqual({f.name for f in fields(ui_kit.Theme)}, set(vars(ui_kit.LIGHT)))

    def test_elide(self):
        font = mock.Mock(measure=len)
        self.assertEqual(ui_kit.elide("짧음", font, 10), "짧음")
        self.assertEqual(ui_kit.elide("가나다라마바사", font, 4), "가나다…")
        self.assertEqual(ui_kit.elide("C:/음악/아주긴이름.wav", font, 9, middle=True), "C:…이름.wav")


class PackageTest(unittest.TestCase):
    def test_screen_files_are_bundled_with_licenses(self):
        for name in ("build_exe.bat", ".github/workflows/release.yml"):
            text = (ROOT / name).read_text(encoding="utf-8").replace("\\", "/")
            for part in ('"assets/ui;assets/ui"', '"fonts;fonts"', "--extra fonts/LICENSE"):
                self.assertIn(part, text, name)
        self.assertIn("SIL OPEN FONT LICENSE", (ROOT / "fonts" / "LICENSE").read_text(encoding="utf-8").upper())
        for icon in set(re.findall(r'"(folder|gear|bin|music|pic|doc|list|play|retry|stop|back|cards|down)"',
                                   (ROOT / "gui.py").read_text(encoding="utf-8") + (ROOT / "ui_kit.py").read_text(encoding="utf-8"))):
            self.assertTrue((ROOT / "assets" / "ui" / f"{icon}.png").is_file(), icon)

    def test_names(self):
        self.assertEqual(ui_kit.APP_NAME, "싹싹곡분석")
        info = (ROOT / "version_info.txt").read_text(encoding="utf-8")
        self.assertIn(f"'FileDescription','{ui_kit.APP_NAME}'", info)
        # exe 속성의 제품명은 한글 표시 이름과 같고, 업데이트 검사·서명 검증도 같은 값을 쓴다.
        self.assertIn(f"'ProductName','{ui_kit.APP_NAME}'", info)
        self.assertIn(f"'InternalName','{ui_kit.APP_NAME}'", info)
        source = (ROOT / "gui.py").read_text(encoding="utf-8")
        import update_product
        self.assertEqual(update_product.EXE_NAME, "SsakSsakChordAnalyzer.exe")
        for default in ("messagebox", "Malgun", "TkDefaultFont"):
            self.assertNotIn(default, source)


if __name__ == "__main__":
    unittest.main()
