"""분석한 코드를 Windows MIDI(winmm) Electric Piano 1 소리로 들려준다.

소리 장치와 재생 시계는 여기 한 곳에만 둔다. gui.py 는 시작·멈춤과 화면 표시만 연결한다.
실제 소리를 내지 않는 시험은 FakeOutput 과 가짜 시계를 넣어 돌린다.
"""
from __future__ import annotations

import ctypes
import threading
import time

EP_PROGRAM = 4  # General MIDI 4 = Electric Piano 1
DEFAULT_VOLUME = 70
MIDI_MAPPER = 0xFFFFFFFF
DEVICE_ERROR = "이 PC에서 소리를 낼 수 없어요. 미디로 저장해서 들어 보세요"


class MidiUnavailable(RuntimeError):
    """MIDI 소리 장치를 열지 못했다."""


class MidiOut:
    """winmm midiOut 래퍼. 프로그램 4(EP)와 노트를 채널 0 으로 보낸다."""

    def __init__(self, device_id: int = MIDI_MAPPER) -> None:
        self._device_id = device_id
        self._handle = None
        self._winmm = None

    def open(self) -> None:
        if self._handle is not None:
            return
        try:
            winmm = ctypes.WinDLL("winmm")
            winmm.midiOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
            winmm.midiOutOpen.restype = ctypes.c_uint
            winmm.midiOutClose.argtypes = [ctypes.c_void_p]
            winmm.midiOutClose.restype = ctypes.c_uint
            winmm.midiOutReset.argtypes = [ctypes.c_void_p]
            winmm.midiOutReset.restype = ctypes.c_uint
            winmm.midiOutShortMsg.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            winmm.midiOutShortMsg.restype = ctypes.c_uint
            handle = ctypes.c_void_p()
            result = winmm.midiOutOpen(ctypes.byref(handle), self._device_id, None, None, 0)
        except Exception as exc:  # DLL/API 없음 포함
            raise MidiUnavailable(DEVICE_ERROR) from exc
        if result != 0 or not handle.value:
            raise MidiUnavailable(DEVICE_ERROR)
        self._winmm, self._handle = winmm, handle

    def close(self) -> None:
        handle, winmm = self._handle, self._winmm
        self._handle = self._winmm = None
        if handle is None or winmm is None:
            return
        try:
            winmm.midiOutReset(handle)
        except Exception:
            pass
        try:
            winmm.midiOutClose(handle)
        except Exception:
            pass

    def short_msg(self, status: int, data1: int = 0, data2: int = 0) -> None:
        if self._handle is None:
            return
        message = (status & 0xFF) | ((data1 & 0x7F) << 8) | ((data2 & 0x7F) << 16)
        self._winmm.midiOutShortMsg(self._handle, message)

    def program_change(self, program: int) -> None:
        self.short_msg(0xC0, program, 0)

    def control_change(self, controller: int, value: int) -> None:
        self.short_msg(0xB0, controller, value)

    def note_on(self, note: int, velocity: int) -> None:
        self.short_msg(0x90, note, velocity)

    def note_off(self, note: int) -> None:
        self.short_msg(0x80, note, 0)


def _analyze_notes(chord: str):
    import analyze
    return analyze.chord_to_midi_notes(chord)


