#!/usr/bin/env python3
"""음원 코드/조성 분석기 — GUI 버전.

"파일 열기" 버튼으로 음원을 불러오면 분석이 자동으로 시작되고,
결과(조성/BPM/코드 진행)가 창 안에 표시된다.
분석 로직은 analyze.py 를 그대로 사용한다 (GUI는 껍데기).
"""

import collections
import contextlib
import io
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import traceback
import webbrowser

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import analyze
import ssak_update
from ssak_installer import Client as UpdateClient, Config as UpdateConfig
from version import APP_VERSION

# 리포 루트의 version.json (raw.githubusercontent — 무료, CI가 태그 릴리스 때 갱신)
VERSION_INFO_URL = (
    "https://raw.githubusercontent.com/gyqls051-arch/ssakssak-chord-analyzer/main/version.json"
)

AUDIO_FILETYPES = [
    ("오디오 파일", "*.mp3 *.wav *.flac *.m4a *.ogg"),
    ("모든 파일", "*.*"),
]

OFFCUT_URL = "https://www.offcut.dev/?utm_source=ssakssak_chord&utm_medium=app_banner"
ALLOWED_OFFCUT_URLS = frozenset({
    OFFCUT_URL,
    "https://www.offcut.dev",
    "https://www.offcut.dev/",
})
RELEASES_URL = ssak_update.manual_release_url("ssakssak-chord-analyzer")
_RELEASE_URL_RE = re.compile(
    r"^https://github\.com/gyqls051-arch/ssakssak-chord-analyzer/releases"
    r"(?:/(?:latest|tag/v[0-9]+(?:\.[0-9]+){2}))?$"
)

DONE = object()  # 작업 완료 신호


# --- 외부 주소 ---

def _has_unsafe_url_chars(url) -> bool:
    return not isinstance(url, str) or "\\" in url or any(c.isspace() or ord(c) < 32 for c in url)


def is_allowed_release_url(url) -> bool:
    """이 앱의 공식 GitHub 릴리스 페이지 주소만 허용한다."""
    if _has_unsafe_url_chars(url):
        return False
    return url == RELEASES_URL or bool(_RELEASE_URL_RE.fullmatch(url))


def is_allowed_url(url) -> bool:
    """앱이 여는 주소는 OFFCUT 공식 사이트(고정 경로/utm)와 이 앱의 공식 릴리스 페이지뿐이다."""
    if _has_unsafe_url_chars(url):
        return False
    return url in ALLOWED_OFFCUT_URLS or is_allowed_release_url(url)


def open_url(url) -> bool:
    if not is_allowed_url(url):
        return False
    try:
        return bool(webbrowser.open(url))
    except (webbrowser.Error, OSError):
        return False


def open_folder(path: str) -> bool:
    folder = os.path.dirname(os.path.abspath(path))
    try:
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
        return True
    except OSError:
        return False


# --- 단일 인스턴스 ---

class SingleInstance:
    """프로세스가 끝나면 OS가 잠금을 풀어 주므로 강제 종료 뒤에도 다시 켤 수 있다."""

    def __init__(self, name: str = "SsakSsakChordAnalyzer.SingleInstance"):
        self.name = name
        self._handle = None

    def acquire(self) -> bool:
        """이미 실행 중일 때만 False. 잠금 자체를 만들 수 없는 환경에서는 실행을 막지 않는다."""
        return self._acquire_windows() if sys.platform == "win32" else self._acquire_posix()

    def _acquire_windows(self) -> bool:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, "Local\\" + self.name)
        error = ctypes.get_last_error()
        if not handle:
            return error != 5  # ERROR_ACCESS_DENIED: 다른 권한으로 이미 실행 중
        if error == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def _acquire_posix(self) -> bool:
        import fcntl
        path = os.path.join(tempfile.gettempdir(), f"{self.name}.{os.getuid()}.lock")
        try:
            lock = open(path, "a")
        except OSError:
            return True
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            return False
        except OSError:
            lock.close()
            return True
        self._handle = lock
        return True

    def release(self):
        handle, self._handle = self._handle, None
        if handle is None:
            return
        if sys.platform == "win32":
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))
        else:
            handle.close()


# --- 분석 워커 ---

class AnalysisCancelled(BaseException):
    """analyze 내부의 `except Exception`에 먹히지 않도록 BaseException을 쓴다."""


