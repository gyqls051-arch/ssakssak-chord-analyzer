"""코드 듣기(EP) 시험 — 가짜 MIDI 장치와 가짜 시계를 쓴다. 실제 소리를 내지 않는다."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_persistence_and_updates import _close_app, _sample_result, fake_analyze, gui  # noqa: E402
from test_review_regressions import TempAppTest, analyze_file, dense_result  # noqa: E402

import chord_player


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    def wait(self, seconds):
        if seconds > 0:
            self.now += seconds


class FakeOutput:
    def __init__(self, clock=None, open_error=None):
        self.clock = clock
        self.open_error = open_error
        self.calls = []
        self.closed = False
        self.opened = False
        self.lock = threading.Lock()

    def _record(self, name, *args):
        now = self.clock.now if self.clock is not None else time.monotonic()
        with self.lock:
            self.calls.append((round(now, 6), name, args))

    def open(self):
        self._record("open")
        if self.open_error:
            raise self.open_error
        self.opened = True

    def close(self):
        self._record("close")
        self.closed = True

    def set_volume(self, level):
        self._record("set_volume", level)

    def program_change(self, program):
        self._record("program_change", program)

    def control_change(self, controller, value):
        self._record("control_change", controller, value)

    def note_on(self, note, velocity):
        self._record("note_on", note, velocity)

    def note_off(self, note):
        self._record("note_off", note)

    def names(self):
        with self.lock:
            return [name for _, name, _ in self.calls]

    def note_events(self):
        with self.lock:
            return [(t, name, args) for t, name, args in self.calls if name in ("note_on", "note_off")]


def wait_until(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return False


def notes_for(chord):
    return {"C": [60, 64, 67], "Am": [69, 72, 76], "F": [65, 69, 72], "G": [67, 71, 74]}.get(chord, [])


class ChordPlayerTest(unittest.TestCase):
    def make(self, segments, output=None, clock=None, volume=70, tempo=0.0):
        out = output or FakeOutput(clock)
        player = chord_player.ChordPlayer(
            segments, volume=volume, tempo=tempo, output_factory=lambda: out,
            clock=clock.clock if clock else time.monotonic,
            wait=clock.wait if clock else None,
            notes_fn=notes_for,
        )
        return player, out

    def test_order_timing_note_off_and_nc_rest(self):
        clock = FakeClock()
        player, out = self.make([("C", 0.0, 1.0), ("N.C.", 1.0, 2.0), ("Am", 2.0, 3.0)], clock=clock)
        player.play(0)
        self.assertTrue(wait_until(lambda: not player.is_playing()))
        self.assertEqual([name for _, name, _ in out.note_events()], [
            "note_on", "note_on", "note_on", "note_on",
            "note_off", "note_off", "note_off", "note_off",
            "note_on", "note_on", "note_on", "note_on",
            "note_off", "note_off", "note_off", "note_off",
        ])
        events = out.note_events()
        self.assertEqual([t for t, _, _ in events[:4]], [0.0] * 4)
        self.assertEqual([args[0] for _, name, args in events[:4] if name == "note_on"], [48, 60, 64, 67])
        self.assertEqual([t for t, _, _ in events[4:8]], [1.0] * 4)
        self.assertEqual([t for t, _, _ in events[8:12]], [2.0] * 4)
        self.assertEqual([args[0] for _, name, args in events[8:12] if name == "note_on"], [57, 69, 72, 76])
        self.assertEqual([t for t, _, _ in events[12:16]], [3.0] * 4)
        self.assertEqual(out.names().count("program_change"), 1)
        self.assertIn((0.0, "program_change", (4,)), out.calls)
        self.assertIn((0.0, "control_change", (7, 89)), out.calls)
        self.assertNotIn("set_volume", out.names())
        self.assertTrue(out.opened and out.closed)
        self.assertLess(out.names().index("program_change"), out.names().index("note_on"))
        self.assertEqual(out.names()[-1], "close")

    def test_mid_start_plays_only_from_that_chord(self):
        clock = FakeClock()
        player, out = self.make([("C", 0.0, 1.0), ("F", 1.0, 2.0), ("Am", 2.0, 3.0)], clock=clock)
        player.play(2)
        self.assertTrue(wait_until(lambda: not player.is_playing()))
        ons = [(t, args[0]) for t, name, args in out.note_events() if name == "note_on"]
        self.assertEqual(ons, [(0.0, 57), (0.0, 69), (0.0, 72), (0.0, 76)])
        offs = [(t, args[0]) for t, name, args in out.note_events() if name == "note_off"]
        self.assertEqual(offs, [(1.0, 57), (1.0, 69), (1.0, 72), (1.0, 76)])
        self.assertTrue(out.closed)

    def test_stop_turns_off_notes_and_closes_device(self):
        out = FakeOutput()
        player, _ = self.make([("C", 0.0, 30.0)], output=out)
        player.play(0)
        self.assertTrue(wait_until(lambda: "note_on" in out.names()))
        self.assertTrue(player.is_playing())
        self.assertEqual(player.current_index(), 0)
        player.stop()
        self.assertFalse(player.is_playing())
        self.assertIsNone(player.current_index())
        self.assertTrue(out.closed)
        names = out.names()
        self.assertGreater(names.index("note_off"), names.index("note_on"))
        self.assertLess(names.index("note_off"), names.index("close"))
        before = len(out.calls)
        time.sleep(0.05)
        self.assertEqual(len(out.calls), before)

    def test_finish_closes_device_and_clears_index(self):
        clock = FakeClock()
        player, out = self.make([("C", 0.0, 0.5)], clock=clock)
        player.play(0)
        self.assertTrue(wait_until(lambda: not player.is_playing()))
        self.assertTrue(out.closed)
        self.assertIsNone(player.current_index())
        self.assertEqual(out.names()[-1], "close")

    def test_device_unavailable_reports_friendly_message(self):
        out = FakeOutput(open_error=chord_player.MidiUnavailable(chord_player.DEVICE_ERROR))
        player, _ = self.make([("C", 0.0, 1.0)], output=out)
        with self.assertRaises(chord_player.MidiUnavailable) as ctx:
            player.play(0)
        self.assertEqual(str(ctx.exception), "이 PC에서 소리를 낼 수 없어요. 미디로 저장해서 들어 보세요")
        self.assertFalse(player.is_playing())
        self.assertIsNone(player.current_index())

    def test_save_midi_uses_electric_piano_and_keeps_notes_and_times(self):
        code = r"""