class ChordPlayer:
    """코드 세그먼트를 곡의 실제 시간대로 EP 로 연주한다.

    시작 시각(monotonic)을 기준으로 각 코드의 시작/끝 시각을 계산하므로 긴 곡에서도 밀리지 않는다.
    쉬는 동안에는 stop 이벤트를 기다리기만 해 CPU 를 쓰지 않는다.
    """

    def __init__(self, segments, *, volume: int = DEFAULT_VOLUME, tempo: float = 0.0, output_factory=None,
                 clock=time.monotonic, wait=None, notes_fn=None, velocity: int = 80):
        self._segments = [(str(chord), float(t0), float(t1)) for chord, t0, t1 in segments]
        self._volume = self._clamp(volume)
        try:
            parsed_tempo = float(tempo)
        except (TypeError, ValueError, OverflowError):
            parsed_tempo = 0.0
        self._tempo = parsed_tempo if parsed_tempo > 0 and parsed_tempo != float("inf") else 0.0
        self._output_factory = output_factory
        self._clock = clock
        self._wait_fn = wait
        self._notes_fn = notes_fn or _analyze_notes
        self._velocity = max(1, min(127, int(velocity)))
        self._lock = threading.RLock()
        self._io_lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._output = None
        self._playing = False
        self._active_notes = []
        self._start_clock = 0.0
        self._start_index = 0

    @staticmethod
    def _clamp(value) -> int:
        try:
            number = int(round(float(value)))
        except (TypeError, ValueError, OverflowError):
            number = DEFAULT_VOLUME
        return max(0, min(100, number))

    @property
    def volume(self) -> int:
        with self._lock:
            return self._volume

    @property
    def tempo(self) -> float:
        return self._tempo

    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    def current_index(self):
        with self._lock:
            if not self._playing:
                return None
            elapsed = self._clock() - self._start_clock
            for index in range(self._start_index, len(self._segments)):
                _chord, t0, t1 = self._segments[index]
                if t0 <= elapsed < t1:
                    return index
            return None

    def set_volume(self, level) -> None:
        volume = self._clamp(level)
        with self._lock:
            self._volume = volume
            output = self._output
        if output is not None:
            with self._io_lock:
                if self._output is output:
                    output.control_change(7, round(volume * 127 / 100))

    def play(self, start_index: int = 0) -> bool:
        segments = self._segments
        if not segments:
            return False
        try:
            index = int(start_index)
        except (TypeError, ValueError):
            index = 0
        index = max(0, min(index, len(segments) - 1))
        self.stop()
        factory = self._output_factory or MidiOut
        output = factory()
        try:
            output.open()
        except MidiUnavailable:
            self._safe_close(output)
            raise
        except Exception as exc:
            self._safe_close(output)
            raise MidiUnavailable(DEVICE_ERROR) from exc
        try:
            output.program_change(EP_PROGRAM)
            output.control_change(7, round(self._volume * 127 / 100))
        except Exception:
            self._safe_close(output)
            raise
        with self._lock:
            self._output = output
            self._active_notes = []
            self._start_index = index
            self._start_clock = self._clock() - max(0.0, segments[index][1])
            self._stop.clear()
            self._playing = True
            self._thread = threading.Thread(target=self._run, name="ssak-ep-player", daemon=True)
            thread = self._thread
        thread.start()
        return True

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            self._thread = None
            self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        with self._io_lock:
            output = self._output
            active = list(self._active_notes)
            self._active_notes = []
            self._output = None
            with self._lock:
                self._playing = False
            if output is not None:
                for note in active:
                    try:
                        output.note_off(note)
                    except Exception:
                        pass
                self._safe_close(output)

    close = stop

    @staticmethod
    def _safe_close(output) -> None:
        try:
            output.close()
        except Exception:
            pass

    def _wait_until(self, target: float) -> bool:
        while True:
            if self._stop.is_set():
                return False
            remaining = target - self._clock()
            if remaining <= 0:
                return True
            if self._wait_fn is not None:
                self._wait_fn(remaining)
            else:
                if self._stop.wait(remaining):
                    return False

    def _notes_for(self, chord: str):
        if chord == "N.C.":
            return []
        try:
            notes = list(self._notes_fn(chord) or [])
        except Exception:
            notes = []
        if not notes:
            return []
        return [notes[0] - 12] + notes

    def _notes_off(self, output) -> None:
        with self._io_lock:
            if self._output is not output:
                return
            active, self._active_notes = self._active_notes, []
            for note in active:
                try:
                    output.note_off(note)
                except Exception:
                    pass

    def _strike_times(self, t0: float, t1: float):
        """4초 이상 길게 이어지는 코드는 빠르기를 알 때 마디(4박)마다 다시 친다."""
        if self._tempo > 0 and t1 - t0 >= 4.0:
            bar = 240.0 / self._tempo  # 4박 = 4 * 60 / BPM
            if bar > 0:
                times, at = [], t0
                while at < t1 - 1e-9:
                    times.append(at)
                    at += bar
                if times:
                    return times
        return [t0]

    def _run(self) -> None:
        output = self._output
        try:
            for index in range(self._start_index, len(self._segments)):
                chord, t0, t1 = self._segments[index]
                if t1 <= t0:
                    continue
                if not self._wait_until(self._start_clock + t0):
                    return
                self._notes_off(output)
                notes = self._notes_for(chord)
                if notes:
                    for number, strike in enumerate(self._strike_times(t0, t1)):
                        if number:
                            if not self._wait_until(self._start_clock + strike):
                                return
                            self._notes_off(output)
                        with self._io_lock:
                            if self._output is not output or self._stop.is_set():
                                return
                            self._active_notes = list(notes)
                            for note in notes:
                                output.note_on(note, self._velocity)
                if not self._wait_until(self._start_clock + t1):
                    return
                self._notes_off(output)
        finally:
            with self._io_lock:
                active = list(self._active_notes)
                self._active_notes = []
                if self._output is output:
                    for note in active:
                        try:
                            output.note_off(note)
                        except Exception:
                            pass
                    self._output = None
                    self._safe_close(output)
                with self._lock:
                    self._playing = False
