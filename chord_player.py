"""분석한 코드를 Windows MIDI(winmm) Electric Piano 1 소리로 들려준다.

소리 장치와 재생 시계는 여기 한 곳에만 둔다. gui.py 는 시작·멈춤과 화면 표시만 연결한다.
장치 열기·전송·닫기는 재생 스레드 하나만 하고, 화면 쪽은 멈춤 신호만 보내고 바로 돌아온다.
실제 소리를 내지 않는 시험은 FakeOutput 과 가짜 시계를 넣어 돌린다.
"""
from __future__ import annotations

import ctypes
import threading
import time

EP_PROGRAM = 4  # General MIDI 4 = Electric Piano 1
DEFAULT_VOLUME = 70
MIDI_MAPPER = 0xFFFFFFFF
MIDI_NOT_READY = 67  # MIDIERR_NOTREADY: 장치가 잠깐 바쁠 뿐이라 계속 재생한다
DEVICE_ERROR = "이 PC에서 소리를 낼 수 없어요. 미디로 저장해서 들어 보세요"
CLOSE_ATTEMPTS = 3  # midiOutClose 가 실패하면 음을 끄고 이 횟수만큼 다시 닫는다
CLOSE_RETRY_SECONDS = 0.02
_DEVICE_GATE = threading.Lock()  # 재생 스레드끼리 장치를 한 번에 하나만 쓰게 한다(화면 쪽은 기다리지 않음)
# 닫지 못한 장치들은 앱 전체에서 하나의 목록에 모아, 다음 재생 스레드가 새 장치를 열기 전에 다시 닫는다.
_pending_closes = []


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
            apis = (
                ("midiOutOpen", [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]),
                ("midiOutClose", [ctypes.c_void_p]),
                ("midiOutReset", [ctypes.c_void_p]),
                ("midiOutShortMsg", [ctypes.c_void_p, ctypes.c_uint32]),
            )
            for name, argtypes in apis:
                fn = getattr(winmm, name)
                try:
                    fn.argtypes = argtypes
                    fn.restype = ctypes.c_uint
                except (AttributeError, TypeError):
                    pass
            handle = ctypes.c_void_p()
            result = winmm.midiOutOpen(ctypes.byref(handle), self._device_id, None, None, 0)
        except Exception as exc:  # DLL/API 없음 포함
            raise MidiUnavailable(DEVICE_ERROR) from exc
        if result != 0 or not handle.value:
            raise MidiUnavailable(DEVICE_ERROR)
        self._winmm, self._handle = winmm, handle

    def close(self) -> bool:
        """음을 모두 끄고 정해진 횟수만큼 닫는다. 다 실패하면 핸들을 남겨 다음에 다시 닫는다."""
        handle, winmm = self._handle, self._winmm
        if handle is None or winmm is None:
            return True
        for attempt in range(CLOSE_ATTEMPTS):
            try:
                winmm.midiOutReset(handle)  # 모든 음 끄기
            except Exception:
                pass
            try:
                result = winmm.midiOutClose(handle)
            except Exception:
                result = -1
            if result == 0:
                self._handle = self._winmm = None
                return True
            if attempt + 1 < CLOSE_ATTEMPTS:
                time.sleep(CLOSE_RETRY_SECONDS)
        return False

    def short_msg(self, status: int, data1: int = 0, data2: int = 0) -> None:
        if self._handle is None:
            return
        message = (status & 0xFF) | ((data1 & 0x7F) << 8) | ((data2 & 0x7F) << 16)
        # 재생 도중 장치가 빠지면 전송이 오류 번호를 돌려준다. 무시하면 소리 없이 재생 중으로만 보인다
        if self._winmm.midiOutShortMsg(self._handle, message) not in (0, MIDI_NOT_READY):
            raise MidiUnavailable(DEVICE_ERROR)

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


class _Session:
    """재생 한 번. 화면 쪽은 stop/wake 신호만 세우고 장치 잠금은 절대 기다리지 않는다."""

    def __init__(self, sid: int, index: int) -> None:
        self.sid = sid
        self.index = index
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.volume_dirty = False