class _ThreadStreamProxy(io.TextIOBase):
    """등록된 워커 스레드의 출력만 대상 스트림으로 보내고 타 스레드는 원래 스트림으로 흘린다."""

    def __init__(self, fallback):
        self._fallback = fallback
        self._targets = {}
        self._lock = threading.Lock()

    def push_target(self, tid: int, stream):
        with self._lock:
            self._targets.setdefault(tid, []).append(stream)

    def pop_target(self, tid: int):
        with self._lock:
            stack = self._targets.get(tid)
            if stack:
                stack.pop()
                if not stack:
                    del self._targets[tid]

    def _current(self):
        with self._lock:
            stack = self._targets.get(threading.get_ident())
            return stack[-1] if stack else self._fallback

    def write(self, s):
        target = self._current()
        return target.write(s) if target is not None else len(s)

    def flush(self):
        target = self._current()
        if target is not None and hasattr(target, "flush"):
            target.flush()

    def isatty(self):
        target = self._current()
        return target.isatty() if target is not None and hasattr(target, "isatty") else False

    @property
    def encoding(self):
        target = self._current()
        return getattr(target, "encoding", "utf-8") if target is not None else "utf-8"


_REDIRECT_LOCK = threading.Lock()
_REDIRECT_DEPTH = 0
_STDOUT_PROXY = None
_STDERR_PROXY = None
_ORIG_STDOUT = None
_ORIG_STDERR = None


@contextlib.contextmanager
def _capture_thread_output(stream):
    """현재 스레드의 stdout/stderr만 stream으로 캡처해 타 스레드 출력 혼입을 막는다."""
    global _REDIRECT_DEPTH, _STDOUT_PROXY, _STDERR_PROXY, _ORIG_STDOUT, _ORIG_STDERR
    tid = threading.get_ident()
    with _REDIRECT_LOCK:
        if _REDIRECT_DEPTH == 0:
            _ORIG_STDOUT, _ORIG_STDERR = sys.stdout, sys.stderr
            _STDOUT_PROXY = _ThreadStreamProxy(_ORIG_STDOUT)
            _STDERR_PROXY = _ThreadStreamProxy(_ORIG_STDERR)
            sys.stdout, sys.stderr = _STDOUT_PROXY, _STDERR_PROXY
        _REDIRECT_DEPTH += 1
        stdout_proxy, stderr_proxy = _STDOUT_PROXY, _STDERR_PROXY
        stdout_proxy.push_target(tid, stream)
        stderr_proxy.push_target(tid, stream)
    try:
        yield stream
    finally:
        with _REDIRECT_LOCK:
            stdout_proxy.pop_target(tid)
            stderr_proxy.pop_target(tid)
            _REDIRECT_DEPTH -= 1
            if _REDIRECT_DEPTH == 0:
                if sys.stdout is stdout_proxy:
                    sys.stdout = _ORIG_STDOUT
                if sys.stderr is stderr_proxy:
                    sys.stderr = _ORIG_STDERR
                _STDOUT_PROXY = _STDERR_PROXY = None
                _ORIG_STDOUT = _ORIG_STDERR = None


class QueueWriter(io.TextIOBase):
    """print 출력을 GUI 큐로 보내는 스트림. 중단 요청은 다음 출력 시점에 반영된다."""

    def __init__(self, q: queue.Queue, cancel: threading.Event | None = None):
        self.q = q
        self.cancel = cancel
        self.owner = threading.get_ident()
        self.error = ""

    def write(self, s):
        if threading.get_ident() != self.owner:
            return len(s)
        if self.cancel is not None and self.cancel.is_set():
            raise AnalysisCancelled()
        if s:
            if "[오류]" in s:
                self.error = s.strip()
            self.q.put(s)
        return len(s)


def run_analysis(path: str, q: queue.Queue, result: dict, use_sevenths: bool,
                 cancel: threading.Event | None = None):
    """워커 스레드: 분석만 하고(파일 저장 없음) 출력은 큐로, 결과는 result로 전달.

    실패하면 result["error"], 사용자가 멈추면 result["cancelled"] 를 채운다.
    """
    writer = QueueWriter(q, cancel)
    try:
        with _capture_thread_output(writer):
            result.update(analyze.analyze(input_path=path, output_path=None,
                                          use_sevenths=use_sevenths))
    except AnalysisCancelled:
        result["cancelled"] = True
    except SystemExit:  # analyze 내부의 sys.exit — 원인은 [오류] 줄에 있다
        result["error"] = writer.error or "분석기가 이유를 남기지 않고 멈췄습니다."
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        q.put(DONE)