import json, sys, tempfile, types
from pathlib import Path
sys.modules['librosa'] = types.ModuleType('librosa')
midiutil = types.ModuleType('midiutil')
calls = []
class MF:
    def __init__(self, *a): pass
    def addTempo(self, **k): pass
    def addTimeSignature(self, **k): pass
    def addKeySignature(self, *a): pass
    def addProgramChange(self, *a): calls.append(('program', list(a)))
    def addNote(self, **k): calls.append(('note', k['pitch'], k['time'], k['duration']))
    def writeFile(self, f): pass
midiutil.MIDIFile = MF
sys.modules['midiutil'] = midiutil
import analyze
out = Path(tempfile.mkdtemp()) / 'a.mid'
ok = analyze.save_midi([('C', 0.0, 1.0), ('N.C.', 1.0, 2.0), ('Am', 2.0, 3.0)], str(out))
print(json.dumps({'ok': ok, 'calls': calls}))
"""
        root = Path(__file__).resolve().parents[1]
        done = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(data["ok"])
        self.assertEqual([c for c in data["calls"] if c[0] == "program"], [["program", [0, 0, 0, 4]]])
        notes = [c for c in data["calls"] if c[0] == "note"]
        self.assertEqual(notes, [
            ["note", 48, 0.0, 1.0], ["note", 60, 0.0, 1.0], ["note", 64, 0.0, 1.0], ["note", 67, 0.0, 1.0],
            ["note", 57, 2.0, 1.0], ["note", 69, 2.0, 1.0], ["note", 72, 2.0, 1.0], ["note", 76, 2.0, 1.0],
        ])

    def test_volume_is_channel_only_and_clamped(self):
        out = FakeOutput()
        player, _ = self.make([("C", 0.0, 0.2)], output=out, volume=150)
        self.assertEqual(player.volume, 100)
        player.play(0)
        self.assertTrue(wait_until(lambda: "note_on" in out.names()))
        self.assertIn((7, 127), [args for _, name, args in out.calls if name == "control_change"])
        player.set_volume(-5)
        self.assertEqual(player.volume, 0)
        self.assertIn((7, 0), [args for _, name, args in out.calls if name == "control_change"])
        self.assertNotIn("set_volume", out.names())
        player.stop()

    def test_long_chord_restrikes_each_bar_when_tempo_known(self):
        clock = FakeClock()
        player, out = self.make([("C", 0.0, 5.0)], clock=clock, tempo=120.0)
        player.play(0)
        self.assertTrue(wait_until(lambda: not player.is_playing()))
        ons = [(t, args[0]) for t, name, args in out.note_events() if name == "note_on"]
        self.assertEqual(sorted({t for t, _ in ons}), [0.0, 2.0, 4.0])
        self.assertEqual(len(ons), 12)
        offs = [(t, args[0]) for t, name, args in out.note_events() if name == "note_off"]
        self.assertEqual(sorted({t for t, _ in offs}), [2.0, 4.0, 5.0])
        self.assertEqual(len(offs), 12)

    def test_short_chord_or_unknown_tempo_is_not_restruck(self):
        for segments, tempo, last in (
            ([("C", 0.0, 3.0)], 120.0, 3.0),
            ([("C", 0.0, 5.0)], 0.0, 5.0),
            ([("C", 0.0, 5.0)], -1.0, 5.0),
            ([("C", 0.0, 5.0)], "nope", 5.0),
        ):
            with self.subTest(tempo=tempo):
                clock = FakeClock()
                player, out = self.make(segments, clock=clock, tempo=tempo)
                player.play(0)
                self.assertTrue(wait_until(lambda p=player: not p.is_playing()))
                ons = [t for t, name, _ in out.note_events() if name == "note_on"]
                offs = [t for t, name, _ in out.note_events() if name == "note_off"]
                self.assertEqual(set(ons), {0.0})
                self.assertEqual(set(offs), {last})


class GuiListenTest(TempAppTest):
    def setUp(self):
        super().setUp()
        self.cp = gui.chord_player
        self.outputs = []
        outer = self

        class RecordingOutput(FakeOutput):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                outer.outputs.append(self)

        self._old_midiout = self.cp.MidiOut
        self.cp.MidiOut = RecordingOutput
        self.addCleanup(lambda: setattr(self.cp, "MidiOut", self._old_midiout))
        self._old_notes = getattr(fake_analyze, "chord_to_midi_notes", None)
        fake_analyze.chord_to_midi_notes = notes_for
        self.addCleanup(self._restore_notes)

    def _restore_notes(self):
        if self._old_notes is None:
            try:
                del fake_analyze.chord_to_midi_notes
            except AttributeError:
                pass
        else:
            fake_analyze.chord_to_midi_notes = self._old_notes

    def show(self, **kw):
        app, _ = self.open_app(**kw)
        app.root.attributes("-alpha", 0.0)
        app.root.geometry(f"{app.px(960)}x{app.px(700)}+0+0")
        app.root.deiconify()
        app.root.update()
        return app

    def test_button_toggles_and_card_click_starts_from_that_card(self):
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        self.assertTrue(app.listen_btn.winfo_ismapped())
        self.assertEqual(app.listen_btn.cget("text"), "코드 듣기")
        import re
        def image_name(btn):
            return re.search(r"pyimage\d+", str(btn.cget("image"))).group(0)
        self.assertEqual(image_name(app.analyze_btn), str(app._button_icon("retry", "Line.TButton")[0]))
        self.assertEqual(image_name(app.listen_btn), str(app._button_icon("play", "Soft.TButton")[0]))
        app.listen_btn.invoke()
        app.root.update()
        self.assertTrue(app._player is not None and app._player.is_playing())
        self.assertEqual(app._player.tempo, 120.0)
        self.assertEqual(app.listen_btn.cget("text"), "멈춤")
        self.assertEqual(image_name(app.listen_btn), str(app._button_icon("stop", "Soft.TButton")[0]))
        self.assertEqual(app.cards.current, 0)
        self.assertTrue(app.cards.canvas.find_withtag("current"))
        self.assertEqual(self.outputs[-1].names().count("program_change"), 1)
        cards = app.cards
        idx = 2
        w, h = cards.card
        col, row = idx % cards.columns, idx // cards.columns
        x = app.px(4) + col * (w + cards.gap) + w // 2
        y = app.px(2) + row * (h + cards.gap) + h // 2 - int(cards.canvas.canvasy(0))
        cards.canvas.event_generate("<Button-1>", x=x, y=y)
        app.root.update()
        self.assertEqual(cards.current, idx)
        self.assertTrue(app._player.is_playing())
        self.assertEqual(app.listen_btn.cget("text"), "멈춤")
        self.assertEqual(image_name(app.listen_btn), str(app._button_icon("stop", "Soft.TButton")[0]))
        app.listen_btn.invoke()
        app.root.update()
        self.assertIsNone(app._player)
        self.assertEqual(app.listen_btn.cget("text"), "코드 듣기")
        self.assertIsNone(cards.current)
        self.assertTrue(self.outputs[-1].closed)
        # 멈춘 상태에서 카드를 누르면 그 코드부터 바로 들리고 단추가 멈춤으로 바뀐다.
        cards.canvas.event_generate("<Button-1>", x=x, y=y)
        app.root.update()
        self.assertEqual(cards.current, idx)
        self.assertTrue(app._player is not None and app._player.is_playing())
        self.assertEqual(app.listen_btn.cget("text"), "멈춤")
        app.listen_btn.invoke()
        app.root.update()

    def test_current_card_scrolls_into_view(self):
        app = self.show()
        analyze_file(app, self.song("dense.wav"), dense_result("dense.wav", 200))
        app.root.update()
        cards = app.cards
        target = 150
        cards.set_current(target)
        app.root.update()
        self.assertEqual(cards.current, target)
        self.assertTrue(cards.canvas.find_withtag("current"))
        w, h = cards.card
        row = target // cards.columns
        top = app.px(2) + row * (h + cards.gap)
        view_top = cards.canvas.canvasy(0)
        self.assertLessEqual(view_top, top)
        self.assertLessEqual(top + h, view_top + cards.canvas.winfo_height() + 1)

    def test_playing_stops_on_file_open_new_analysis_quit_and_update(self):
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        out = self.outputs[-1]
        self.assertTrue(app._player.is_playing())
        app.set_file(str(self.song("b.wav")))
        self.assertIsNone(app._player)
        self.assertTrue(out.closed)

        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        out = self.outputs[-1]
        self.assertTrue(app._player.is_playing())
        app._update.start = mock.Mock(return_value="")
        app._begin_update("9.9.9")
        self.assertIsNone(app._player)
        self.assertTrue(out.closed)

        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        out = self.outputs[-1]
        self.assertTrue(app._player.is_playing())
        app.start(str(self.song("c.wav")))
        self.assertIsNone(app._player)
        self.assertTrue(out.closed)
        deadline = time.monotonic() + 5
        while app.running and time.monotonic() < deadline:
            app._drain_queues()
            time.sleep(0.01)

        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        out = self.outputs[-1]
        self.assertTrue(app._player.is_playing())
        app.quit()
        self.assertTrue(out.closed)

    def test_device_unavailable_shows_message_and_keeps_stopped(self):
        cp = self.cp

        class NoDevice(FakeOutput):
            def open(self):
                raise cp.MidiUnavailable(cp.DEVICE_ERROR)
        self.cp.MidiOut = NoDevice
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.dialog = mock.Mock()
        app.listen_btn.invoke()
        app.root.update()
        self.assertIn(self.cp.DEVICE_ERROR, app.status_var.get())
        self.assertTrue(app.dialog.called)
        self.assertIn(self.cp.DEVICE_ERROR, str(app.dialog.call_args))
        self.assertIsNone(app._player)
        self.assertEqual(app.listen_btn.cget("text"), "코드 듣기")

    def test_volume_is_saved_and_restored(self):
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.on_listen_volume(35)
        self.assertEqual(app.listen_volume.get(), 35)
        saved = gui.load_app_state(app._state_path)
        self.assertEqual(saved["ep_volume"], 35)
        app.listen_btn.invoke()
        self.assertIn((7, 44), [args for _, name, args in self.outputs[-1].calls if name == "control_change"])
        self.assertNotIn("set_volume", self.outputs[-1].names())
        _close_app(app)
        again = self.show()
        self.assertEqual(again.listen_volume.get(), 35)


class TrialBuildTest(unittest.TestCase):
    def test_listen_trial_uses_separate_config_and_lock(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            env = {k: v for k, v in os.environ.items()
                   if k not in ("SSAK_CHORD_CONFIG_DIR", "SSAK_CHORD_INSTANCE_NAME")}
            env["LOCALAPPDATA"] = td
            trial_exe = str(Path(td) / gui.LISTEN_TRIAL_EXE_NAME)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(gui.sys, "frozen", True, create=True),
                mock.patch.object(gui.sys, "executable", trial_exe),
            ):
                self.assertEqual(gui.default_config_dir(), Path(td) / gui.LISTEN_TRIAL_CONFIG_NAME)
                self.assertEqual(gui.SingleInstance().name, gui.SingleInstance.DEFAULT_NAME + ".ListenTrial")
            normal_exe = str(Path(td) / "SsakSsakChordAnalyzer.exe")
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(gui.sys, "frozen", True, create=True),
                mock.patch.object(gui.sys, "executable", normal_exe),
            ):
                self.assertEqual(gui.default_config_dir(), Path(td) / "SsakSsakChordAnalyzer")
                self.assertEqual(gui.SingleInstance().name, gui.SingleInstance.DEFAULT_NAME)


if __name__ == "__main__":
    unittest.main()