class ChordPlayer:
    """코드 세그먼트를 곡의 실제 시간대로 EP 로 연주한다.

    장치 열기·전송·닫기는 재생 스레드 하나가 맡는다. play/stop/set_volume 은 신호만 보내고 바로 돌아온다.
    시작 시각(monotonic)을 기준으로 각 코드의 시작/끝 시각을 계산하므로 긴 곡에서도 밀리지 않는다.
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
        self._session = None
        self._session_id = 0
        self._playing = False
        self._error = None
        self._start_clock = None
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

    @property
    def error(self):
        with self._lock:
            return self._error

    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    def current_index(self):
        with self._lock:
            if not self._playing or self._start_clock is None:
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
            session = self._session
            if session is not None:
                session.volume_dirty = True
                session.wake.set()

    def play(self, start_index: int = 0) -> bool:
        """재생 스레드를 띄우고 바로 돌아온다. 장치 열기 결과는 error/is_playing 으로 알린다."""
        segments = self._segments
        if not segments:
            return False
        try:
            index = int(start_index)
        except (TypeError, ValueError):
            index = 0
        index = max(0, min(index, len(segments) - 1))
        with self._lock:
            old = self._session
            if old is not None:
                old.stop.set()
                old.wake.set()
            self._session_id += 1
            session = _Session(self._session_id, index)
            self._session = session
            self._playing = True
            self._error = None
            self._start_clock = None
            self._start_index = index
            thread = threading.Thread(target=self._worker, args=(session,), name="ssak-ep-player", daemon=True)
        thread.start()
        return True

    def stop(self) -> None:
        """멈춤 신호만 보내고 바로 돌아온다. 장치 정리는 재생 스레드가 한다."""
        with self._lock:
            self._session_id += 1
            old = self._session
            self._session = None
            if old is not None:
                old.stop.set()
                old.wake.set()
            self._playing = False
            self._start_clock = None

    close = stop

    def _is_current(self, session: _Session) -> bool:
        with self._lock:
            return self._session is session and not session.stop.is_set()

    def _fail(self, session: _Session, exc: BaseException) -> None:
        with self._lock:
            if self._session is not session or session.stop.is_set():
                return
            self._error = exc
            self._playing = False
            self._start_clock = None
            self._session = None

    def _retry_pending_closes(self) -> None:
        # _DEVICE_GATE 안의 재생 스레드만 이 목록을 읽고 쓴다.
        still = []
        for output in list(_pending_closes):
            try:
                result = output.close()
            except Exception:
                result = False
            if result is False:
                still.append(output)
        _pending_closes[:] = still

    def _worker(self, session: _Session) -> None:
        with _DEVICE_GATE:
            if not self._is_current(session):
                return
            self._retry_pending_closes()
            if not self._is_current(session):
                return
            factory = self._output_factory or MidiOut
            try:
                output = factory()
            except MidiUnavailable as exc:
                self._fail(session, exc)
                return
            except Exception:
                self._fail(session, MidiUnavailable(DEVICE_ERROR))
                return
            active = []
            opened = False
            try:
                try:
                    output.open()
                    opened = True
                except MidiUnavailable as exc:
                    self._fail(session, exc)
                    return
                except Exception as exc:
                    self._fail(session, MidiUnavailable(DEVICE_ERROR))
                    return
                if not self._is_current(session):
                    return
                try:
                    output.program_change(EP_PROGRAM)
                    with self._lock:
                        volume = self._volume
                        session.volume_dirty = False
                    output.control_change(7, round(volume * 127 / 100))
                except Exception:
                    self._fail(session, MidiUnavailable(DEVICE_ERROR))
                    return
                with self._lock:
                    if self._session is not session or session.stop.is_set():
                        return
                    t0 = max(0.0, self._segments[session.index][1])
                    start_clock = self._clock() - t0
                    self._start_clock = start_clock
                    self._start_index = session.index
                self._run_segments(session, output, active, start_clock)
            except Exception as exc:  # 장치 전송 오류
                self._fail(session, MidiUnavailable(DEVICE_ERROR) if not isinstance(exc, MidiUnavailable) else exc)
            finally:
                if output is not None:
                    self._cleanup_output(output, active)
                with self._lock:
                    if self._session is session:
                        self._playing = False
                        self._start_clock = None
                        self._session = None

    def _cleanup_output(self, output, active) -> None:
        for note in active:
            try:
                output.note_off(note)
            except Exception:
                pass
        active.clear()
        try:
            result = output.close()
        except Exception:
            result = False
        if result is False:
            _pending_closes.append(output)

    def _wait_until(self, session: _Session, output, target: float) -> bool:
        while True:
            if session.stop.is_set():
                return False
            self._flush_volume(session, output)
            remaining = target - self._clock()
            if remaining <= 0:
                return True
            if self._wait_fn is not None:
                self._wait_fn(remaining)
            else:
                session.wake.wait(remaining)
                session.wake.clear()

    def _flush_volume(self, session: _Session, output) -> None:
        with self._lock:
            if not session.volume_dirty:
                return
            session.volume_dirty = False
            volume = self._volume
        if session.stop.is_set():
            return
        try:
            output.control_change(7, round(volume * 127 / 100))
        except Exception:
            pass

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

    def _notes_off(self, output, active) -> None:
        for note in active:
            try:
                output.note_off(note)
            except Exception:
                pass
        active.clear()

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

    def _run_segments(self, session: _Session, output, active, start_clock: float) -> None:
        for index in range(session.index, len(self._segments)):
            chord, t0, t1 = self._segments[index]
            if t1 <= t0:
                continue
            if not self._wait_until(session, output, start_clock + t0):
                return
            self._notes_off(output, active)
            if session.stop.is_set():
                return
            notes = self._notes_for(chord)
            if notes:
                for number, strike in enumerate(self._strike_times(t0, t1)):
                    if number:
                        if not self._wait_until(session, output, start_clock + strike):
                            return
                        self._notes_off(output, active)
                    if session.stop.is_set():
                        return
                    active[:] = list(notes)
                    for note in notes:
                        if session.stop.is_set():
                            return
                        output.note_on(note, self._velocity)
            if not self._wait_until(session, output, start_clock + t1):
                return
            self._notes_off(output, active)