def explain_failure(raw: str) -> tuple[str, str]:
    """기술 원문을 (예상 원인, 다음에 할 일)로 바꾼다."""
    if "찾을 수 없습니다" in raw:
        return ("파일이 옮겨졌거나 이름이 바뀌었거나, USB·네트워크 드라이브 연결이 끊겼을 수 있습니다.",
                "파일 위치를 확인한 뒤 다시 선택해 주세요.")
    if "지원하지 않는 포맷" in raw:
        return ("이 앱이 읽을 수 없는 파일 형식입니다.",
                "mp3, wav, flac, m4a, ogg 중 하나로 변환한 뒤 다시 선택해 주세요.")
    if "MemoryError" in raw or "Unable to allocate" in raw:
        return ("곡이 너무 길어 메모리가 부족합니다.",
                "다른 프로그램을 닫고 다시 시도하거나, 곡을 짧게 잘라 분석해 주세요.")
    if "비어 있습니다" in raw:
        return ("파일에 소리 데이터가 들어 있지 않습니다.",
                "다른 프로그램에서 재생되는지 확인하고, 다른 파일로 시도해 주세요.")
    if "오디오 로드 실패" in raw:
        return ("파일이 손상됐거나 복사 방지가 걸렸거나, 이 PC에 해당 형식의 디코더가 없을 수 있습니다.",
                "재생되는 파일이라면 wav로 변환한 뒤 다시 시도해 주세요.")
    return ("분석 중 예상하지 못한 문제가 생겼습니다.",
            "다시 시도하고, 계속 실패하면 wav로 변환하거나 다른 파일로 확인해 주세요.")


def shorten_middle(text: str, limit: int = 60) -> str:
    """긴 경로가 버튼을 밀어내지 않게 가운데를 줄인다. 파일명 쪽을 더 남긴다."""
    if len(text) <= limit:
        return text
    head = limit // 3
    return text[:head] + "…" + text[-(limit - head - 1):]


