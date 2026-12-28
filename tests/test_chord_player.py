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
    def setUp(self):
        chord_player._pending_closes.clear()
        self.addCleanup(chord_player._pending_closes.clear)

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
        self.assertTrue(wait_until(lambda: out.closed))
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
        self.assertTrue(player.play(0))
        self.assertTrue(wait_until(lambda: player.error is not None))
        self.assertEqual(str(player.error), "이 PC에서 소리를 낼 수 없어요. 미디로 저장해서 들어 보세요")
        self.assertFalse(player.is_playing())
        self.assertIsNone(player.current_index())
        self.assertTrue(wait_until(lambda: out.closed))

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
        player = chord_player.ChordPlayer([("C", 0.0, 10.0)], volume=150, output_factory=lambda: out,
                                          notes_fn=notes_for)
        self.assertEqual(player.volume, 100)
        player.play(0)
        self.assertTrue(wait_until(lambda: "note_on" in out.names()))
        self.assertIn((7, 127), [args for _, name, args in out.calls if name == "control_change"])
        player.set_volume(-5)
        self.assertEqual(player.volume, 0)
        self.assertTrue(wait_until(lambda: any(name == "control_change" and args == (7, 0)
                                               for _, name, args in out.calls)))
        self.assertNotIn("set_volume", out.names())
        player.stop()
        self.assertTrue(wait_until(lambda: out.closed))

    def test_slow_open_does_not_block_play_or_stop(self):
        class SlowOpen(FakeOutput):
            def __init__(self):
                super().__init__()
                self.entered, self.gate = threading.Event(), threading.Event()

            def open(self):
                self.entered.set()
                self.gate.wait(5)
                super().open()

        out = SlowOpen()
        player, _ = self.make([("C", 0.0, 10.0)], output=out)
        started = time.monotonic()
        self.assertTrue(player.play(0))
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertTrue(out.entered.wait(2))
        started = time.monotonic()
        player.stop()
        self.assertLess(time.monotonic() - started, 0.3)
        out.gate.set()
        self.assertTrue(wait_until(lambda: out.closed))
        self.assertNotIn("note_on", out.names())
        self.assertNotIn("program_change", out.names())
        self.assertFalse(player.is_playing())

    def test_slow_send_stop_returns_immediately_and_sends_no_next_note(self):
        class SlowSend(FakeOutput):
            def __init__(self):
                super().__init__()
                self.entered, self.gate = threading.Event(), threading.Event()

            def note_on(self, note, velocity):
                self.entered.set()
                self.gate.wait(5)
                super().note_on(note, velocity)

        out = SlowSend()
        player, _ = self.make([("C", 0.0, 10.0), ("Am", 10.0, 20.0)], output=out)
        player.play(0)
        self.assertTrue(out.entered.wait(2))
        started = time.monotonic()
        player.stop()
        self.assertLess(time.monotonic() - started, 0.3)
        out.gate.set()
        self.assertTrue(wait_until(lambda: out.closed))
        self.assertEqual([name for name in out.names() if name == "note_on"], ["note_on"])
        self.assertIn("note_off", out.names())
        self.assertEqual(out.names()[-1], "close")
        self.assertFalse(player.is_playing())

    def test_rapid_card_switch_closes_old_device_before_new_opens(self):
        log, log_lock = [], threading.Lock()
        outputs = []

        class LogOutput(FakeOutput):
            def __init__(self, label, block_note=False):
                super().__init__()
                self.label, self.block_note = label, block_note
                self.entered, self.gate = threading.Event(), threading.Event()

            def _record(self, name, *args):
                with log_lock:
                    log.append((self.label, name))
                super()._record(name, *args)

            def note_on(self, note, velocity):
                if self.block_note:
                    self.entered.set()
                    self.gate.wait(5)
                super().note_on(note, velocity)

        def factory():
            label = "old" if not outputs else "new"
            out = LogOutput(label, block_note=(label == "old"))
            outputs.append(out)
            return out

        player = chord_player.ChordPlayer([("C", 0.0, 10.0), ("Am", 10.0, 20.0)],
                                          output_factory=factory, notes_fn=notes_for)
        player.play(0)
        self.assertTrue(outputs[0].entered.wait(2))
        player.play(1)
        time.sleep(0.05)
        self.assertEqual(len(outputs), 1)  # 새 재생은 옛 장치가 닫힐 때까지 기다린다
        outputs[0].gate.set()
        self.assertTrue(wait_until(lambda: any(label == "new" and name == "note_on" for label, name in log)))
        old_close = log.index(("old", "close"))
        new_open = log.index(("new", "open"))
        new_note = log.index(("new", "note_on"))
        self.assertLess(old_close, new_open)
        self.assertLess(new_open, new_note)
        self.assertEqual(sum(1 for label, name in log if label == "old" and name == "note_on"), 1)
        self.assertFalse(any(label == "old" and name == "note_on" for label, name in log[old_close:]))
        player.stop()
        self.assertTrue(wait_until(lambda: outputs[-1].closed))

    def test_midi_out_close_retries_and_keeps_handle_until_success(self):
        class FakeWinmm:
            def __init__(self, results):
                self.results = list(results)
                self.close_calls = self.reset_calls = 0

            def midiOutOpen(self, handle_ref, *args):
                handle_ref._obj.value = 123
                return 0

            def midiOutReset(self, handle):
                self.reset_calls += 1
                return 0

            def midiOutClose(self, handle):
                self.close_calls += 1
                return self.results.pop(0) if self.results else 7

            def midiOutShortMsg(self, handle, message):
                return 0

        with mock.patch.object(chord_player.ctypes, "WinDLL", return_value=FakeWinmm([7, 7, 0])), \
                mock.patch.object(chord_player.time, "sleep", lambda _s: None):
            out = chord_player.MidiOut()
            out.open()
            self.assertTrue(out.close())
            self.assertEqual(out._handle, None)
        with mock.patch.object(chord_player.ctypes, "WinDLL", return_value=FakeWinmm([7, 7, 7])), \
                mock.patch.object(chord_player.time, "sleep", lambda _s: None):
            out = chord_player.MidiOut()
            out.open()
            fake = chord_player.ctypes.WinDLL.return_value
            self.assertFalse(out.close())
            self.assertEqual(fake.close_calls, chord_player.CLOSE_ATTEMPTS)
            self.assertGreaterEqual(fake.reset_calls, chord_player.CLOSE_ATTEMPTS)
            self.assertIsNotNone(out._handle)
            fake.results = [0]
            self.assertTrue(out.close())
            self.assertEqual(fake.close_calls, chord_player.CLOSE_ATTEMPTS + 1)
            self.assertIsNone(out._handle)

    def test_new_player_closes_old_pending_device_before_opening(self):
        class FakeWinmm:
            def __init__(self, results):
                self.results = list(results)
                self.close_calls = self.reset_calls = self.open_calls = 0
                self.opens = 0
                self.messages = []

            def midiOutOpen(self, handle_ref, *args):
                self.open_calls += 1
                if self.opens:
                    return 4  # 옛 장치가 아직 열려 있으면 새 열기를 거부
                self.opens = 1
                handle_ref._obj.value = 321
                return 0

            def midiOutReset(self, handle):
                self.reset_calls += 1
                return 0

            def midiOutClose(self, handle):
                self.close_calls += 1
                result = self.results.pop(0) if self.results else 0
                if result == 0:
                    self.opens = 0
                return result

            def midiOutShortMsg(self, handle, message):
                self.messages.append(message)
                return 0

        fake = FakeWinmm([7, 7, 7, 0])
        with mock.patch.object(chord_player.ctypes, "WinDLL", return_value=fake), \
                mock.patch.object(chord_player.time, "sleep", lambda _s: None):
            first = chord_player.ChordPlayer([("C", 0.0, 10.0)], notes_fn=notes_for)
            first.play(0)
            self.assertTrue(wait_until(lambda: fake.open_calls == 1 and fake.messages))
            first.stop()
            self.assertTrue(wait_until(lambda: fake.close_calls == 3))
            self.assertEqual(fake.opens, 1)
            self.assertEqual(len(chord_player._pending_closes), 1)
            second = chord_player.ChordPlayer([("Am", 0.0, 10.0)], notes_fn=notes_for)
            second.play(0)
            self.assertTrue(wait_until(lambda: fake.close_calls >= 4 and fake.open_calls >= 2
                                       and any((m & 0xFF) == 0x90 for m in fake.messages[-4:])))
            self.assertIsNone(second.error)
            self.assertTrue(second.is_playing())
            self.assertEqual(chord_player._pending_closes, [])
            self.assertEqual(fake.opens, 1)
            second.stop()
            self.assertTrue(wait_until(lambda: fake.opens == 0))

    def test_device_removed_while_playing_reports_the_error(self):
        class FakeWinmm:
            result = 0
            sent = closes = 0

            def midiOutOpen(self, handle_ref, *args):
                handle_ref._obj.value = 55
                return 0

            def midiOutReset(self, handle):
                return 0

            def midiOutClose(self, handle):
                self.closes += 1
                return 0

            def midiOutShortMsg(self, handle, message):
                self.sent += 1
                return self.result

        for code, removed in ((6, True), (67, False)):  # MMSYSERR_NODRIVER, MIDIERR_NOTREADY(잠깐 바쁨)
            fake = FakeWinmm()
            with self.subTest(code), mock.patch.object(chord_player.ctypes, "WinDLL", return_value=fake, create=True):
                player = chord_player.ChordPlayer([("C", 0.0, 0.2), ("Am", 0.2, 30.0)], notes_fn=notes_for)
                self.addCleanup(player.stop)
                player.play(0)
                self.assertTrue(wait_until(lambda: fake.sent >= 6))  # 악기·음량 뒤에 첫 코드의 음 네 개
                self.assertIsNone(player.error)
                before, fake.result = fake.sent, code
                if removed:
                    self.assertTrue(wait_until(lambda: not player.is_playing()))
                    self.assertEqual(str(player.error), chord_player.DEVICE_ERROR)
                else:
                    self.assertTrue(wait_until(lambda: fake.sent >= before + 8))
                    self.assertIsNone(player.error)
                    self.assertTrue(player.is_playing())
                    player.stop()
                self.assertTrue(wait_until(lambda: fake.closes == 1))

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
        chord_player._pending_closes.clear()
        self.addCleanup(chord_player._pending_closes.clear)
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

    def pump(self, app, pred, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.root.update()
            try:
                app._drain_queues()
            except Exception:
                pass
            if pred():
                return True
            time.sleep(0.01)
        return pred()

    def wait_output(self, count=1, note="program_change"):
        return wait_until(lambda: len(self.outputs) >= count and note in self.outputs[count - 1].names())

    def click_card(self, app, index):
        cards = app.cards
        w, h = cards.card
        col, row = index % cards.columns, index // cards.columns
        x = app.px(4) + col * (w + cards.gap) + w // 2
        y = app.px(2) + row * (h + cards.gap) + h // 2 - int(cards.canvas.canvasy(0))
        cards.canvas.event_generate("<Button-1>", x=x, y=y)
        app.root.update()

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
        self.assertTrue(self.wait_output(1))
        self.assertEqual(self.outputs[0].names().count("program_change"), 1)
        idx = 2
        self.click_card(app, idx)
        self.assertEqual(app.cards.current, idx)
        self.assertTrue(app._player is not None and app._player.is_playing())
        self.assertEqual(app.listen_btn.cget("text"), "멈춤")
        self.assertEqual(image_name(app.listen_btn), str(app._button_icon("stop", "Soft.TButton")[0]))
        self.assertTrue(self.wait_output(2))
        self.assertTrue(wait_until(lambda: self.outputs[0].closed))
        app.listen_btn.invoke()
        app.root.update()
        self.assertIsNone(app._player)
        self.assertEqual(app.listen_btn.cget("text"), "코드 듣기")
        self.assertIsNone(app.cards.current)
        self.assertTrue(wait_until(lambda: self.outputs[1].closed))
        # 멈춘 상태에서 카드를 누르면 그 코드부터 바로 들리고 단추가 멈춤으로 바뀐다.
        self.click_card(app, idx)
        self.assertEqual(app.cards.current, idx)
        self.assertTrue(app._player is not None and app._player.is_playing())
        self.assertEqual(app.listen_btn.cget("text"), "멈춤")
        self.assertTrue(self.wait_output(3))
        app.listen_btn.invoke()
        app.root.update()
        self.assertTrue(wait_until(lambda: self.outputs[2].closed))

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
        self.assertTrue(self.wait_output(1))
        out = self.outputs[0]
        self.assertTrue(app._player.is_playing())
        app.set_file(str(self.song("b.wav")))
        self.assertIsNone(app._player)
        self.assertTrue(wait_until(lambda: out.closed))

        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        self.assertTrue(self.wait_output(2))
        out = self.outputs[1]
        self.assertTrue(app._player.is_playing())
        app._update.start = mock.Mock(return_value="")
        app._begin_update("9.9.9")
        self.assertIsNone(app._player)
        self.assertTrue(wait_until(lambda: out.closed))

        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        self.assertTrue(self.wait_output(3))
        out = self.outputs[2]
        self.assertTrue(app._player.is_playing())
        app.start(str(self.song("c.wav")))
        self.assertIsNone(app._player)
        self.assertTrue(wait_until(lambda: out.closed))
        deadline = time.monotonic() + 5
        while app.running and time.monotonic() < deadline:
            app._drain_queues()
            time.sleep(0.01)

        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        self.assertTrue(self.wait_output(4))
        out = self.outputs[3]
        self.assertTrue(app._player.is_playing())
        app.quit()
        self.assertTrue(wait_until(lambda: out.closed))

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
        self.assertTrue(self.pump(app, lambda: app._player is None and app.listen_btn.cget("text") == "코드 듣기"))
        self.assertIn(self.cp.DEVICE_ERROR, app.status_var.get())
        self.assertTrue(app.dialog.called)
        self.assertIn(self.cp.DEVICE_ERROR, str(app.dialog.call_args))
        self.assertIsNone(app._player)
        self.assertEqual(app.listen_btn.cget("text"), "코드 듣기")
        self.assertIsNone(app.cards.current)

    def test_card_switch_open_failure_returns_button_and_message(self):
        cp = self.cp
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        self.assertTrue(self.wait_output(1))
        old_out = self.outputs[0]
        self.assertEqual(app.listen_btn.cget("text"), "멈춤")

        class NoDevice(FakeOutput):
            def open(self):
                raise cp.MidiUnavailable(cp.DEVICE_ERROR)
        cp.MidiOut = NoDevice
        app.dialog = mock.Mock()
        self.click_card(app, 2)
        self.assertTrue(self.pump(app, lambda: app._player is None and app.listen_btn.cget("text") == "코드 듣기"))
        self.assertIn(cp.DEVICE_ERROR, app.status_var.get())
        self.assertTrue(app.dialog.called)
        self.assertIn(cp.DEVICE_ERROR, str(app.dialog.call_args))
        self.assertIsNone(app.cards.current)
        self.assertTrue(wait_until(lambda: old_out.closed))

    def test_listen_tick_reads_error_after_seeing_stopped(self):
        cp = self.cp

        class RacePlayer:
            def __init__(self):
                self.playing_reads = self.error_reads = 0

            def is_playing(self):
                self.playing_reads += 1
                return False

            @property
            def error(self):
                self.error_reads += 1
                return cp.MidiUnavailable(cp.DEVICE_ERROR) if self.playing_reads else None

            def current_index(self):
                return None

        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.dialog = mock.Mock()
        race = RacePlayer()
        app._player = race
        app._listen_tick()
        self.assertEqual(race.playing_reads, 1)
        self.assertEqual(race.error_reads, 1)
        self.assertIn(cp.DEVICE_ERROR, app.status_var.get())
        self.assertNotIn("마쳤어요", app.status_var.get())
        self.assertTrue(app.dialog.called)
        self.assertEqual(app.listen_btn.cget("text"), "코드 듣기")
        self.assertIsNone(app.cards.current)

        class DonePlayer:
            error = None

            def is_playing(self):
                return False

            def current_index(self):
                return None

        app._player = DonePlayer()
        app._listen_tick()
        self.assertIn("마쳤어요", app.status_var.get())

    def test_slow_send_app_close_returns_quickly(self):
        cp = self.cp
        instances = []

        class SlowOutput(FakeOutput):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.entered, self.gate = threading.Event(), threading.Event()
                instances.append(self)

            def note_on(self, note, velocity):
                self.entered.set()
                self.gate.wait(5)
                super().note_on(note, velocity)

        cp.MidiOut = SlowOutput
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.listen_btn.invoke()
        self.assertTrue(instances and instances[0].entered.wait(2))
        started = time.monotonic()
        app.quit()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(app._closed)
        instances[0].gate.set()
        self.assertTrue(wait_until(lambda: instances[0].closed))

    def test_volume_is_saved_and_restored(self):
        app = self.show()
        analyze_file(app, self.song("a.wav"))
        app.root.update()
        app.on_listen_volume(35)
        self.assertEqual(app.listen_volume.get(), 35)
        saved = gui.load_app_state(app._state_path)
        self.assertEqual(saved["ep_volume"], 35)
        app.listen_btn.invoke()
        self.assertTrue(self.wait_output(1))
        self.assertIn((7, 44), [args for _, name, args in self.outputs[0].calls if name == "control_change"])
        self.assertNotIn("set_volume", self.outputs[0].names())
        app.stop_listening()
        self.assertTrue(wait_until(lambda: self.outputs[0].closed))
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