def _estimate_lines(text: str, width: int = 48) -> int:
    return sum(max(1, (len(line) + width - 1) // width) for line in text.splitlines()) or 1


class App:
    MAX_DIALOG_BODY_LINES = 12
    SCROLL_BODY_THRESHOLD = 8

    def __init__(self, root: tk.Tk):
        self.root = root
        self.q = queue.Queue()
        self.running = False
        self.exporting = False
        self.last_input = None
        self.last_saved = None
        self.result = {}  # 워커가 채우는 분석 결과 (segments)
        self._result_id = 0
        self._active_dialog = None
        self._dialog_queue = collections.deque()
        self._cancel = threading.Event()
        self._closed = False

        root.title("음원 코드/조성 분석기")
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        root.geometry(f"{self.px(760)}x{self.px(560)}")
        root.minsize(self.px(640), self.px(420))
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        # --- 상단: 파일 선택 + 실행 버튼 ---
        top = ttk.Frame(root, padding=(10, 10, 10, 4))
        top.pack(fill="x")

        self.open_btn = ttk.Button(top, text="🎵  음원 파일 열기", command=self.pick_file)
        self.open_btn.pack(side="left")

        self.analyze_btn = ttk.Button(top, text="▶  분석 시작", command=self.on_analyze,
                                      state="disabled")
        self.analyze_btn.pack(side="left", padx=(6, 0))

        self.sevenths_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="7th 코드 인식", variable=self.sevenths_var
                        ).pack(side="left", padx=(8, 0))

        # 내보내기 버튼들 (분석 완료 후 활성화 — 저장은 사용자가 원할 때만)
        self.midi_btn = ttk.Button(top, text="🎹 MIDI 저장", command=self.export_midi,
                                   state="disabled")
        self.midi_btn.pack(side="right", padx=(6, 0))

        self.image_btn = ttk.Button(top, text="🖼 이미지 저장", command=self.export_image,
                                    state="disabled")
        self.image_btn.pack(side="right", padx=(6, 0))

        self.doc_btn = ttk.Button(top, text="📄 문서 내보내기", command=self.export_doc,
                                  state="disabled")
        self.doc_btn.pack(side="right")

        self.path_var = tk.StringVar(value="mp3 / wav / flac / m4a / ogg 파일을 선택하세요")
        ttk.Label(root, textvariable=self.path_var, foreground="#555", padding=(12, 0, 10, 6)
                  ).pack(fill="x")

        # --- 하단 요소는 창이 작아도 잘리지 않게 본문보다 먼저 배치한다 ---
        # 추천 도구(AD) 한 줄 배너 (OFFCUT STUDIO) — 고정 문구라 오프라인에서도 그대로다
        adbar = tk.Frame(root, bg="#28324c")
        adbar.pack(fill="x", side="bottom")
        tk.Button(adbar, text="보러가기", command=lambda: self.visit(OFFCUT_URL),
                  bg="#3a4668", fg="#ffffff", activebackground="#4a577c",
                  activeforeground="#ffffff", relief="flat", bd=0, cursor="hand2",
                  font=("Malgun Gothic", 8), padx=8, pady=1
                  ).pack(side="right", padx=10, pady=4)
        tk.Label(adbar, text="추천 도구 · AD  |  OFFCUT STUDIO — 긴 영상, 컷만 쏙쏙 뽑는 프리미어 편집 가속기",
                 bg="#28324c", fg="#cdd3e2", font=("Malgun Gothic", 8), anchor="w"
                 ).pack(side="left", fill="x", expand=True, padx=(10, 0))

        # 상태바 + 완료 후 폴더 열기 + 업데이트 확인
        bar = ttk.Frame(root, padding=(10, 2))
        bar.pack(fill="x", side="bottom")
        self.update_btn = ttk.Button(bar, text=f"v{APP_VERSION} 업데이트 확인",
                                     command=self.check_updates)
        self.update_btn.pack(side="right")
        self.folder_btn = ttk.Button(bar, text="폴더 열기", command=self.open_saved_folder)
        self.status_var = tk.StringVar(value="대기 중")
        self.status_label = ttk.Label(bar, textvariable=self.status_var)
        self.status_label.pack(side="left", fill="x", expand=True)

        # --- 진행바 (6단계 진행 상황을 [n/6] 마커로 파싱해서 표시) ---
        progress_row = ttk.Frame(root)
        progress_row.pack(fill="x", padx=10)
        self.cancel_btn = ttk.Button(progress_row, text="분석 중단", command=self.cancel_analysis,
                                     state="disabled")
        self.cancel_btn.pack(side="right", padx=(6, 0))
        self.progress = ttk.Progressbar(progress_row, mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True)

        # --- 결과 출력 ---
        self.text = ScrolledText(root, wrap="word", font=("Malgun Gothic", 10),
                                 state="disabled", padx=8, pady=8)
        self.text.pack(fill="both", expand=True, padx=10, pady=10)

        self._update_results = queue.Queue()
        self._update_installing = False
        self._update_requested = False  # 사용자가 직접 눌렀을 때만 "최신/연결 실패"를 알린다
        self._pending_update = None     # 작업 중에 온 안내는 끝난 뒤에 보여 준다
        self._update_client = UpdateClient(
            UpdateConfig("ssakssak-chord-analyzer", "SsakSsakChordAnalyzer.exe", "portable", "SsakSsak Chord Analyzer"),
            APP_VERSION, self._update_results.put)
        self._update_client.recover()
        self._start_update_check()

        self.append(
            "음원 코드/조성 분석기\n"
            "─────────────────────────────────────\n"
            "1. [음원 파일 열기] 버튼으로 파일을 선택하고\n"
            "2. [▶ 분석 시작] 버튼을 누르면 분석이 시작됩니다.\n\n"
            "분석이 끝나면 조성(스케일), BPM, 코드 진행이 여기에 표시됩니다.\n"
            "파일은 자동으로 만들어지지 않고, 필요할 때만 버튼으로 저장하세요:\n"
            "  📄 문서 내보내기 — 분석 결과 텍스트(.txt)\n"
            "  🖼 이미지 저장 — 코드 타임라인 그림(.png)\n"
            "  🎹 MIDI 저장 — 코드 진행 미디(.mid)\n\n"
            "음원은 이 PC 안에서만 분석하며 외부로 보내지 않습니다.\n"
            "※ 결과는 참고용 근사치입니다.\n"
        )

        # 탐색기에서 exe 아이콘 위에 파일을 끌어다 놓고 실행한 경우: 경로만 채워둔다
        if len(sys.argv) == 2 and os.path.isfile(sys.argv[1]):
            self.set_file(sys.argv[1])

        root.after(100, self.poll_queue)

    # --- 공통 ---

    def px(self, n: int) -> int:
        return round(n * self.scale)

    @property
    def busy(self) -> bool:
        return self.running or self.exporting

    def dialog(self, title, heading, body, buttons, detail="", on_close=None):
        """구체적인 동사 버튼을 쓰는 안내창. 열려 있는 모달이 있으면 닫힌 뒤 순차 표시한다.

        buttons: [(문구, 콜백 또는 None), ...] — 첫 버튼이 기본(Enter), Esc/X는 on_close.
        """
        if self._closed:
            return None
        spec = (title, heading, body, buttons, detail, on_close)
        if getattr(self, "_active_dialog", None) is not None:
            self._dialog_queue.append(spec)
            return None
        return self._open_dialog(*spec)

    def _open_dialog(self, title, heading, body, buttons, detail="", on_close=None):
        win = tk.Toplevel(self.root)
        self._active_dialog = win
        try:
            win.withdraw()
            win.title(title)
            win.transient(self.root)
            win.resizable(False, False)
            wrap = self.px(440)
            frame = ttk.Frame(win, padding=16)
            frame.pack(fill="both", expand=True)
            ttk.Label(frame, text=heading, font=("Malgun Gothic", 11, "bold"),
                      wraplength=wrap, justify="left").pack(anchor="w")

            closed = False

            def close(callback=None):
                nonlocal closed
                if closed:
                    return
                closed = True
                try:
                    win.grab_release()
                except tk.TclError:
                    pass
                try:
                    win.destroy()
                except tk.TclError:
                    pass
                if self._active_dialog is win:
                    self._active_dialog = None
                if callback:
                    callback()
                self._show_next_dialog()

            # 하단 버튼 바를 본문보다 먼저 배치해 긴 본문에도 버튼이 밀려나지 않게 한다
            row = ttk.Frame(frame)
            row.pack(side="bottom", fill="x", pady=(16, 0))

            est_lines = _estimate_lines(body)
            if est_lines > self.SCROLL_BODY_THRESHOLD:
                body_box = ScrolledText(frame, height=min(self.MAX_DIALOG_BODY_LINES, est_lines),
                                        width=52, wrap="word", font=("Malgun Gothic", 9))
                body_box.insert("1.0", body)
                body_box.config(state="disabled")
                body_box.pack(fill="both", expand=True, pady=(8, 0))
            else:
                ttk.Label(frame, text=body, wraplength=wrap, justify="left").pack(anchor="w", pady=(8, 0))

            if detail:
                box = ScrolledText(frame, height=8, width=50, wrap="word", font=("Consolas", 9))
                box.insert("1.0", detail)
                box.config(state="disabled")

                def toggle():
                    if box.frame.winfo_manager():  # ScrolledText의 pack은 바깥 frame에 걸린다
                        box.pack_forget()
                        more.config(text="자세히 보기")
                    else:
                        box.pack(fill="both", expand=True, pady=(12, 0))
                        more.config(text="자세히 닫기")
                more = ttk.Button(row, text="자세히 보기", command=toggle)
                more.pack(side="left")

            btn = None
            for label, callback in reversed(buttons):
                btn = ttk.Button(row, text=label, command=lambda cb=callback: close(cb))
                btn.bind("<Return>", lambda e: e.widget.invoke())
                btn.pack(side="right", padx=(6, 0))
            if btn is not None:
                btn.focus_set()  # 마지막에 만든 것이 첫 버튼
            win.bind("<Escape>", lambda e: close(on_close))
            win.protocol("WM_DELETE_WINDOW", lambda: close(on_close))

            win.update_idletasks()
            x = max(0, self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2)
            y = max(0, self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 3)
            win.geometry(f"+{x}+{y}")
            win.deiconify()
            win.grab_set()
            return win
        except Exception:
            if self._active_dialog is win:
                self._active_dialog = None
            try:
                win.destroy()
            except tk.TclError:
                pass
            raise

    def _show_next_dialog(self):
        if self._closed or getattr(self, "_active_dialog", None) is not None:
            return
        q = getattr(self, "_dialog_queue", None)
        if q:
            self._open_dialog(*q.popleft())
            return
        if not self.busy:
            self._show_pending_update()

    def visit(self, url: str):
        if not open_url(url):
            self.status_var.set("브라우저를 열지 못했습니다. 기본 브라우저 설정을 확인해 주세요.")

    def on_close(self):
        if self._update_installing:
            self.status_var.set("업데이트를 적용하는 중입니다. 잠시만 기다려 주세요…")
        elif self.exporting:
            self.status_var.set("파일을 저장하는 중입니다. 저장이 끝나면 닫아 주세요…")
        elif self.running:
            self.dialog("분석 중", "분석을 중단하고 종료할까요?",
                        "지금 종료하면 진행 중인 분석 결과는 남지 않습니다.",
                        [("계속 분석하기", None), ("중단하고 종료하기", self.quit)])
        else:
            self.quit()

    def quit(self):
        self._cancel.set()
        self._update_client.cancel()  # 받아 둔 업데이트 파일 정리
        self._closed = True
        if getattr(self, "_dialog_queue", None):
            self._dialog_queue.clear()
        self._active_dialog = None
        self.root.destroy()

    # --- UI 동작 ---

    def pick_file(self):
        if self._update_installing or self.busy:
            return
        path = filedialog.askopenfilename(title="분석할 음원 파일 선택",
                                          filetypes=AUDIO_FILETYPES)
        if path:
            self.set_file(path)

    def set_file(self, path: str):
        """파일을 선택만 해두고, 분석은 [분석 시작] 버튼을 눌러야 실행."""
        self.last_input = path
        self._result_id = getattr(self, "_result_id", 0) + 1
        self.path_var.set(shorten_middle(path))
        self.result.clear()
        self.refresh_buttons()
        self.progress["value"] = 0
        self.folder_btn.pack_forget()
        self.status_var.set("파일 선택됨 — [▶ 분석 시작] 버튼을 누르세요")

    def refresh_buttons(self):
        """버튼 상태는 현재 작업 상태 하나에서만 정한다."""
        def state(on):
            return "normal" if on else "disabled"
        idle = not self.busy
        self.open_btn.config(state=state(idle))
        self.analyze_btn.config(state=state(idle and self.last_input))
        self.cancel_btn.config(state=state(self.running and not self._cancel.is_set()))
        for btn in (self.doc_btn, self.image_btn, self.midi_btn):
            btn.config(state=state(idle and self.result.get("segments")))

    def on_analyze(self):
        if self._update_installing or self.busy or not self.last_input:
            return
        self.start(self.last_input)

    def start(self, path: str):
        self.running = True
        self._cancel.clear()
        self._result_id = getattr(self, "_result_id", 0) + 1
        self.result.clear()
        self.refresh_buttons()
        self.folder_btn.pack_forget()
        self.status_var.set("분석 시작… (곡 길이에 따라 수십 초 걸릴 수 있습니다)")
        self.clear()
        self.progress["value"] = 2
        threading.Thread(target=run_analysis,
                         args=(path, self.q, self.result, self.sevenths_var.get(), self._cancel),
                         daemon=True).start()

    def cancel_analysis(self):
        if self.running:
            self._cancel.set()
            self.refresh_buttons()
            self.status_var.set("중단하는 중… 현재 단계가 끝나면 멈춥니다")

    STAGE_RE = re.compile(r"\[(\d)/6\]\s*(.+)")

    def poll_queue(self):
        try:
            self._drain_queues()
        finally:  # 처리 중 예외가 나도 화면 갱신이 멈추지 않게 한다
            if not self._closed:
                self.root.after(100, self.poll_queue)

    def _drain_queues(self):
        try:
            self._on_update_result(self._update_results.get_nowait())
        except queue.Empty:
            pass
        while not self._closed:
            try:
                item = self.q.get_nowait()
            except queue.Empty:
                return
            if item is DONE:
                self.finish()
            elif callable(item):
                item()
            else:
                self.append(item)
                # "[n/6] 단계명" 마커를 찾아 진행바/상태바 갱신
                for m in self.STAGE_RE.finditer(item):
                    step = int(m.group(1))
                    self.progress["value"] = step / 6 * 100
                    if not self._cancel.is_set():
                        self.status_var.set(f"진행 중 ({step}/6) — {m.group(2).strip()}")

    def finish(self):
        self.running = False
        self.refresh_buttons()
        self.progress["value"] = 100 if self.result.get("segments") else 0
        if self.result.get("segments"):
            self.status_var.set("완료 — 필요하면 내보내기 버튼으로 문서/이미지/MIDI를 저장하세요")
        elif self.result.get("cancelled"):
            self.status_var.set("분석을 중단했습니다 — 다시 하려면 [▶ 분석 시작]을 누르세요")
        else:
            self.status_var.set("분석 실패 — [▶ 분석 시작]으로 다시 시도할 수 있습니다")
            raw = self.result.get("error") or "코드 구간을 찾지 못했습니다."
            cause, action = explain_failure(raw)
            self.dialog("분석 실패", f"'{shorten_middle(os.path.basename(self.last_input), 40)}' 파일을 분석하지 못했습니다",
                        f"예상 원인: {cause}\n\n해결 방법: {action}",
                        [("다시 시도", self.on_analyze), ("다른 파일 선택", self.pick_file), ("닫기", None)],
                        detail=raw)
        self._show_pending_update()

    # --- 내보내기 (사용자가 버튼을 눌렀을 때만 파일 생성) ---

    def _ask_save_path(self, title, ext, filetypes, source_path=None, initial_path=None):
        """저장 위치를 물어본다. 기본값: 음원 폴더 / 음원이름_chords.<ext> (덮어쓰기는 OS 창이 확인)"""
        if initial_path:
            initialdir = os.path.dirname(os.path.abspath(initial_path))
            initialfile = os.path.basename(initial_path)
        else:
            src = source_path or self.last_input
            base = os.path.splitext(os.path.basename(src))[0]
            initialdir = os.path.dirname(os.path.abspath(src))
            initialfile = f"{base}_chords{ext}"
        return filedialog.asksaveasfilename(
            title=title,
            initialdir=initialdir,
            initialfile=initialfile,
            defaultextension=ext,
            filetypes=filetypes,
        )

    def export_doc(self):
        lines = self.result.get("report_lines")
        if lines:
            snapshot_lines = list(lines)
            self._export("문서", ".txt", [("텍스트 파일", "*.txt")],
                         lambda path: analyze.write_report(snapshot_lines, path))

    def export_image(self):
        segments = self.result.get("segments")
        if segments:
            snapshot_segments = list(segments)
            duration, source = self.result["duration"], self.last_input
            self._export("이미지", ".png", [("PNG 이미지", "*.png")],
                         lambda path: analyze.save_visualization(snapshot_segments, duration, source, path))

    def export_midi(self):
        segments = self.result.get("segments")
        if not segments:
            return
        if all(chord == "N.C." for chord, _, _ in segments):
            self.dialog("MIDI 저장", "MIDI로 저장할 코드가 없습니다",
                        "모든 구간이 무화음(N.C.)으로 분석됐습니다. 화음이 더 또렷한 음원으로 시도해 주세요.",
                        [("닫기", None)])
            return
        snapshot_segments = list(segments)
        tempo = self.result.get("tempo", 0)
        self._export("MIDI", ".mid", [("MIDI 파일", "*.mid")],
                     lambda path: analyze.save_midi(snapshot_segments, path, tempo_bpm=tempo))

    def _export(self, label, ext, filetypes, save, source_path=None, initial_path=None, snapshot=None):
        if self.busy or self._update_installing:
            return
        if snapshot is None:
            snapshot = {
                "input": source_path if source_path is not None else self.last_input,
                "result_id": getattr(self, "_result_id", 0),
                "had_segments": bool(self.result.get("segments")),
            }
        path = self._ask_save_path(f"{label} 저장", ext, filetypes, snapshot["input"], initial_path)
        if not path:
            return
        attempt_snapshot = {**snapshot, "path": path}
        self.exporting = True
        self.refresh_buttons()
        self.folder_btn.pack_forget()
        self.status_var.set(f"{label} 저장 중…")

        def work():  # 그림 그리기는 몇 초 걸릴 수 있어 화면 스레드 밖에서 한다
            log = io.StringIO()
            try:
                with _capture_thread_output(log):
                    ok = save(path)
                detail = "" if ok else (log.getvalue().strip() or "저장 함수가 실패를 돌려줬습니다.")
            except Exception:
                detail = traceback.format_exc()
            self.q.put(lambda: self._export_done(
                label, path, detail,
                lambda: self._retry_export(attempt_snapshot, label, ext, filetypes, save),
            ))
        threading.Thread(target=work, daemon=True).start()

    def _retry_export(self, snapshot, label, ext, filetypes, save):
        """실패 시점의 곡·분석 결과와 현재 상태가 같을 때만 다시 저장한다."""
        current_id = getattr(self, "_result_id", 0)
        same_song = (
            self.last_input == snapshot["input"]
            and current_id == snapshot["result_id"]
            and (not snapshot["had_segments"] or bool(self.result.get("segments")))
        )
        if not same_song:
            name = shorten_middle(os.path.basename(snapshot["input"] or ""), 40) or "이전 곡"
            self.status_var.set("선택된 곡이나 분석 결과가 바뀌어 이전 저장 재시도를 취소했습니다")
            self.dialog(
                "다시 저장할 수 없습니다",
                "현재 선택된 곡이 바뀌었습니다",
                f"저장에 실패했던 '{name}'의 분석 결과가 현재 화면의 곡과 달라 재시도를 취소했습니다.\n\n"
                "현재 곡을 저장하려면 상단의 내보내기 버튼을 다시 눌러 주세요.",
                [("닫기", None)],
            )
            return
        self._export(label, ext, filetypes, save,
                     source_path=snapshot["input"],
                     initial_path=snapshot.get("path"),
                     snapshot=snapshot)

    def _export_done(self, label, path, detail, retry):
        self.exporting = False
        self.refresh_buttons()
        if detail:
            self.status_var.set(f"{label} 저장 실패 — 다른 위치에 다시 저장해 보세요")
            self.dialog("저장 실패", f"{label} 파일을 저장하지 못했습니다",
                        "예상 원인: 같은 파일이 다른 프로그램에서 열려 있거나, 폴더에 쓸 권한 또는 남은 공간이 없을 수 있습니다.\n\n"
                        "해결 방법: 열려 있는 파일을 닫고, 바탕 화면이나 문서 폴더 같은 다른 위치에 저장해 주세요.",
                        [("다시 저장하기", retry), ("닫기", None)], detail=detail)
        else:
            self.last_saved = path
            self.status_var.set(f"{label} 저장 완료: {shorten_middle(os.path.basename(path), 40)}")
            self.folder_btn.pack(side="right", padx=(0, 6))
        self._show_pending_update()

    def open_saved_folder(self):
        if self.last_saved and not open_folder(self.last_saved):
            self.status_var.set("폴더를 열지 못했습니다. 폴더가 옮겨졌거나 지워졌는지 확인해 주세요.")

    # --- 텍스트 위젯 헬퍼 ---

    def append(self, s: str):
        self.text.config(state="normal")
        self.text.insert("end", s)
        self.text.see("end")
        self.text.config(state="disabled")

    def clear(self):
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")

    # --- 업데이트 ---

    def _start_update_check(self):
        # 워커 스레드에서 Tk를 호출하지 않도록 큐로 전달한다. client를 넘기면 서명 요건도 미리 검사한다.
        self.update_btn.config(state="disabled")
        ssak_update.check_for_update(APP_VERSION, VERSION_INFO_URL, self._update_results.put,
                                     client=self._update_client)

    def check_updates(self):
        if self._update_installing:
            return
        self._update_requested = True
        self.status_var.set("업데이트 확인 중…")
        self._start_update_check()

    def _show_pending_update(self):
        if self.busy or getattr(self, "_active_dialog", None) is not None:
            return
        d, self._pending_update = self._pending_update, None
        if d:
            self._on_update_result(d)

    def _on_update_result(self, d):
        kind = d.get("kind")
        requested = self._update_requested
        if kind == "install_started":
            self._closed = True
            self.root.destroy()
            return
        if kind == "install_error":
            self._update_installing = False
        if (self.busy or getattr(self, "_active_dialog", None) is not None) and kind != "uptodate" and (kind != "error" or requested):
            self._pending_update = d
            return
        self._update_requested = False
        self.update_btn.config(state="normal")

        if kind in ("new_version", "force_update"):
            started = self._update_client.begin(d.get("latest", ""), release_tag=d.get("release_tag") or None,
                                                sha256=d.get("sha256") or None)
            if started:
                self.update_btn.config(state="disabled")
                self.status_var.set(f"{d.get('message', '')} 설치 파일을 확인하는 중…".strip())
        elif kind == "install_ready":
            self.dialog("업데이트 준비 완료", "새 버전으로 업데이트할까요?",
                        "공식 배포 파일인지 확인을 마쳤습니다. 앱이 닫혔다가 새 버전으로 다시 열립니다.\n"
                        "저장하지 않은 분석 결과는 남지 않습니다.",
                        [("나중에", self._update_client.cancel), ("업데이트하고 다시 시작", self._install_update)],
                        on_close=self._update_client.cancel)
        elif kind == "manual_update":
            latest = d.get("latest")
            heading = f"새 버전(v{latest})이 있습니다" if latest else "새 버전 확인이 필요합니다"
            self._manual_dialog("새 버전 안내", heading, d)
        elif kind == "killswitch":
            self._manual_dialog("사용 중지 안내", "이 버전은 사용을 멈춰 주세요", d)
        elif kind == "install_error":
            self._manual_dialog("업데이트 보류", "업데이트를 설치하지 못했습니다", d,
                                note="현재 앱은 계속 사용할 수 있습니다.", retry=True)
        elif kind == "error" and requested:  # 시작할 때의 연결 실패는 조용히 넘어간다 (오프라인 사용)
            self._manual_dialog("업데이트 확인 실패", "업데이트를 확인하지 못했습니다", d,
                                note="현재 앱은 계속 사용할 수 있습니다.", retry=True)
        elif kind == "uptodate" and requested:
            self.status_var.set(f"최신 버전입니다 (v{APP_VERSION})")

    def _manual_dialog(self, title, heading, d, note="", retry=False):
        """원인 안내 + 공식 릴리스 페이지 버튼. 허용 목록에 없는 주소면 버튼을 숨긴다."""
        self.status_var.set(heading)
        parts = [d.get("message") or "자동으로 업데이트할 수 없습니다."]
        if d.get("required"):
            parts.insert(0, "지금 쓰는 버전은 지원이 종료되었습니다.")
        if d.get("kind") == "manual_update" and d.get("release_notes"):
            parts.append("달라진 점: " + d["release_notes"])
        if note:
            parts.append(note)
        buttons = []
        url = d.get("manual_url")
        if is_allowed_release_url(url):
            buttons.append(("공식 릴리스 페이지 열기", lambda u=url: self.visit(u)))
        if retry:
            buttons.append(("다시 시도", self.check_updates))
        buttons.append(("닫기", None))
        self.dialog(title, heading, "\n\n".join(parts), buttons)

    def _install_update(self):
        if self.busy:
            self._update_client.cancel()
            return
        self._update_installing = self._update_client.install()
        if self._update_installing:
            self.status_var.set("업데이트를 적용하는 중입니다…")


def main():
    if sys.platform == "win32":
        try:  # 창을 만들기 전에 설정해야 배율이 맞는다
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)  # 고해상도 화면에서 흐릿함 방지
        except (AttributeError, OSError):
            pass
    instance = SingleInstance()
    root = tk.Tk()
    if not instance.acquire():
        root.withdraw()
        messagebox.showinfo("이미 실행 중입니다",
                            "음원 코드/조성 분석기가 이미 열려 있습니다.\n\n"
                            "작업 표시줄에서 열려 있는 창을 선택한 뒤 [음원 파일 열기]로 파일을 불러와 주세요.")
        root.destroy()
        return
    icon_root = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    icon_dir = os.path.join(icon_root, "assets", "brand")
    if sys.platform == "win32":
        root.iconbitmap(default=os.path.join(icon_dir, "app.ico"))
    else:
        root._brand_icon = tk.PhotoImage(file=os.path.join(icon_dir, "app.png"))
        root.iconphoto(True, root._brand_icon)
    App(root)
    try:
        root.mainloop()
    finally:
        instance.release()


if __name__ == "__main__":
    main()
