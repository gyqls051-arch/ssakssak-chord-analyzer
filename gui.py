#!/usr/bin/env python3
"""음원 코드/조성 분석기 — GUI 버전.

"파일 열기" 버튼으로 음원을 불러오면 분석이 자동으로 시작되고,
결과(조성/BPM/코드 진행)가 창 안에 표시된다.
분석 로직은 analyze.py 를 그대로 사용한다 (GUI는 껍데기).
"""

import collections
import contextlib
import dataclasses
import io
import json
import math
import os
import pathlib
import queue
import re
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser

import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image, ImageDraw

import analyze
import chord_names
import chord_player
import report_link
import ssak_update
import ui_kit
import update_product
from update_controller import UpdateController, in_app_update_available
from ui_kit import ScrolledText
from version import APP_VERSION

# 리포 루트의 version.json (raw.githubusercontent — 무료, CI가 태그 릴리스 때 갱신)
VERSION_INFO_URL = (
    "https://raw.githubusercontent.com/gyqls051-arch/ssakssak-chord-analyzer/main/version.json"
)

AUDIO_FILETYPES = [
    ("오디오 파일", "*.mp3 *.wav *.flac *.ogg"),
    ("모든 파일", "*.*"),
]
SUPPORTED_AUDIO_EXTS = (".mp3", ".wav", ".flac", ".ogg")

STATE_SCHEMA_VERSION = 1
MAX_RECENT_ANALYSES = 10
_MAX_STATE_BYTES = 2 * 1024 * 1024
_MAX_RECENT_BYTES = 32 * 1024 * 1024  # 저장할 때도 같은 상한을 지켜 저장한 것은 반드시 다시 읽힌다
_MAX_PATH_CHARS = 32767               # Windows 긴 경로 상한


def save_path_problem(path):
    """내보내기 저장 경로가 설치 폴더·프로그램 설치 폴더·Windows 폴더 안이면 이유 글, 괜찮으면 None."""
    try:
        raw = os.fspath(path)
    except TypeError:
        return "저장 경로가 올바르지 않습니다."
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or len(raw) > _MAX_PATH_CHARS:
        return "저장 경로가 올바르지 않습니다."
    try:
        resolved = pathlib.Path(raw).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return "저장 경로를 확인할 수 없습니다."
    protected = []
    if getattr(sys, "frozen", False):
        try:
            protected.append(pathlib.Path(sys.executable).resolve(strict=False).parent)
        except (OSError, RuntimeError, ValueError):
            return "앱 설치 위치를 확인할 수 없어 저장하지 않았습니다."
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("LOCAL")
    if local:
        protected.append(pathlib.Path(local) / "Programs")
    elif os.name == "nt":
        protected.append(pathlib.Path.home() / "AppData" / "Local" / "Programs")
    win = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
    if win:
        protected.append(pathlib.Path(win))
    for root in protected:
        try:
            root_resolved = root.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            continue
        if resolved == root_resolved or root_resolved in resolved.parents:
            return "앱 설치 폴더나 프로그램 설치 폴더, Windows 폴더에는 저장할 수 없습니다."
    return None
_MAX_INSTANCE_BYTES = 4096            # instance.json (포트·토큰)
_MAX_IPC_BYTES = 1024 * 1024          # 전달 메시지 (긴 경로·여러 파일)
_IPC_CONN_SECONDS = 2.0               # 연결 하나가 쓸 수 있는 전체 시간
_IPC_MAX_CONNS = 16
_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)(?:([+-]-?\d+)([+-]-?\d+))?$")

OFFCUT_URL = "https://www.offcut.dev/"
ALLOWED_OFFCUT_URLS = frozenset({
    "https://www.offcut.dev/",
    "https://www.offcut.dev",
})
OFFCUT_ALT_TEXT = "AD · OFFCUT — 프리미어 프로 AI 컷편집·자막 플러그인 (offcut.dev)"
RELEASES_URL = ssak_update.manual_release_url("ssakssak-chord-analyzer")
_RELEASE_URL_RE = re.compile(
    r"^https://github\.com/gyqls051-arch/ssakssak-chord-analyzer/releases"
    r"(?:/(?:latest|tag/v[0-9]+(?:\.[0-9]+){2}))?$"
)

DONE = object()  # 작업 완료 신호


def warmup_audio_pipeline():
    """백그라운드에서 numba JIT 콜드 컴파일을 미리 치른다.

    PyInstaller exe 에서는 numba 캐시가 없는 첫 실행 때 librosa JIT 컴파일에
    수십 초가 걸려 첫 분석이 매우 느려진다. 창이 뜬 뒤 사용자가 파일을 고르는
    동안 작은 합성 신호로 같은 코드 경로(하모닉 분리·CQT·nn_filter·비트·Viterbi)를
    한 번 실행해 두면 첫 분석 체감 속도가 크게 빨라진다. 캐시가 이미 따뜻하면
    1초 미만으로 끝나고, 실패해도 앱 동작에 영향이 없다.
    """
    try:
        import numpy as np
        sr = analyze.ANALYSIS_SAMPLE_RATE
        t = np.arange(int(sr * 2.0)) / sr
        y = (0.1 * np.sin(2 * np.pi * 261.63 * t)
             + 0.1 * np.sin(2 * np.pi * 329.63 * t)
             + 0.1 * np.sin(2 * np.pi * 392.0 * t)).astype(np.float32)
        rng = np.random.default_rng(0)
        for beat in range(4):
            start = int(beat * 0.5 * sr)
            n = int(0.02 * sr)
            if start + n <= len(y):
                y[start:start + n] += 0.4 * np.hanning(n) * rng.standard_normal(n).astype(np.float32)
        chroma = analyze.extract_enhanced_chroma(y, sr)
        boundaries, _tempo = analyze.compute_beat_frames(y, sr, chroma.shape[1], chroma=chroma)
        seg = analyze.aggregate_chroma(chroma, boundaries)
        names, templates = analyze.build_templates(True)
        analyze.decode_chords(seg, names, templates)
    except Exception:
        pass


def start_pipeline_warmup():
    """분석 파이프라인 예열 스레드를 시작한다."""
    threading.Thread(target=warmup_audio_pipeline, name="pipeline-warmup", daemon=True).start()


# --- 외부 주소 ---

def _has_unsafe_url_chars(url) -> bool:
    return not isinstance(url, str) or "\\" in url or any(c.isspace() or ord(c) < 32 for c in url)


def is_allowed_release_url(url) -> bool:
    """이 앱의 공식 GitHub 릴리스 페이지 주소만 허용한다."""
    if _has_unsafe_url_chars(url):
        return False
    return url == RELEASES_URL or bool(_RELEASE_URL_RE.fullmatch(url))


def newer_release_page(version):
    """확인한 새 버전의 태그에만 연결해 기존 판으로 잘못 안내하지 않는다."""
    if (isinstance(version, str) and re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", version)
            and ssak_update.compare_versions(version, APP_VERSION) > 0):
        return f"{RELEASES_URL.rsplit('/', 1)[0]}/tag/v{version}"
    return None


def is_allowed_url(url) -> bool:
    """앱이 여는 주소는 OFFCUT 공식 사이트, 이 앱의 공식 릴리스 페이지, 문제 보내기 페이지뿐이다."""
    if _has_unsafe_url_chars(url):
        return False
    return (url in ALLOWED_OFFCUT_URLS or is_allowed_release_url(url)
            or url.startswith(report_link.BASE + "#"))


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

LISTEN_TRIAL_EXE_NAME = "싹싹곡분석 들어보기.exe"
LISTEN_TRIAL_CONFIG_NAME = "SsakSsakChordAnalyzer-ListenTrial"


def _is_listen_trial() -> bool:
    """따로 만든 들어보기 시험판 실행 파일인지. 시험판은 설정 폴더와 실행 잠금을 따로 쓴다."""
    if not getattr(sys, "frozen", False):
        return False
    try:
        return os.path.basename(sys.executable).casefold() == LISTEN_TRIAL_EXE_NAME.casefold()
    except (OSError, TypeError, ValueError):
        return False


class SingleInstance:
    """프로세스가 끝나면 OS가 잠금을 풀어 주므로 강제 종료 뒤에도 다시 켤 수 있다."""

    # installer.iss 의 MyAppMutex(Local\ 뒤의 이름)와 같아야 한다(앱 안 업데이트 때 설치 프로그램이 앱이 끝나기를 기다린다).
    # SSAK_CHORD_INSTANCE_NAME 은 시험용: 실제로 쓰는 앱 창을 건드리지 않고 설치·다시 켜기를 시험할 때만 다른 이름을 준다.
    DEFAULT_NAME = "SsakSsakChordAnalyzer.SingleInstance"

    def __init__(self, name: str = ""):
        if name:
            self.name = name
        else:
            default = self.DEFAULT_NAME + ".ListenTrial" if _is_listen_trial() else self.DEFAULT_NAME
            self.name = os.environ.get("SSAK_CHORD_INSTANCE_NAME", "").strip() or default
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


# --- 설정·최근 분석 안전 저장 (원자적 교체 + 손상 복구) ---

def default_config_dir() -> pathlib.Path:
    """앱 설정·최근 분석 저장 폴더. 테스트용 SSAK_CHORD_CONFIG_DIR 환경변수를 우선한다."""
    override = os.environ.get("SSAK_CHORD_CONFIG_DIR", "").strip()
    if override:
        return pathlib.Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = pathlib.Path(base) if base else (pathlib.Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", "").strip()
        root = pathlib.Path(base) if base else (pathlib.Path.home() / ".config")
    return root / (LISTEN_TRIAL_CONFIG_NAME if _is_listen_trial() else "SsakSsakChordAnalyzer")


INSTALLER_APP_ID = "{E5C2A9F1-3B7D-4C8E-9A16-2D7F4B8C1E63}"  # installer.iss 의 MyAppId 와 같은 값(앞의 {{ 는 Inno 표기)


def _is_link_or_reparse(path: pathlib.Path) -> bool:
    try:
        if os.path.islink(path):
            return True
    except OSError:
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                return True
        except OSError:
            return True
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag)


def _check_plain_path(path: pathlib.Path) -> None:
    candidate = path.absolute()
    for component in (candidate, *candidate.parents):
        if _is_link_or_reparse(component):
            raise OSError(f"Refusing to access symlink or reparse point: {component}")


def _create_temp_file(folder: pathlib.Path, prefix: str) -> tuple[int, str]:
    """folder 에 새 임시 파일을 만든다. 만들 수 없는 폴더면 바로 OSError.

    tempfile.mkstemp 는 Windows 에서 쓰기 거부를 이름 충돌로 보고 거의 끝없이 다시 시도해 앱이 멈춘다.
    """
    for _ in range(10):
        name = os.path.join(folder, f"{prefix}{secrets.token_hex(8)}.tmp")
        try:
            return os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), name
        except FileExistsError:
            continue
    raise FileExistsError(f"임시 파일 이름을 정하지 못했습니다: {folder}")


def _check_can_save(folder: pathlib.Path) -> None:
    """folder 에 파일을 만들 수 없으면 OSError. 만든 시험 파일은 바로 지운다."""
    _check_plain_path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = _create_temp_file(folder, ".probe.")
    os.close(fd)
    os.unlink(name)


def _save_update_prefs(save, path: pathlib.Path, *args, **kwargs):
    """ssak_update 의 저장 함수를 부른다. 그 안의 mkstemp 가 멈추지 않게 저장할 수 있는지 먼저 본다."""
    _check_can_save(pathlib.Path(path).parent)
    return save(path, *args, **kwargs)


def _atomic_write_json(path: pathlib.Path, data: object) -> None:
    # ASCII로 적어야 짝 없는 서러게이트가 든 Windows 파일 이름도 저장하고 다시 읽을 수 있다
    _atomic_write_text(path, json.dumps(data, indent=2) + "\n")


def _atomic_write_text(path: pathlib.Path, payload: str) -> None:
    target = pathlib.Path(path)
    _check_plain_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_plain_path(target)
    fd, tmp_name = _create_temp_file(target.parent, f".{target.name}.")
    f = None
    try:
        f = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        with f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        _check_plain_path(target)
        os.replace(tmp_name, target)
    except BaseException:
        if f is None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_plain_json(path: pathlib.Path, max_bytes: int):
    target = pathlib.Path(path)
    _check_plain_path(target)
    st = os.lstat(target)
    if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
        raise ValueError("Invalid state file")
    with target.open("rb") as f:
        fst = os.fstat(f.fileno())
        if not stat.S_ISREG(fst.st_mode) or fst.st_size > max_bytes:
            raise ValueError("Invalid state file")
        raw = f.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("State file oversized")
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except RecursionError:
        raise ValueError("State file nested too deeply") from None


def _format_time(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


def _key_text(result: dict) -> str:
    """화면에 보여 줄 조성. 나란한조와 구분이 안 되면 둘 다 적혀 있다."""
    return result.get("key_label") or result.get("key") or ""


def _format_bpm(tempo_val: float) -> str:
    return "감지 실패" if tempo_val <= 0 else f"{float(tempo_val):.1f}"


def _finite_float(value, default: float = 0.0, *, min_value: float | None = None,
                  max_value: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        num = float(value)
    except (OverflowError, ValueError, TypeError):
        return default
    if not math.isfinite(num):
        return default
    if min_value is not None and num < min_value:
        return default
    if max_value is not None and num > max_value:
        return default
    return num


def _clean_path_str(value) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > _MAX_PATH_CHARS or "\x00" in text:
        return ""
    return text


def _sanitize_geometry(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    w = raw.get("width")
    h = raw.get("height")
    if isinstance(w, bool) or isinstance(h, bool) or not isinstance(w, int) or not isinstance(h, int):
        return None
    if not (400 <= w <= 8000 and 300 <= h <= 5000):
        return None
    out = {"width": w, "height": h, "x": None, "y": None}
    x = raw.get("x")
    y = raw.get("y")
    if not isinstance(x, bool) and not isinstance(y, bool) and isinstance(x, int) and isinstance(y, int):
        if -16000 <= x <= 16000 and -16000 <= y <= 16000:
            out["x"] = x
            out["y"] = y
    return out


def _build_default_report_lines(path: str, key: str, confidence: float,
                                tempo: float, duration: float, segments) -> list[str]:
    lines = [
        "코드 진행 분석 결과 (참고용 근사치)",
        f"파일: {path}",
        f"길이: {_format_time(duration)}   추정 BPM: {_format_bpm(tempo)}",
        f"추정 조성: {key or '알 수 없음'}  (확신도: {chord_names.confidence_label(confidence)})",
        "",
        "코드 진행:",
    ]
    for chord, t0, t1 in segments:
        lines.append(f"[{_format_time(t0)}-{_format_time(t1)}] {chord}")
    lines += [
        "",
        "※ 본 결과는 자동 분석에 의한 참고용 근사치이며, 실제 코드와 다를 수 있습니다.",
    ]
    return lines


def _file_signature(path: str) -> tuple[int, int] | None:
    """원본이 그대로인지 비교할 (크기, 나노초 수정 시각). 파일이 없으면 None."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return (st.st_size, st.st_mtime_ns) if stat.S_ISREG(st.st_mode) else None


def _clean_signature(raw) -> tuple[int, int] | None:
    if (isinstance(raw, (list, tuple)) and len(raw) == 2
            and all(isinstance(n, int) and not isinstance(n, bool) for n in raw)):
        return raw[0], raw[1]
    return None


def _sanitize_recent_entry(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    path = _clean_path_str(raw.get("path"))
    if not path:
        return None
    raw_segments = raw.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments or len(raw_segments) > 20000:
        return None
    segments = []
    for item in raw_segments:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            return None
        chord, t0, t1 = item
        if not isinstance(chord, str) or not chord.strip() or len(chord) > 32:
            return None
        s0 = _finite_float(t0, -1.0, min_value=0.0)
        s1 = _finite_float(t1, -1.0, min_value=0.0)
        if s0 < 0.0 or s1 < s0:
            return None
        segments.append((chord.strip(), s0, s1))
    duration = _finite_float(raw.get("duration"), segments[-1][2], min_value=0.0)
    tempo = _finite_float(raw.get("tempo"), 0.0, min_value=0.0, max_value=1000.0)
    confidence = _finite_float(raw.get("confidence"), 0.0, min_value=0.0, max_value=1.0)
    key = raw.get("key") if isinstance(raw.get("key"), str) else ""
    key = key.strip()[:64]
    key_label = raw.get("key_label") if isinstance(raw.get("key_label"), str) else ""
    key_label = key_label.strip()[:64] or key
    # 예전 버전이 A# Major처럼 샵으로만 적어 둔 결과도 조성에 맞게 고쳐 보여 준다
    key, key_label = chord_names.respell_keys(key), chord_names.respell_keys(key_label)
    segments = [(chord_names.respell_chord(chord, key), t0, t1) for chord, t0, t1 in segments]
    use_sevenths = raw.get("use_sevenths") if isinstance(raw.get("use_sevenths"), bool) else True
    analyzed_at = _finite_float(raw.get("analyzed_at"), 0.0, min_value=0.0)
    raw_lines = raw.get("report_lines")
    if isinstance(raw_lines, list) and raw_lines and all(isinstance(x, str) for x in raw_lines) and len(raw_lines) <= 25000:
        report_lines = chord_names.respell_report([x[:500] for x in raw_lines], key)
    else:
        report_lines = _build_default_report_lines(path, key_label, confidence, tempo, duration, segments)
    return {
        "path": path,
        "signature": _clean_signature(raw.get("signature")),
        "analyzed_at": analyzed_at,
        "use_sevenths": use_sevenths,
        "key": key,
        "key_label": key_label,
        "confidence": confidence,
        "tempo": tempo,
        "duration": duration,
        "segments": segments,
        "report_lines": report_lines,
    }


def _serialize_recent_entry(entry: dict) -> dict:
    return {
        "path": entry["path"],
        "signature": entry.get("signature"),
        "analyzed_at": entry.get("analyzed_at", 0.0),
        "use_sevenths": bool(entry.get("use_sevenths", True)),
        "key": entry.get("key", ""),
        "key_label": _key_text(entry),
        "confidence": float(entry.get("confidence", 0.0)),
        "tempo": float(entry.get("tempo", 0.0)),
        "duration": float(entry.get("duration", 0.0)),
        "segments": [[c, float(t0), float(t1)] for c, t0, t1 in entry.get("segments", ())],
        "report_lines": list(entry.get("report_lines", ())),
    }


def default_app_state() -> dict:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "use_sevenths": True,
        "last_dir": "",
        "window_geometry": None,
        "ep_volume": 70,
    }


def _normalize_app_state(raw) -> dict:
    state = default_app_state()
    if not isinstance(raw, dict):
        return state
    if isinstance(raw.get("use_sevenths"), bool):
        state["use_sevenths"] = raw["use_sevenths"]
    state["last_dir"] = _clean_path_str(raw.get("last_dir"))
    state["window_geometry"] = _sanitize_geometry(raw.get("window_geometry"))
    volume = raw.get("ep_volume")
    if isinstance(volume, (int, float)) and not isinstance(volume, bool) and math.isfinite(volume):
        state["ep_volume"] = max(0, min(100, int(round(volume))))
    return state


def _normalize_recent(raw_recent) -> list[dict]:
    if not isinstance(raw_recent, (list, tuple)):
        return []
    seen = set()
    cleaned = []
    for item in raw_recent:
        entry = _sanitize_recent_entry(item)
        if entry is None:
            continue
        norm = os.path.normcase(os.path.abspath(entry["path"]))
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append(entry)
        if len(cleaned) >= MAX_RECENT_ANALYSES:
            break
    return cleaned


def load_app_state(path: str | os.PathLike[str]) -> dict:
    """저장된 앱 설정을 읽는다. 없거나 손상되면 기본값으로 복구한다."""
    try:
        raw = _read_plain_json(pathlib.Path(path), _MAX_STATE_BYTES)
        return _normalize_app_state(raw)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, UnicodeDecodeError):
        return default_app_state()


def save_app_state(path: str | os.PathLike[str], state: dict) -> dict:
    """앱 설정을 원자적으로 저장한다."""
    normalized = _normalize_app_state(state)
    payload = {
        "schema_version": STATE_SCHEMA_VERSION,
        "use_sevenths": normalized["use_sevenths"],
        "last_dir": normalized["last_dir"],
        "window_geometry": normalized["window_geometry"],
        "ep_volume": normalized["ep_volume"],
    }
    _atomic_write_json(pathlib.Path(path), payload)
    return normalized


def load_recent_analyses(path: str | os.PathLike[str]) -> list[dict]:
    """최근 분석 목록을 읽는다. 설정과 다른 파일이라 손상돼도 설정에는 영향이 없다."""
    try:
        raw = _read_plain_json(pathlib.Path(path), _MAX_RECENT_BYTES)
        return _normalize_recent(raw.get("recent_analyses") if isinstance(raw, dict) else None)
    except (OSError, ValueError, TypeError, OverflowError):
        return []


def save_recent_analyses(path: str | os.PathLike[str], entries) -> list[dict]:
    """최근 분석 목록을 원자적으로 저장하고, 실제로 저장한 항목을 돌려준다.

    읽기 상한을 넘으면 오래된 항목부터 뺀다.
    """
    head = f'{{"schema_version": {STATE_SCHEMA_VERSION}, "recent_analyses": [\n'
    tail = "\n]}\n"
    kept, chunks = [], []
    size = len(head) + len(tail)
    for entry in _normalize_recent(entries):
        chunk = json.dumps(_serialize_recent_entry(entry), separators=(",", ":"))
        entry_size = len(chunk) + 2
        if len(head) + len(tail) + entry_size > _MAX_RECENT_BYTES:
            continue
        if size + entry_size > _MAX_RECENT_BYTES:
            break
        size += entry_size
        kept.append(entry)
        chunks.append(chunk)
    _atomic_write_text(pathlib.Path(path), head + ",\n".join(chunks) + tail)
    return kept


class _RecentSaveWorker:
    """최근 분석 목록의 디스크 쓰기를 순서대로 백그라운드에서 수행한다."""

    def __init__(self, path, on_done):
        self.path = path
        self.on_done = on_done
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def submit(self, generation: int, entries, **info) -> dict:
        token = {
            "done": threading.Event(),
            "entries": list(entries),
            "kept": None,
            "error": None,
            "ui_applied": False,
            **info,
        }
        self._queue.put((generation, token))
        return token

    def _loop(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            generation, token = item
            try:
                token["kept"] = save_recent_analyses(self.path, token["entries"])
            except Exception as exc:  # 어떤 이유든 결과를 알려야 화면과 종료가 기다리지 않는다
                token["error"] = exc
            token["done"].set()
            try:
                self.on_done(generation, token)
            except Exception:
                pass

    def close(self, timeout: float = 5.0):
        """남은 저장을 마치고 끝낸다."""
        self._queue.put(None)
        self._thread.join(timeout)


def build_recent_entry(path: str, result: dict, use_sevenths: bool,
                       signature: tuple[int, int] | None = None) -> dict | None:
    """완료된 분석 결과 dict를 최근 분석 저장 항목으로 변환한다. signature는 분석을 시작할 때의 원본 상태."""
    segments = result.get("segments")
    if not segments:
        return None
    raw = {
        "path": path,
        "signature": signature,
        "analyzed_at": time.time(),
        "use_sevenths": bool(use_sevenths),
        "key": result.get("key", ""),
        "key_label": _key_text(result),
        "confidence": result.get("confidence", 0.0),
        "tempo": result.get("tempo", 0.0),
        "duration": result.get("duration", 0.0),
        "segments": list(segments),
        "report_lines": list(result.get("report_lines") or ()),
    }
    return _sanitize_recent_entry(raw)


def format_result_text(entry: dict, note: str = "") -> str:
    """저장된 분석 항목을 결과 창에 표시할 텍스트로 포맷한다."""
    segments = entry.get("segments") or []
    duration = float(entry.get("duration", 0.0))
    tempo = float(entry.get("tempo", 0.0))
    key = _key_text(entry) or "알 수 없음"
    confidence = float(entry.get("confidence", 0.0))
    path = entry.get("path") or ""
    lines = []
    if note:
        lines.append(note)
        lines.append("")
    lines += [
        "=" * 60,
        "코드 진행 분석 결과 (참고용 근사치입니다)",
        "=" * 60,
        f"파일: {path}",
        f"길이: {_format_time(duration)}   추정 BPM: {_format_bpm(tempo)}",
        f"추정 조성: {key}  (확신도: {chord_names.confidence_label(confidence)})",
        "-" * 60,
        "  ".join(f"[{_format_time(t0)}-{_format_time(t1)}] {chord}" for chord, t0, t1 in segments),
        "-" * 60,
    ]
    for ln in entry.get("report_lines") or ():
        if ln.startswith("감지된 흔한 코드 패턴:"):
            lines.append(ln)
            break
    lines += [
        "",
        "※ 본 결과는 자동 분석에 의한 참고용 근사치이며, 실제 코드와 다를 수 있습니다.",
        "",
    ]
    return "\n".join(lines)


# --- 단일 인스턴스 간 파일 전달 (로컬 IPC) ---

class _InstanceServer:
    """이미 실행 중인 창이 두 번째 실행의 파일 경로·활성화 요청을 받는다."""

    def __init__(self, ipc_path: pathlib.Path, on_message):
        self.ipc_path = pathlib.Path(ipc_path)
        self._on_message = on_message
        self.token = secrets.token_hex(32)
        self._stop = threading.Event()
        self._sock = None
        self._thread = None
        self.port = 0

    def start(self) -> bool:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen(5)
            sock.settimeout(0.4)
            self._sock = sock
            self.port = sock.getsockname()[1]
            _atomic_write_json(self.ipc_path, {
                "port": self.port,
                "token": self.token,
                "pid": os.getpid(),
            })
        except OSError:
            self.close()
            return False
        self._thread = threading.Thread(target=self._serve, args=(sock,), name="ssak-chord-ipc", daemon=True)
        self._thread.start()
        return True

    def _serve(self, sock):
        slots = threading.BoundedSemaphore(_IPC_MAX_CONNS)

        def handle(conn):
            try:
                with conn:
                    self._handle(conn)
            except Exception:  # 잘못된 연결 하나가 다른 연결의 전달을 막지 않게 한다
                pass
            finally:
                slots.release()

        while not self._stop.is_set():
            if not slots.acquire(timeout=0.4):
                continue
            try:
                conn, _addr = sock.accept()
            except OSError as exc:
                slots.release()
                if not isinstance(exc, socket.timeout):
                    self._stop.wait(0.1)  # 연결 하나가 끊긴 것뿐이면 계속 받는다
                continue
            try:
                threading.Thread(target=handle, args=(conn,), name="ssak-chord-ipc-conn", daemon=True).start()
            except RuntimeError:
                conn.close()
                slots.release()

    def _handle(self, conn):
        deadline = time.monotonic() + _IPC_CONN_SECONDS

        def limit_wait():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("IPC deadline exceeded")
            conn.settimeout(remaining)

        data = bytearray()
        while b"\n" not in data:
            if len(data) >= _MAX_IPC_BYTES:
                return
            limit_wait()
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
        msg = json.loads(bytes(data).split(b"\n", 1)[0].decode("utf-8"))
        tok = msg.get("token") if isinstance(msg, dict) else None
        if not isinstance(tok, str) or not secrets.compare_digest(
                tok.encode("utf-8", "surrogatepass"), self.token.encode("ascii")):
            return
        self._on_message(msg)
        limit_wait()
        conn.sendall(b'{"ok":true}\n')

    def close(self):
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        try:
            current = _read_plain_json(self.ipc_path, _MAX_INSTANCE_BYTES)
            if isinstance(current, dict) and current.get("token") == self.token:
                self.ipc_path.unlink(missing_ok=True)
        except (OSError, ValueError, UnicodeDecodeError):
            pass


def send_to_running_instance(config_dir: str | os.PathLike[str],
                             file_paths=(),
                             timeout: float = _IPC_CONN_SECONDS + 1.0) -> bool:
    """실행 중인 첫 번째 인스턴스에 파일 경로 또는 창 활성화 요청을 전달한다."""
    ipc_path = pathlib.Path(config_dir) / "instance.json"
    try:
        info = _read_plain_json(ipc_path, _MAX_INSTANCE_BYTES)
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    if not isinstance(info, dict):
        return False
    port = info.get("port")
    token = info.get("token")
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        return False
    if not isinstance(token, str) or not token:
        return False
    payload = {
        "token": token,
        "action": "open" if file_paths else "focus",
        "paths": [os.path.abspath(p) for p in file_paths],
    }
    try:
        data = (json.dumps(payload) + "\n").encode("ascii")
        if len(data) > _MAX_IPC_BYTES:
            return False
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as conn:
            conn.settimeout(timeout)
            conn.sendall(data)
            resp = conn.recv(256)
        reply = json.loads(resp.decode("utf-8").strip())
        return isinstance(reply, dict) and reply.get("ok") is True
    except (OSError, ValueError, RecursionError):
        return False


# --- Windows 창 파일 끌어다 놓기 (WM_DROPFILES, 외부 패키지 불필요) ---

class _Win32DropTarget:
    """tkinter 최상위 창에 Win32 DragAcceptFiles / WM_DROPFILES 를 연결한다.

    주의: _wndproc 은 Tcl/Tk 의 DispatchMessageW 안에서 호출되므로
    내부에서 root.after() 등 Tcl/Tk API 를 직접 부르면 CPython 3.13 에서
    PyEval_RestoreThread(GIL 상태 불일치) 치명적 오류(0xC0000409)가 난다.
    따라서 _wndproc 은 순수 파이썬 큐에 경로만 넣고, 메인 루프 타이머가 꺼내 처리한다.
    """

    WM_DROPFILES = 0x0233
    WM_COPYGLOBALDATA = 0x0049
    GWLP_WNDPROC = -4
    GA_ROOT = 2
    MSGFLT_ALLOW = 1
    POLL_MS = 25

    def __init__(self, root: tk.Tk, on_drop):
        self._root = root
        self._on_drop = on_drop
        self._hwnd = None
        self._orig_proc = None
        self._cb = None
        self._user32 = None
        self._shell32 = None
        self._set_wndproc = None
        self._pending: collections.deque[list[str]] = collections.deque()
        self._poll_id = None
        self._installed = False

    def _enqueue_drop(self, dropped: list[str]) -> None:
        if dropped:
            self._pending.append(list(dropped))

    def _poll_pending(self) -> None:
        self._poll_id = None
        if not self._installed:
            return
        while self._pending:
            paths = self._pending.popleft()
            try:
                self._on_drop(paths)
            except Exception:
                pass
        if self._installed:
            try:
                self._poll_id = self._root.after(self.POLL_MS, self._poll_pending)
            except tk.TclError:
                self._installed = False

    def install(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            import ctypes.wintypes as wt

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)

            LRESULT = ctypes.c_ssize_t
            WPARAM = ctypes.c_size_t
            LPARAM = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)

            user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
            user32.GetAncestor.restype = wt.HWND
            set_fn = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
            set_fn.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
            set_fn.restype = ctypes.c_void_p
            user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wt.HWND, wt.UINT, WPARAM, LPARAM]
            user32.CallWindowProcW.restype = LRESULT
            shell32.DragAcceptFiles.argtypes = [wt.HWND, wt.BOOL]
            shell32.DragAcceptFiles.restype = None
            shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wt.UINT, wt.LPWSTR, wt.UINT]
            shell32.DragQueryFileW.restype = wt.UINT
            shell32.DragFinish.argtypes = [ctypes.c_void_p]
            shell32.DragFinish.restype = None

            self._root.update_idletasks()
            child_hwnd = int(self._root.winfo_id())
            hwnd = user32.GetAncestor(child_hwnd, self.GA_ROOT) or child_hwnd
            if not hwnd:
                return False

            # 권한 필터(UIPI) 허용 시도 (실패해도 일반 드롭에는 영향 없음)
            try:
                user32.ChangeWindowMessageFilterEx.argtypes = [
                    wt.HWND, wt.UINT, wt.DWORD, ctypes.c_void_p,
                ]
                user32.ChangeWindowMessageFilterEx.restype = wt.BOOL
                user32.ChangeWindowMessageFilterEx(hwnd, self.WM_DROPFILES, self.MSGFLT_ALLOW, None)
                user32.ChangeWindowMessageFilterEx(hwnd, self.WM_COPYGLOBALDATA, self.MSGFLT_ALLOW, None)
            except (AttributeError, OSError):
                pass

            def _wndproc(h, msg, wp, lp):
                if msg == self.WM_DROPFILES:
                    hdrop = ctypes.c_void_p(wp)
                    dropped = []
                    try:
                        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                        for i in range(count):
                            length = shell32.DragQueryFileW(hdrop, i, None, 0)
                            if length > 0:
                                buf = ctypes.create_unicode_buffer(length + 1)
                                shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                                dropped.append(buf.value)
                    finally:
                        shell32.DragFinish(hdrop)
                    if dropped:
                        self._enqueue_drop(dropped)
                    return 0
                if self._orig_proc:
                    return user32.CallWindowProcW(self._orig_proc, h, msg, wp, lp)
                return 0

            cb = WNDPROC(_wndproc)
            shell32.DragAcceptFiles(hwnd, True)
            orig = set_fn(hwnd, self.GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
            if not orig:
                shell32.DragAcceptFiles(hwnd, False)
                return False

            self._hwnd = hwnd
            self._orig_proc = orig
            self._cb = cb
            self._user32 = user32
            self._shell32 = shell32
            self._set_wndproc = set_fn
            self._installed = True
            self._poll_id = self._root.after(self.POLL_MS, self._poll_pending)
            return True
        except Exception:
            return False

    def uninstall(self):
        self._installed = False
        poll_id = self._poll_id
        self._poll_id = None
        if poll_id is not None:
            try:
                self._root.after_cancel(poll_id)
            except (tk.TclError, Exception):
                pass
        self._pending.clear()
        hwnd, orig = self._hwnd, self._orig_proc
        self._hwnd = None
        self._orig_proc = None
        if hwnd and orig and self._set_wndproc is not None:
            try:
                self._set_wndproc(hwnd, self.GWLP_WNDPROC, orig)
            except Exception:
                pass
        if hwnd and self._shell32 is not None:
            try:
                self._shell32.DragAcceptFiles(hwnd, False)
            except Exception:
                pass
        self._cb = None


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
    if "no locator available" in raw or "No space left" in raw or "Errno 28" in raw:
        return ("음원 파일이 아니라 이 PC의 임시 저장 폴더를 쓸 수 없어 분석을 시작하지 못했습니다.",
                "C 드라이브의 남은 공간과 임시 폴더(TEMP)의 쓰기 권한을 확인한 뒤 앱을 다시 실행해 주세요.")
    if "찾을 수 없습니다" in raw:
        return ("파일이 옮겨졌거나 이름이 바뀌었거나, USB·네트워크 드라이브 연결이 끊겼을 수 있습니다.",
                "파일 위치를 확인한 뒤 다시 선택해 주세요.")
    if "지원하지 않는 포맷" in raw:
        if ".m4a" in raw.lower():
            return ("m4a(AAC) 형식은 배포 파일에 디코더가 포함되어 있지 않아 직접 읽을 수 없습니다.",
                    "mp3, wav, flac, ogg 중 하나로 변환한 뒤 다시 선택해 주세요.")
        return ("이 앱이 읽을 수 없는 파일 형식입니다.",
                "mp3, wav, flac, ogg 중 하나로 변환한 뒤 다시 선택해 주세요.")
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


def _short_path(path: str) -> str:
    """파일 이름과 바로 위 폴더 이름만 남긴다. 전체 경로는 마우스를 올리면 보여 준다."""
    clean = os.path.normpath(path) if path else ""
    if not clean:
        return ""
    parent, name = os.path.split(clean)
    folder = os.path.basename(parent) if parent else ""
    return f"{folder}/{name}" if folder else name


def _short_path_label(path: str, font, width: int, gap: int) -> str:
    """폴더 이름만 줄이고 파일 이름은 남긴다. 자리가 없으면 파일 이름만 줄인다."""
    short = _short_path(path)
    folder, sep, name = short.rpartition("/")
    if not folder:
        return ui_kit.elide(name, font, width, middle=True)
    rest = sep + name
    room = width - font.measure(rest)
    if room >= gap:
        return ui_kit.elide(folder, font, room, middle=True) + rest
    return ui_kit.elide(name, font, width, middle=True)


def _fit_aspect_size(src_w: int, src_h: int, max_w: int, max_h: int) -> tuple[int, int]:
    """원본 비율을 유지하면서 max_w x max_h 안에 맞추는 크기를 계산한다."""
    if src_w <= 0 or src_h <= 0:
        return max(1, max_w), max(1, max_h)
    scale = min(max(1, max_w) / src_w, max(1, max_h) / src_h, 1.0)
    return max(1, round(src_w * scale)), max(1, round(src_h * scale))


def _render_banner_photo(master, path, max_w: int, max_h: int):
    """앱에 든 배너 그림을 원본 비율 그대로 줄이고 모서리만 둥글린다. 그림을 읽을 수 없으면 None."""
    try:
        with Image.open(path) as im:
            tw, th = _fit_aspect_size(im.width, im.height, max_w, max_h)
            resized = im.convert("RGB").resize((tw, th), Image.LANCZOS)
        mask = Image.new("L", (tw * 4, th * 4))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, tw * 4 - 1, th * 4 - 1), th // 7 * 4, fill=255)
        resized.putalpha(mask.resize((tw, th), Image.LANCZOS))
        buf = io.BytesIO()
        resized.save(buf, format="PNG")
        return tk.PhotoImage(master=master, data=buf.getvalue())
    except (tk.TclError, OSError):
        return None


def _estimate_lines(text: str, width: int = 48) -> int:
    return sum(max(1, (len(line) + width - 1) // width) for line in text.splitlines()) or 1


class App:
    MAX_DIALOG_BODY_LINES = 12
    SCROLL_BODY_THRESHOLD = 8
    INSTALL_LABEL = "업데이트하고 다시 시작"

    _recent = ()             # 최근 분석 항목 (recent.json)
    _analyzing_signature = None
    _pending_update = None
    _killswitch = None       # 이번 실행에서 받은 사용 중지 안내
    _last_recent_save = None  # 마지막으로 맡긴 최근 분석 저장 (종료·업데이트할 때 끝났는지 본다)
    _quit_deadline = None    # 저장이 끝나길 기다리는 종료의 기한
    kit = None               # 화면 부품. 화면 없이 판단만 시험할 때는 None
    _window_size = (960, 700)

    def __init__(self, root: tk.Tk, config_dir: str | os.PathLike[str] | None = None,
                 *, start_ipc: bool = True, enable_drop: bool = True,
                 startup_files=(), enable_warmup: bool = True):
        self.root = root
        self._config_dir = pathlib.Path(config_dir) if config_dir is not None else default_config_dir()
        self._state_path = self._config_dir / "state.json"
        self._recent_path = self._config_dir / "recent.json"
        self._update_prefs_path = self._config_dir / "update_prefs.json"
        self._ipc_path = self._config_dir / "instance.json"
        self._state = load_app_state(self._state_path)
        self._recent = load_recent_analyses(self._recent_path)
        self._update_prefs = ssak_update.load_alert_prefs(self._update_prefs_path)

        self.q = queue.Queue()
        self.running = False
        self.exporting = False
        self.last_input = None
        self.result_input = None
        self.last_saved = None
        self.result = {}  # 현재 표시 중인 분석 결과 (segments)
        self._worker_result = None
        self._analyzing_input = None
        self._analyzing_sevenths = True
        self._backup_result = None
        self._rendered_result_text = ""
        self._result_id = 0
        self._active_dialog = None
        self._dialog_queue = collections.deque()
        self._cancel = threading.Event()
        self._closed = False
        self._player = None
        self._listen_after_id = None
        self._drop_target = None
        self._ipc_server = None
        self._last_update_info = None
        self._poll_after_id = None
        self._recent_save_worker = None
        self._recent_save_generation = 0

        root.title(ui_kit.APP_NAME)
        if not getattr(root, "_brand_icon", None):
            ui_kit.set_window_icon(root)
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self.kit = ui_kit.setup(root, self.scale)
        root.configure(bg=self.kit.theme.bg)
        root.minsize(self.px(640), self.px(420))
        self._apply_saved_geometry()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build_banner()
        self._build_main()
        self._build_settings()
        # Tab 은 쌓인 순서로 움직인다. 눈에 보이는 순서(위에서 아래, 왼쪽에서 오른쪽, 광고는 끝)로 다시 쌓는다
        for widget in (self.sevenths_check, self.analyze_btn, self.cancel_btn, self.listen_btn, self.listen_volume,
                       self.folder_btn, self.doc_btn, self.image_btn, self.midi_btn, self.footer, self.adbar):
            tk.Misc.tkraise(widget)
        root.bind("<Configure>", self._on_window_resize)
        root.bind("<Escape>", lambda _e: self.close_settings())
        ui_kit.tint_title_bar(root, self.kit.theme, self.kit.theme.band)
        self._fit_window()

        self._update_results = queue.Queue()
        self._ui_calls = queue.Queue()  # 일하는 스레드가 화면 스레드에서 부를 함수(앱 안 업데이트). tkinter 는 다른 스레드에서 after() 를 부르면 안 된다
        self._update_installing = False
        self._update_requested = False  # 사용자가 직접 눌렀을 때만 "최신/연결 실패"를 알린다
        self._pending_update = None     # 작업 중에 온 안내는 끝난 뒤에 보여 준다
        # 앱 안 업데이트: 설치판 + 공개키가 있을 때만 켜진다(update_controller.py). 아니면 지금처럼 공식 릴리스 페이지만 연다.
        self._update = UpdateController(
            APP_VERSION, self._config_dir / "updates" / "publisher", self._ui_calls.put,
            busy_reason=self._update_busy_reason)
        self._update.listener = self._on_update_flow_state
        self._update.precheck = self._save_for_update
        self._update_target = ""  # 지금 받고 있거나 설치하려는 버전
        self._announce_update_outcome()
        self._start_update_check(manual=False)

        self._refresh_recent_combo()

        if self._recent:
            self.load_recent_analysis(0)
        self.refresh_buttons()
        # 탐색기에서 exe 아이콘 위에 파일을 끌어다 놓고 실행한 경우: 창이 뜬 뒤 선택만 해 둔다
        if startup_files:
            auto_analyze = os.environ.get("SSAK_CHORD_AUTO_ANALYZE", "").strip() == "1"

            def open_startup():
                self.handle_dropped_files(startup_files)
                if auto_analyze and self.last_input and not self.busy:
                    self.on_analyze()

            self.q.put(open_startup)

        if enable_drop:
            self._drop_target = _Win32DropTarget(root, self.handle_dropped_files)
            self._drop_target.install()

        try:
            _check_can_save(self._config_dir)
        except OSError:
            self.q.put(self._warn_settings_not_saved)

        if start_ipc:
            self._ipc_server = _InstanceServer(self._ipc_path, self._on_ipc_message)
            self._ipc_server.start()

        self._poll_after_id = root.after(100, self.poll_queue)

        if enable_warmup:
            start_pipeline_warmup()

    # --- 화면 만들기 ---

    def _button(self, parent, text, command, style="Line.TButton", icon="", **options):
        """Enter 로도 눌리는 단추. 자리에 따라 바탕이 다르므로 제목 자리에서는 style 앞에 Band. 를 붙인다."""
        if icon:
            options.update(image=self._button_icon(icon, style), compound="left")
        btn = ttk.Button(parent, text=text, command=command, style=style, **options)
        btn.bind("<Return>", lambda e: e.widget.invoke())
        return btn

    def _button_icon(self, icon, style):
        theme = self.kit.theme
        return self.kit.button_icon(icon, theme.point_ink if "Primary" in style else theme.ink)

    def _build_banner(self):
        """창이 작아도 잘리지 않게 맨 먼저 아래에 붙인다. 그림은 앱에 들어 있어 인터넷이 없어도 보인다."""
        self._ad_banner_path = ui_kit.resource_path("assets", "brand", "banner.png")
        self._ad_banner_photo = None
        self._ad_banner_last = None
        self._ad_max_h = self.px(60)
        self.adbar = ttk.Frame(self.root, style="Band.TFrame", cursor="hand2")
        self.adbar.pack(fill="x", side="bottom")
        row = ttk.Frame(self.adbar, style="Band.TFrame")
        row.pack(pady=self.px(6))
        self.ad_badge = ttk.Label(row, text="AD", style="Badge.Band.TLabel")
        self.ad_badge.pack(side="left", padx=(self.px(8), self.px(8)))
        t = self.kit.theme
        self.ad_banner_label = tk.Label(row, text=OFFCUT_ALT_TEXT, bg=t.band, fg=t.ink, font=self.kit.strong, bd=0,
                                        takefocus=1, highlightthickness=self.px(2), highlightbackground=t.band,
                                        highlightcolor=t.point_strong)
        self.ad_banner_label.pack(side="left", padx=(0, self.px(24)))
        for widget in (self.adbar, row, self.ad_badge, self.ad_banner_label):
            widget.bind("<Button-1>", lambda _e: self.visit(OFFCUT_URL))
        for key in ("<Return>", "<space>"):
            self.ad_banner_label.bind(key, lambda _e: self.visit(OFFCUT_URL))
        self._update_ad_banner_image(self.px(960))
        self.adbar.bind("<Configure>", self._on_adbar_configure)

    def _build_main(self):
        px, kit = self.px, self.kit
        self.main = ttk.Frame(self.root)
        self.main.pack(fill="both", expand=True)

        # 제목 자리: 왼쪽은 곡 이름과 조성, 오른쪽은 파일 열기와 최근 분석
        self.header = ttk.Frame(self.main, style="Band.TFrame")
        self.header.pack(fill="x")
        self.disc_label = ttk.Label(self.header, style="Art.Band.TLabel")
        right = ttk.Frame(self.header, style="Band.TFrame")
        right.pack(side="right", anchor="n", padx=(px(12), px(24)), pady=px(12))
        self.header_left = ttk.Frame(self.header, style="Band.TFrame")
        self.header_left.pack(side="left", fill="both", expand=True, padx=(px(28), 0), pady=(px(14), px(12)))

        self.header_left.bind("<Configure>", lambda _e: self._refresh_header())

        self.title_label = ttk.Label(self.header_left, style="Title.Band.TLabel")
        self.title_label.pack(anchor="w")
        self.info_row = ttk.Frame(self.header_left, style="Band.TFrame")
        self.info_row.pack(anchor="w", pady=(px(6), 0))
        self.key_label = ttk.Label(self.info_row, style="Chip.TLabel")
        self.meta_label = ttk.Label(self.info_row, style="Meta.Band.TLabel")
        self.meta_label.pack(side="left")
        self.path_label = ttk.Label(self.header_left, style="Path.Band.TLabel")
        self._full_path = ""
        self._path_tooltip = ui_kit.Tooltip(self.path_label, lambda: self._full_path, kit)

        buttons = ttk.Frame(right, style="Band.TFrame")
        buttons.pack(anchor="e")
        self.open_btn = self._button(buttons, "음원 열기", self.pick_file, "Band.Primary.TButton", "folder")
        self.open_btn.pack(side="left")
        self.settings_btn = self._button(buttons, "설정", self.open_settings, "Band.Bare.TButton", "gear")
        self.settings_btn.pack(side="left", padx=(px(4), 0))

        recent_row = ttk.Frame(right, style="Band.TFrame")
        recent_row.pack(anchor="e", pady=(px(4), 0))
        self.recent_var = tk.StringVar(value="")
        self.recent_combo = ttk.Combobox(recent_row, textvariable=self.recent_var, state="readonly", font=kit.small,
                                         width=26, height=MAX_RECENT_ANALYSES)
        self.recent_combo.pack(side="left")
        self.recent_combo.bind("<<ComboboxSelected>>", self._on_recent_selected)
        self.clear_recent_btn = self._button(recent_row, "비우기", self.confirm_clear_recent, "Band.Bare.TButton",
                                             "bin", state="disabled")
        self.clear_recent_btn.pack(side="left")

        # 아래 줄: 지금 상태와 저장. 창이 작아도 잘리지 않게 본문보다 먼저 배치한다
        self.footer = footer = ttk.Frame(self.main)
        footer.pack(fill="x", side="bottom", padx=(px(28), px(24)), pady=(px(6), px(8)))
        self.midi_btn = self._button(footer, "MIDI", self.export_midi, "Soft.TButton", "music", state="disabled")
        self.midi_btn.pack(side="right")
        self.image_btn = self._button(footer, "이미지", self.export_image, "Soft.TButton", "pic", state="disabled")
        self.image_btn.pack(side="right", padx=px(2))
        self.doc_btn = self._button(footer, "문서", self.export_doc, "Soft.TButton", "doc", state="disabled")
        self.doc_btn.pack(side="right")
        self.save_caption = ttk.Label(footer, text="저장", style="Strong.TLabel")
        self.folder_btn = self._button(footer, "폴더 열기", self.open_saved_folder, "Bare.TButton", "folder")
        self.status_var = tk.StringVar(value="대기 중")
        self.status_label = ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel", justify="left")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.status_label.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(px(80), e.width)))
        self.status_var.trace_add("write", lambda *_: self._color_status())

        # 본문 제목 줄
        self.tools = ttk.Frame(self.main)
        self.tools.pack(fill="x", padx=(px(28), px(24)), pady=(px(12), px(4)))
        ttk.Label(self.tools, text="코드 진행", style="H2.TLabel").pack(side="left")
        self.view_btn = self._button(self.tools, "글로 보기", self.toggle_view, "Bare.TButton", "list")
        self.analyze_btn = self._button(self.tools, "분석 시작", self.on_analyze, icon="cards", state="disabled")
        self.analyze_btn.pack(side="right")
        self.cancel_btn = self._button(self.tools, "분석 중단", self.cancel_analysis, icon="stop", state="disabled")
        self.listen_btn = self._button(self.tools, "코드 듣기", self.toggle_listen, "Soft.TButton", "play",
                                       state="disabled")
        self.sevenths_var = tk.BooleanVar(value=bool(self._state.get("use_sevenths", True)))
        self.sevenths_check = ttk.Checkbutton(self.tools, text="7th 코드 인식", variable=self.sevenths_var,
                                              command=self.on_toggle_sevenths)
        self.sevenths_check.pack(side="right", padx=(0, px(14)))

        # 결과 화면의 작은 소리 조절 줄
        self.listen_bar = ttk.Frame(self.main)
        ttk.Label(self.listen_bar, text="소리", style="Muted.TLabel").pack(side="left", padx=(0, px(2)))
        self.listen_volume = ui_kit.VolumeScale(self.listen_bar, self.kit,
                                                value=self._state.get("ep_volume", 70),
                                                command=self.on_listen_volume)
        self.listen_volume.pack(side="left")
        self.listen_hint = ttk.Label(self.listen_bar, text="카드를 누르면 그 코드부터 들어요", style="Muted.TLabel")
        self.listen_hint.pack(side="left", padx=(px(12), 0))

        # 보여 주는 곡과 고른 파일이 다를 때만 나오는 줄, 분석 중에만 나오는 진행 막대
        self.result_banner_var = tk.StringVar(value="표시 중인 분석 결과 없음")
        self.result_banner = ttk.Label(self.main, textvariable=self.result_banner_var, style="Notice.TLabel")
        self.result_banner.bind("<Configure>", lambda e: self.result_banner.configure(wraplength=e.width - px(28)))
        self.progress = ttk.Progressbar(self.main, mode="determinate", maximum=100)

        # 본문: 안내, 코드 칸, 글이 한자리에 겹쳐 있고 하나만 앞에 나온다
        self.body = ttk.Frame(self.main)
        self.body.pack(fill="both", expand=True, padx=(px(24), px(16)), pady=(px(4), 0))
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)
        self.text = ScrolledText(self.body, wrap="word", width=1, height=1, state="disabled", padx=px(4), pady=px(4))
        self.text.grid(row=0, column=0, sticky="nswe")
        self.cards = ui_kit.ChordCards(self.body, kit)
        self.cards.on_card_click = self.on_card_clicked
        self.cards.grid(row=0, column=0, sticky="nswe")
        self.guide = ttk.Frame(self.body)
        self.guide.grid(row=0, column=0, sticky="nswe")
        box = ttk.Frame(self.guide)
        box.place(relx=0.5, rely=0.46, anchor="center")
        self.guide_title = ttk.Label(box, style="H1.TLabel")
        self.guide_title.pack()
        self.guide_text = ttk.Label(box, justify="center", anchor="center")
        self.guide_text.pack(pady=(px(6), 0))
        self.guide_cta = self._button(box, "음원 열기", self.pick_file, "Primary.TButton", "folder", takefocus=0)
        self.guide_steps = ttk.Label(box, text="1  열기   →   2  분석   →   3  저장", style="Muted.TLabel")
        self.guide_note = ttk.Label(box, style="Muted.TLabel", justify="center", anchor="center")
        self._show_as_text = False

    def _build_settings(self):
        px = self.px
        self.settings_page = ttk.Frame(self.root)
        top = ttk.Frame(self.settings_page)
        top.pack(fill="x", pady=(px(20), px(16)))
        ttk.Label(top, text="설정", style="H1.TLabel").pack(side="left")
        self.settings_close_btn = self._button(top, "돌아가기", self.close_settings, "Line.TButton", "back")
        self.settings_close_btn.pack(side="right")
        self.report_btn = self._button(top, "문제 보내기", self.send_report, "Line.TButton")
        self.report_btn.pack(side="right", padx=(0, px(4)))

        ttk.Label(self.settings_page, text="업데이트", style="H2.TLabel").pack(anchor="w", pady=(0, px(8)))
        self.auto_update_var = tk.BooleanVar(value=bool(self._update_prefs.auto_check_enabled))
        self.auto_update_check = ttk.Checkbutton(self.settings_page, text="시작 시 업데이트 확인",
                                                 variable=self.auto_update_var, command=self.on_toggle_auto_update)
        self.auto_update_check.pack(fill="x")
        ttk.Label(self.settings_page, text="꺼도 안전 확인을 위해 한 번 접속합니다", style="Muted.TLabel").pack(anchor="w")
        tk.Frame(self.settings_page, height=1, bg=self.kit.theme.line).pack(fill="x", pady=px(12))
        row = ttk.Frame(self.settings_page)
        row.pack(fill="x")
        ttk.Label(row, text=f"지금 버전 {APP_VERSION}", style="Strong.TLabel").pack(side="left")
        self.update_btn = self._button(row, "업데이트 확인", self.check_updates, "Line.TButton", "retry")
        self.update_btn.pack(side="right")
        self.clear_suppression_btn = self._button(row, "알림 숨김 해제", self.clear_update_suppression, "Bare.TButton")
        self._refresh_update_suppression_ui()
        self.settings_status = ttk.Label(self.settings_page, textvariable=self.status_var, style="Muted.TLabel")
        self.settings_status.pack(anchor="w", pady=(px(16), 0))
        self.storage_warning = ttk.Label(self.settings_page, style="Danger.TLabel", justify="left")

    def open_settings(self):
        self.main.pack_forget()
        self.settings_page.pack(fill="both", expand=True)
        self.settings_close_btn.focus_set()

    def close_settings(self):
        if self.kit is not None and self.settings_page.winfo_manager():
            self.settings_page.pack_forget()
            self.main.pack(fill="both", expand=True)
            self.settings_btn.focus_set()

    # --- 창 크기와 상태에 맞추기 ---

    def _on_window_resize(self, event):
        if event.widget is self.root and (event.width, event.height) != self._window_size:
            self._window_size = (event.width, event.height)
            self._fit_window()

    def _fit_window(self):
        """작은 창에서는 그림, 파일 위치, 배너 순서로 자리를 줄여 코드 칸을 남긴다."""
        px, (width, height) = self.px, self._window_size
        roomy = height >= px(600)
        self.title_label.configure(style="Title.Band.TLabel" if roomy else "H1.Band.TLabel")
        if roomy:
            self.path_label.pack(anchor="w", pady=(px(8), 0))
        else:
            self.path_label.pack_forget()
        combo_width = 34 if width >= px(760) else 16
        if self.recent_combo.cget("width") != combo_width:
            self.recent_combo.configure(width=combo_width)
            self._refresh_recent_combo()
        if roomy and width >= px(860):
            self.disc_label.configure(image=self.kit.disc(px(190)))
            self.disc_label.place(in_=self.header_left, relx=1, rely=0.5, anchor="e")
            self.disc_label.lift()
        else:
            self.disc_label.place_forget()
        if width >= px(760):
            self.save_caption.pack(side="right", padx=(px(12), px(8)), after=self.doc_btn)
        else:
            self.save_caption.pack_forget()
        self._ad_max_h = px(60) if height >= px(540) else px(44)
        self._update_ad_banner_image(width)
        self.settings_page.configure(padding=(max(px(28), (width - px(680)) // 2), 0))
        for label in (self.guide_text, self.guide_note, self.storage_warning):
            label.configure(wraplength=min(px(560), width - px(80)))
        self._refresh_header()

    def _refresh_header(self):
        """곡 이름, 조성, 빠르기. 긴 이름은 오른쪽 단추를 밀지 않게 줄인다."""
        width = self.header_left.winfo_width() - (self.px(200) if self.disc_label.winfo_manager() else 0)
        shown = bool(self.result.get("segments")) and not self.running
        path = (self.result_input if shown else self._analyzing_input) or self.last_input or ""
        name = os.path.splitext(os.path.basename(path))[0] if path else "음원을 열어 주세요"
        big = self.kit.title if self._window_size[1] >= self.px(600) else self.kit.h1
        self.title_label.configure(text=ui_kit.elide(name, big, width))
        self._full_path = path
        self.path_label.configure(text=_short_path_label(path, self.kit.small, width, self.px(30)))
        key = _key_text(self.result) if shown else ""
        if key:
            self.key_label.configure(text=key)
            self.key_label.pack(side="left", padx=(0, self.px(10)), before=self.meta_label)
        else:
            self.key_label.pack_forget()
        if shown:
            tempo = self.result.get("tempo", 0.0)
            bpm = f"{_format_bpm(tempo)} BPM" if tempo > 0 else "BPM 감지 실패"
            meta = f"{bpm}  ·  {_format_time(self.result.get('duration', 0.0))}"
        else:
            meta = "" if path else "mp3, wav, flac, ogg"
        self.meta_label.configure(text=meta)

    def _result_is_for_selection(self) -> bool:
        """지금 보이는 결과가 고른 파일의 것인가."""
        same = [os.path.normcase(os.path.abspath(p)) for p in (self.last_input, self._result_source()) if p]
        return bool(self.result.get("segments")) and len(set(same)) <= 1

    def _analyze_label(self) -> str:
        return "다시 분석" if self._result_is_for_selection() else "분석 시작"

    def toggle_view(self):
        self._show_as_text = not self._show_as_text
        self._refresh_view()

    def _refresh_view(self):
        """지금 상태에 맞는 본문을 앞에 놓고, 다음에 누를 단추 하나만 분홍으로 칠한다."""
        if self.kit is None:
            return
        has_result, idle = bool(self.result.get("segments")), not self.busy
        current = self._result_is_for_selection()
        self._refresh_header()

        self.analyze_btn.configure(text=self._analyze_label())
        for btn, icon, wanted, usual in (
                (self.open_btn, "folder", not self.last_input, "Band.Line.TButton"),
                (self.analyze_btn, "retry" if current else "cards",
                 self.last_input and not current and not self.running, "Line.TButton"),
                (self.midi_btn, "music", current and idle, "Soft.TButton")):
            style = ("Band.Primary.TButton" if "Band" in usual else "Primary.TButton") if wanted else usual
            btn.configure(style=style, image=self._button_icon(icon, style))
        on, off = (self.cancel_btn, self.analyze_btn) if self.running else (self.analyze_btn, self.cancel_btn)
        if not on.winfo_manager():
            had_focus = str(self.root.tk.call("focus")) == str(off)
            on.pack(side="right", before=off)
            off.pack_forget()
            if had_focus:
                on.focus_set()
        self.sevenths_check.state(["!disabled"] if idle else ["disabled"])

        if self.running:
            self.progress.pack(fill="x", padx=(self.px(28), self.px(24)), pady=(self.px(4), 0), after=self.tools)
        else:
            self.progress.pack_forget()
        show_listen = has_result and not self.running
        if show_listen:
            if not self.listen_btn.winfo_manager():
                self.listen_btn.pack(side="left", padx=(self.px(8), 0))
            self.listen_bar.pack(fill="x", padx=(self.px(28), self.px(24)), pady=0, after=self.tools)
        else:
            self.listen_btn.pack_forget()
            self.listen_bar.pack_forget()
        anchor = self.listen_bar if show_listen else self.tools
        if has_result and not current and not self.running:
            self.result_banner.pack(fill="x", padx=(self.px(28), self.px(24)), pady=(self.px(4), 0), after=anchor)
        else:
            self.result_banner.pack_forget()

        if self.running or has_result:
            self.view_btn.pack(side="left", padx=(self.px(8), 0))
            other = "진행 상황 보기" if self.running else "카드로 보기"
            self.view_btn.configure(text=other if self._show_as_text else "글로 보기",
                                    image=self._button_icon("cards" if self._show_as_text else "list", "Bare"))
        else:
            self.view_btn.pack_forget()
        if has_result:
            found = next((x for x in self.result.get("report_lines") or () if x.startswith("감지된 흔한 코드 패턴:")), "")
            note = [f"조성 확신도 {chord_names.confidence_label(self.result.get('confidence', 0.0))}", found]
            self.cards.show([(c, f"{_format_time(t0)} - {_format_time(t1)}") for c, t0, t1 in self.result["segments"]],
                            "  ·  ".join(x for x in note if x)
                            + "\n자동으로 분석한 참고용 근사치라서 실제 코드와 다를 수 있습니다.")

        if self.running:
            title, text, note = "분석하고 있어요", self.status_var.get(), "곡 길이에 따라 수십 초 걸릴 수 있습니다."
        elif self.last_input:
            title = "분석할 준비가 됐어요"
            text, note = "[분석 시작]을 누르면 조성과 빠르기, 코드 진행을 찾습니다.", ""
        else:
            title, text = "음원을 여기에 끌어다 놓으세요", "[음원 열기]로 골라도 됩니다."
            note = ("음원은 이 PC 안에서만 분석하고 밖으로 보내지 않습니다.\n"
                    "코드·조성·BPM은 채보 초안을 가볍게 참고할 때 쓰는 추정치입니다.\n"
                    "결과를 원곡과 대조하고 원곡의 저작권을 지켜 주세요.\n"
                    "파일은 저장 단추를 눌렀을 때만 만듭니다.")
        self.guide_title.configure(text=title)
        self.guide_text.configure(text=text)
        self.guide_cta.pack_forget()
        self.guide_steps.pack_forget()
        if not self.running:
            anchor = self.guide_text
            if not self.last_input:
                self.guide_cta.pack(pady=(self.px(18), 0), after=anchor)
                anchor = self.guide_cta
            self.guide_steps.pack(pady=(self.px(12), 0), after=anchor)
        self.guide_note.configure(text=note)
        if note:
            self.guide_note.pack(pady=(self.px(14), 0))
        else:
            self.guide_note.pack_forget()
        if self._show_as_text and (self.running or has_result):
            front = self.text
        else:
            front = self.cards if has_result and not self.running else self.guide
        (front.frame if front is self.text else front).tkraise()
        if self.running and front is self.guide:  # 가운데에 같은 글이 크게 나온다
            self.status_label.pack_forget()
        else:
            self.status_label.pack(side="left", fill="x", expand=True)
        self.text.configure(takefocus=front is self.text)
        self.cards.canvas.configure(takefocus=front is self.cards)

    def _color_status(self):
        """못 한 일은 붉은 글자로 알린다. 분석 중에는 가운데 안내에도 같은 글을 보인다."""
        text = self.status_var.get()
        failed = any(word in text for word in ("못", "실패", "찾을 수 없", "지원하지 않"))
        style = "Danger.TLabel" if failed else "Muted.TLabel"
        self.status_label.configure(style=style)
        self.settings_status.configure(style=style)
        if self.running:
            self.guide_text.configure(text=text)

    def _warn_settings_not_saved(self):
        self.storage_warning.configure(
            text=f"설정과 최근 분석을 저장할 수 없습니다. 이 폴더에 파일을 만들 수 있는지 확인해 주세요.\n{self._config_dir}")
        self.storage_warning.pack(anchor="w", pady=(self.px(12), 0))
        self.dialog("설정 저장 안 됨", "설정과 최근 분석을 저장할 수 없습니다",
                    "분석과 내보내기는 그대로 할 수 있지만, 앱을 닫으면 설정과 최근 분석 목록이 남지 않습니다.\n\n"
                    f"아래 폴더에 파일을 만들 수 있는지(쓰기 권한, 남은 공간) 확인해 주세요.\n{self._config_dir}",
                    [("확인", None)])

    def _on_adbar_configure(self, event):
        self._update_ad_banner_image(event.width)

    def _update_ad_banner_image(self, container_width: int):
        wanted = (int(container_width) // 16, self._ad_max_h, self._ad_banner_path)
        if container_width < 200 or wanted == self._ad_banner_last:
            return
        self._ad_banner_last = wanted
        photo = _render_banner_photo(self.root, self._ad_banner_path, container_width - self.px(80), self._ad_max_h)
        self._ad_banner_photo = photo
        self.ad_banner_label.config(image=photo or "", text=OFFCUT_ALT_TEXT)

    # --- 설정·상태 저장/복원 ---

    def _apply_saved_geometry(self):
        min_w, min_h = self.px(640), self.px(420)
        default_w, default_h = self.px(960), self.px(700)
        geom = self._state.get("window_geometry")
        screen_w = max(min_w, self.root.winfo_screenwidth())
        screen_h = max(min_h, self.root.winfo_screenheight())
        if isinstance(geom, dict):
            w = max(min_w, min(int(geom.get("width", default_w)), screen_w))
            h = max(min_h, min(int(geom.get("height", default_h)), screen_h))
            x, y = geom.get("x"), geom.get("y")
            if isinstance(x, int) and isinstance(y, int):
                vx = self.root.winfo_vrootx()
                vy = self.root.winfo_vrooty()
                vw = max(screen_w, self.root.winfo_vrootwidth())
                vh = max(screen_h, self.root.winfo_vrootheight())
                if vx - 100 <= x <= vx + vw - 120 and vy - 40 <= y <= vy + vh - 120:
                    self.root.geometry(f"{w}x{h}+{x}+{y}")
                    return
            self.root.geometry(f"{w}x{h}")
        else:
            w = max(min_w, min(default_w, screen_w - self.px(40)))
            h = max(min_h, min(default_h, screen_h - self.px(120)))
            self.root.geometry(f"{w}x{h}")

    def _capture_window_geometry(self):
        if getattr(self, "_state", None) is None:
            return
        try:
            if self.root.state() == "iconic":
                return
            w = int(self.root.winfo_width())
            h = int(self.root.winfo_height())
            x = int(self.root.winfo_x())
            y = int(self.root.winfo_y())
            if w < 200 or h < 200:
                m = _GEOMETRY_RE.match(self.root.geometry())
                if not m:
                    return
                w, h = int(m.group(1)), int(m.group(2))
                x = int(m.group(3)) if m.group(3) is not None else None
                y = int(m.group(4)) if m.group(4) is not None else None
            geom = _sanitize_geometry({"width": w, "height": h, "x": x, "y": y})
            if geom is not None:
                self._state["window_geometry"] = geom
        except (tk.TclError, AttributeError, ValueError, TypeError):
            pass

    def _save_state(self) -> bool:
        state = getattr(self, "_state", None)
        state_path = getattr(self, "_state_path", None)
        if state is None or state_path is None:
            return True
        try:
            self._state = save_app_state(state_path, state)
        except OSError:
            return False
        return True

    def on_toggle_sevenths(self):
        if getattr(self, "_state", None) is not None:
            self._state["use_sevenths"] = bool(self.sevenths_var.get())
            if not self._save_state():
                self.status_var.set("7th 코드 설정을 저장하지 못했습니다 — 이번 실행에만 적용됩니다")

    def _has_update_suppression(self) -> bool:
        prefs = getattr(self, "_update_prefs", None)
        if prefs is None:
            return False
        return bool(prefs.skipped_version or prefs.is_snoozed())

    def _refresh_update_suppression_ui(self):
        btn = getattr(self, "clear_suppression_btn", None)
        if btn is None:
            return
        if self._has_update_suppression():
            if not btn.winfo_manager():
                btn.pack(side="right")
        else:
            btn.pack_forget()

    def on_toggle_auto_update(self):
        enabled = bool(self.auto_update_var.get())
        try:
            self._update_prefs = _save_update_prefs(
                ssak_update.set_auto_check_enabled, self._update_prefs_path, enabled)
        except OSError:
            self.auto_update_var.set(self._update_prefs.auto_check_enabled)
            self.status_var.set("자동 업데이트 확인 설정을 저장하지 못해 바꾸지 않았습니다 — 잠시 후 다시 시도해 주세요")
            return
        self.status_var.set(
            "시작 시 자동 업데이트 확인을 켰습니다"
            if enabled else "시작 시 자동 업데이트 확인을 껐습니다 (안전 확인만 수행)"
        )

    def clear_update_suppression(self):
        try:
            self._update_prefs = _save_update_prefs(ssak_update.clear_alert_suppression, self._update_prefs_path)
        except OSError:
            self.status_var.set("알림 숨김을 해제하지 못했습니다 — 잠시 후 다시 시도해 주세요")
            return
        self._refresh_update_suppression_ui()
        self.status_var.set("업데이트 알림 숨김 설정을 해제했습니다")

    # --- 최근 분석 목록 ---

    def _recent_label(self, entry: dict) -> str:
        """이름 — 조성 · 빠르기 · 길이. 칸이 좁으면 길이, 빠르기 순서로 빼고 이름을 줄인다."""
        font = self.kit.small
        room = font.measure("0") * int(self.recent_combo.cget("width"))
        details = [_key_text(entry) or "조성 없음", f"{_format_bpm(entry.get('tempo', 0.0))} BPM",
                   _format_time(entry.get("duration", 0.0))]
        while len(details) > 1 and room - font.measure(" — " + " · ".join(details)) < self.px(80):
            details.pop()
        rest = " — " + " · ".join(details)
        name = ui_kit.elide(os.path.basename(entry.get("path", "")), font,
                            max(self.px(50), room - font.measure(rest)), middle=True)
        return ui_kit.elide(name + rest, font, room)

    def _refresh_recent_combo(self):
        combo = getattr(self, "recent_combo", None)
        clear_btn = getattr(self, "clear_recent_btn", None)
        if combo is None:
            return
        recent = self._recent
        labels = [self._recent_label(e) for e in recent]
        combo["values"] = labels
        if labels:
            cur_input = getattr(self, "result_input", None)
            idx = 0
            if cur_input:
                norm_cur = os.path.normcase(os.path.abspath(cur_input))
                for i, e in enumerate(recent):
                    if os.path.normcase(os.path.abspath(e["path"])) == norm_cur:
                        idx = i
                        break
            combo.current(idx)
            if clear_btn is not None:
                clear_btn.config(state="normal" if not self.busy else "disabled")
        else:
            self.recent_var.set("저장된 최근 분석 없음")
            if clear_btn is not None:
                clear_btn.config(state="disabled")

    def _on_recent_selected(self, _event=None):
        if self.busy or self._update_installing:
            return
        combo = getattr(self, "recent_combo", None)
        if combo is None:
            return
        idx = combo.current()
        if idx >= 0:
            self.load_recent_analysis(idx)

    def load_recent_analysis(self, index: int) -> bool:
        recent = self._recent
        if not (0 <= index < len(recent)):
            return False
        self.stop_listening()
        entry = recent[index]
        path = entry["path"]
        self.result = {
            "segments": list(entry["segments"]),
            "key": entry.get("key", ""),
            "key_label": _key_text(entry),
            "confidence": entry.get("confidence", 0.0),
            "duration": entry.get("duration", 0.0),
            "tempo": entry.get("tempo", 0.0),
            "report_lines": list(entry.get("report_lines") or ()),
        }
        self.result_input = path
        self.last_input = path
        self._result_id = getattr(self, "_result_id", 0) + 1
        self.progress["value"] = 100
        self.folder_btn.pack_forget()

        note = ""
        if not os.path.isfile(path):
            note = "[안내] 저장된 최근 분석 결과입니다 (원본 음원 파일을 찾을 수 없지만 내보내기는 가능합니다)."
        elif entry.get("signature") is None or _file_signature(path) != entry["signature"]:
            note = "[안내] 저장된 최근 분석 결과입니다 (원본 음원 파일이 변경되었을 수 있습니다)."
        rendered = format_result_text(entry, note=note)
        self._rendered_result_text = rendered
        if getattr(self, "text", None) is not None:
            self.clear()
            self.append(rendered)
        self._update_result_banner()
        self._refresh_recent_combo()
        self.refresh_buttons()
        self.status_var.set(
            "최근 분석 결과를 불러왔습니다 (다시 분석하지 않고 내보내기 가능)"
            if not note else note.replace("[안내] ", "")
        )
        return True

    def _queue_recent_save_result(self, generation: int, token: dict):
        try:
            self.q.put(lambda: self._complete_recent_save(generation, token))
        except Exception:
            pass

    def _get_recent_save_worker(self):
        if self._recent_save_worker is None:
            self._recent_save_worker = _RecentSaveWorker(
                self._recent_path, self._queue_recent_save_result
            )
        return self._recent_save_worker

    def _apply_recent_save_result(self, generation: int, token: dict) -> str | None:
        """저장 결과를 화면에 반영하고 알릴 문구를 돌려준다. 이미 반영했거나 지난 저장이면 None."""
        if token["ui_applied"] or generation != self._recent_save_generation:
            return None
        token["ui_applied"] = True
        entries = token["entries"]
        if token["error"] is not None:
            if token.get("restore_on_error"):
                self._recent = token["fallback_entries"]
            else:
                self._recent = entries
            note = token.get("error_status") or "최근 분석 목록을 저장하지 못해 이번 실행 동안만 남습니다"
        else:
            kept = token["kept"] or []
            self._recent = kept
            dropped = len(entries) - len(kept)
            new_path = token.get("new_path")
            new_missing = bool(new_path) and not any(e.get("path") == new_path for e in kept)
            if new_missing:
                note = "이번 분석 결과가 너무 커서 최근 분석 목록에 저장하지 못했습니다"
            elif dropped:
                note = f"최근 분석 목록이 너무 커서 오래된 {dropped}개를 뺐습니다"
            else:
                note = ""
        self._refresh_recent_combo()
        return note

    def _complete_recent_save(self, generation: int, token: dict):
        if self._closed:
            return
        note = self._apply_recent_save_result(generation, token)
        if note is None:
            return
        if note:
            self.status_var.set(note)
        elif token.get("success_status"):
            self.status_var.set(token["success_status"])

    def _request_recent_save(self, entries, *, new_path=None, restore_on_error=False,
                             wait_seconds=0.05, success_status="", error_status=""):
        self._recent_save_generation += 1
        generation = self._recent_save_generation
        worker = self._get_recent_save_worker()
        token = worker.submit(
            generation, entries, new_path=new_path, restore_on_error=restore_on_error,
            success_status=success_status, error_status=error_status,
            fallback_entries=list(self._recent),
        )
        self._last_recent_save = token
        self._recent = list(entries)
        self._refresh_recent_combo()
        completed = token["done"].wait(wait_seconds)
        note = (self._apply_recent_save_result(generation, token) if completed else "") or ""
        return token, completed, note

    def confirm_clear_recent(self):
        if self.busy or not self._recent:
            return
        self.dialog("최근 분석 비우기", f"최근 분석 {len(self._recent)}개를 비울까요?",
                    "비운 목록은 되돌릴 수 없고, 다시 보려면 곡을 새로 분석해야 합니다. 음원과 저장한 파일은 그대로 있습니다.",
                    [("그대로 두기", None), ("비우기", self.clear_recent_analyses)])

    def clear_recent_analyses(self):
        if self.busy:
            return
        failure = "최근 분석 목록을 비우지 못했습니다 — 목록이 그대로 남아 있습니다. 잠시 후 다시 시도해 주세요"
        success = "최근 분석 목록을 비웠습니다"
        token, completed, note = self._request_recent_save(
            [], restore_on_error=True, wait_seconds=0.2,
            success_status=success, error_status=failure
        )
        if completed:
            self.status_var.set(note if note else success)
        else:
            self.status_var.set("최근 분석 목록을 비우는 중입니다")

    def _record_recent_analysis(self, path: str, result: dict, use_sevenths: bool,
                                signature: tuple[int, int] | None = None) -> str:
        """최근 분석에 넣고, 저장하지 못한 것이 있으면 알릴 문구를 돌려준다."""
        recent_path = getattr(self, "_recent_path", None)
        if recent_path is None:
            return ""
        failed = "최근 분석 목록에는 저장하지 못했습니다"
        entry = build_recent_entry(path, result, use_sevenths, signature)
        if entry is None:
            return failed
        norm = os.path.normcase(os.path.abspath(entry["path"]))
        wanted = [entry, *(e for e in self._recent
                           if os.path.normcase(os.path.abspath(e["path"])) != norm)][:MAX_RECENT_ANALYSES]
        _token, _completed, note = self._request_recent_save(
            wanted, new_path=entry["path"], wait_seconds=0.05
        )
        return note

    def _update_result_banner(self):
        banner_var = getattr(self, "result_banner_var", None)
        if banner_var is None:
            return
        if not self.result.get("segments"):
            banner_var.set("표시 중인 분석 결과 없음")
            return
        src = getattr(self, "result_input", None) or self.last_input or ""
        name = shorten_middle(os.path.basename(src), 40) if src else "알 수 없는 곡"
        key = _key_text(self.result)
        tempo = self.result.get("tempo", 0.0)
        meta = []
        if key:
            meta.append(key)
        if tempo and tempo > 0:
            meta.append(f"{float(tempo):.1f} BPM")
        summary = f" ({' · '.join(meta)})" if meta else ""
        if self.last_input and src and os.path.normcase(os.path.abspath(self.last_input)) != os.path.normcase(os.path.abspath(src)):
            sel_name = shorten_middle(os.path.basename(self.last_input), 32)
            banner_var.set(f"표시 중인 결과: {name}{summary}  —  선택 파일: {sel_name} ([분석 시작] 전)")
        else:
            banner_var.set(f"표시 중인 결과: {name}{summary}")

    # --- 드래그 앤 드롭 · 실행 중 인스턴스 전달 ---

    def _bring_to_front(self):
        try:
            self.root.deiconify()
            self.root.lift()
            if sys.platform == "win32":
                self.root.attributes("-topmost", True)
                self.root.after(150, lambda: self.root.attributes("-topmost", False) if not self._closed else None)
            self.root.focus_force()
        except tk.TclError:
            pass

    def _on_ipc_message(self, msg: dict):
        raw = msg.get("paths")
        paths = [p for p in raw if isinstance(p, str) and p] if isinstance(raw, list) else []
        self.q.put(lambda: self._handle_ipc_on_ui(paths))

    def _handle_ipc_on_ui(self, paths: list[str]):
        self._bring_to_front()
        if paths:
            self.handle_dropped_files(paths)

    @staticmethod
    def _reject_reason(path: str) -> str:
        if not os.path.isfile(path):
            return "파일을 찾을 수 없습니다. 다른 파일을 선택해 주세요."
        ext = os.path.splitext(path)[1].lower()
        if ext in SUPPORTED_AUDIO_EXTS:
            return ""
        if ext == ".m4a":
            return "m4a 형식은 현재 지원하지 않습니다 — mp3 / wav / flac / ogg로 변환해 주세요"
        return f"지원하지 않는 형식입니다 ({ext or '확장자 없음'}) — mp3 / wav / flac / ogg 지원"

    def handle_dropped_files(self, paths):
        """끌어다 놓거나 실행할 때 받은 파일 중 열 수 있는 첫 곡을 열고, 나머지는 왜 안 열었는지 알린다."""
        paths = list(dict.fromkeys(paths))
        if not paths:
            return
        if self._update_installing or self.busy:
            self.status_var.set(f"작업 중이라 파일 {len(paths)}개를 열지 않았습니다. 현재 작업이 끝난 뒤 다시 놓아 주세요.")
            return
        opened, skipped = None, []
        for path in paths:
            reason = self._reject_reason(path)
            if reason:
                skipped.append((path, reason))
            elif opened is None:
                opened = path
            else:
                skipped.append((path, "한 번에 한 곡만 열 수 있습니다"))
        if opened is not None:
            self.set_file(opened)
            self._bring_to_front()
        if not skipped:
            return
        if len(paths) == 1:
            self.status_var.set(skipped[0][1])
            return
        lines = [f"· {shorten_middle(os.path.basename(p), 40)}: {reason}" for p, reason in skipped[:20]]
        if len(skipped) > 20:
            lines.append(f"· 그 밖에 {len(skipped) - 20}개")
        heading = (f"'{shorten_middle(os.path.basename(opened), 40)}' 파일만 열었습니다"
                   if opened is not None else "열 수 있는 파일이 없습니다")
        self.dialog("여러 파일 열기", heading, f"열지 않은 파일 {len(skipped)}개\n" + "\n".join(lines),
                    [("확인", None)])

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
            if self.kit is None:
                win.title(title)
            else:
                self.kit.popup(win, title)
            win.transient(self.root)
            win.resizable(False, False)
            wrap = self.px(440)
            frame = ttk.Frame(win, padding=self.px(24))
            frame.pack(fill="both", expand=True)
            ttk.Label(frame, text=heading, style="H2.TLabel",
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
            row.pack(side="bottom", fill="x", pady=(self.px(22), 0))

            est_lines = _estimate_lines(body)
            if est_lines > self.SCROLL_BODY_THRESHOLD:
                body_box = ScrolledText(frame, height=min(self.MAX_DIALOG_BODY_LINES, est_lines),
                                        width=52, wrap="word")
                body_box.insert("1.0", body)
                body_box.config(state="disabled")
                body_box.pack(fill="both", expand=True, pady=(self.px(10), 0))
            else:
                ttk.Label(frame, text=body, wraplength=wrap, justify="left").pack(anchor="w", pady=(self.px(10), 0))

            if detail:
                box = ScrolledText(frame, height=8, width=50, wrap="word")
                box.insert("1.0", detail)
                box.config(state="disabled")

                def toggle():
                    if box.frame.winfo_manager():  # ScrolledText의 pack은 바깥 frame에 걸린다
                        box.pack_forget()
                        more.config(text="자세히 보기")
                    else:
                        box.pack(fill="both", expand=True, pady=(12, 0))
                        more.config(text="자세히 닫기")
                more = ttk.Button(row, text="자세히 보기", command=toggle, style="Bare.TButton")
                more.pack(side="left")

            btn = None
            names = [label for label, _ in buttons]
            main_label = next((n for n in (self.INSTALL_LABEL, self.UPDATE_LABEL) if n in names), names[0])
            for label, callback in reversed(buttons):
                btn = ttk.Button(row, text=label, command=lambda cb=callback: close(cb),
                                 style="Primary.TButton" if label == main_label else "Line.TButton")
                btn.bind("<Return>", lambda e: e.widget.invoke())
                btn.pack(side="right", padx=(self.px(2), 0))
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
        stop_first = (self._pending_update or {}).get("kind") == "killswitch" and not self.busy
        if q and not stop_first:
            self._open_dialog(*q.popleft())
            return
        if not self.busy:
            self._show_pending_update()

    def visit(self, url: str):
        if not open_url(url):
            self.status_var.set("브라우저를 열지 못했습니다. 기본 브라우저 설정을 확인해 주세요.")

    def send_report(self, kind: str = "other", error: str = ""):
        """문제 보내기 페이지를 브라우저로 연다. 보내는 것은 사용자가 페이지에서 한다."""
        url = report_link.build_url(APP_VERSION, report_link.windows_version(), kind, error)
        if open_url(url):
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(report_link.clipboard_text(url))
        except tk.TclError:
            self.status_var.set("브라우저를 열지 못했습니다. www.ssakkimchi.com/report.html 에서 직접 적어 주세요.")
            return
        self.status_var.set("브라우저를 열지 못했습니다. 내용을 복사했으니 브라우저를 열고 붙여 넣어 주세요.")

    def on_close(self):
        self.stop_listening()
        if self._update_installing:
            self.status_var.set("업데이트를 적용하는 중입니다. 잠시만 기다려 주세요…")
        elif self.exporting:
            self.status_var.set("파일을 저장하는 중입니다. 저장이 끝나면 닫아 주세요…")
        elif self.running:
            self.dialog("분석 중", "분석을 중단하고 종료할까요?",
                        "지금 종료하면 진행 중인 분석 결과는 남지 않습니다.",
                        [("계속 분석하기", None), ("중단하고 종료하기", self._quit_after_saving)])
        else:
            self._quit_after_saving()

    QUIT_WAIT_SECONDS = 10.0

    def _quit_after_saving(self):
        """최근 분석 저장·비우기가 끝난 것을 확인하고 종료한다. 비우지 못했으면 닫기 전에 알린다."""
        if self._closed or self._quit_deadline is not None:
            return
        self._quit_deadline = time.monotonic() + self.QUIT_WAIT_SECONDS
        token = self._last_recent_save
        # 이미 알린 실패는 다시 묻지 않는다
        self._quit_unreported = token is not None and not token["ui_applied"]
        self._check_saved_then_quit()

    def _check_saved_then_quit(self):
        if self._closed:
            return
        token = self._last_recent_save
        clearing = token is not None and token["restore_on_error"]
        if token is not None and not token["done"].is_set():
            if time.monotonic() < self._quit_deadline:
                self.status_var.set("최근 분석 목록을 비우는 중입니다. 끝나면 닫힙니다…" if clearing
                                    else "최근 분석 목록을 저장하는 중입니다. 끝나면 닫힙니다…")
                self.root.after(50, self._check_saved_then_quit)
                return
            problem = "최근 분석 목록 저장이 아직 끝나지 않았습니다"
        elif clearing and token["error"] is not None and self._quit_unreported:
            self._complete_recent_save(self._recent_save_generation, token)
            problem = "최근 분석 목록을 비우지 못했습니다"
        else:
            self.quit()
            return
        self._quit_deadline = None
        self.dialog("종료 확인", problem,
                    "지금 종료하면 비우려던 기록이 이 PC에 남아 있을 수 있습니다." if clearing
                    else "지금 종료하면 이번 분석 결과가 최근 분석 목록에 남지 않을 수 있습니다.",
                    [("돌아가기", None), ("그대로 종료하기", self._quit_now)])

    def _quit_now(self):
        self._recent_save_worker = None  # 이미 충분히 기다렸다
        self.quit()

    def _cleanup_resources(self):
        self.stop_listening(update_ui=False)
        if getattr(self, "listen_volume", None) is not None and getattr(self, "_state", None) is not None:
            try:
                self._state["ep_volume"] = int(self.listen_volume.get())
            except (tk.TclError, ValueError):
                pass
        poll_id = getattr(self, "_poll_after_id", None)
        if poll_id is not None:
            self._poll_after_id = None
            try:
                self.root.after_cancel(poll_id)
            except (tk.TclError, AttributeError):
                pass
        self._capture_window_geometry()
        if getattr(self, "sevenths_var", None) is not None and getattr(self, "_state", None) is not None:
            try:
                self._state["use_sevenths"] = bool(self.sevenths_var.get())
            except tk.TclError:
                pass
        if not self._save_state():
            status = getattr(self, "status_var", None)
            if status is not None:
                try:
                    status.set("창 크기와 앱 설정을 저장하지 못했습니다 — 다음 실행에는 기본값으로 열릴 수 있습니다")
                except tk.TclError:
                    pass
        recent_worker = getattr(self, "_recent_save_worker", None)
        if recent_worker is not None:
            self._recent_save_worker = None
            recent_worker.close()
        drop = getattr(self, "_drop_target", None)
        if drop is not None:
            self._drop_target = None
            drop.uninstall()
        ipc = getattr(self, "_ipc_server", None)
        if ipc is not None:
            self._ipc_server = None
            ipc.close()

    def quit(self):
        self.stop_listening(update_ui=False)
        self._cancel.set()
        self._update.cancel()  # 받아 둔 업데이트 파일 정리
        self._cleanup_resources()
        self._closed = True
        if getattr(self, "_dialog_queue", None):
            self._dialog_queue.clear()
        self._active_dialog = None
        self.root.destroy()

    # --- UI 동작 ---

    def pick_file(self):
        if self._update_installing or self.busy:
            return
        kwargs = {"title": "분석할 음원 파일 선택", "filetypes": AUDIO_FILETYPES}
        last_dir = (getattr(self, "_state", None) or {}).get("last_dir") or ""
        if last_dir and os.path.isdir(last_dir):
            kwargs["initialdir"] = last_dir
        path = filedialog.askopenfilename(**kwargs)
        if path:
            self.set_file(path)

    def set_file(self, path: str):
        """파일을 선택만 해두고, 분석은 [분석 시작] 버튼을 눌러야 실행.

        새 분석이 성공할 때까지 이전 분석 결과와 내보내기 기능은 유지한다.
        """
        self.stop_listening()
        self.last_input = path
        self.close_settings()
        state_note = ""
        if getattr(self, "_state", None) is not None:
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                self._state["last_dir"] = parent
                if not self._save_state():
                    state_note = " — 마지막 폴더 위치를 저장하지 못했습니다"
        self._update_result_banner()
        self.refresh_buttons()
        if not self.result.get("segments"):
            self.progress["value"] = 0
            self.folder_btn.pack_forget()
            self.status_var.set("파일 선택됨 — [분석 시작] 버튼을 누르세요" + state_note)
        elif self._result_is_for_selection():
            self.status_var.set("이미 결과가 있는 곡입니다 — [다시 분석]을 누르면 새로 분석합니다" + state_note)
        else:
            self.status_var.set("파일 선택됨 — [분석 시작]을 누르면 새 곡을 분석합니다 (이전 결과 유지 중)" + state_note)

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
        listen_btn = getattr(self, "listen_btn", None)
        if listen_btn is not None:
            playing = self._player is not None and self._player.is_playing()
            can_listen = (bool(self.result.get("segments")) and not self.running and not self._update_installing
                          and (playing or not self.exporting))
            listen_btn.config(state=state(can_listen))
        recent_combo = getattr(self, "recent_combo", None)
        if recent_combo is not None:
            recent_combo.config(state="readonly" if idle else "disabled")
        clear_recent_btn = getattr(self, "clear_recent_btn", None)
        if clear_recent_btn is not None:
            has_recent = bool(self._recent)
            clear_recent_btn.config(state=state(idle and has_recent))
        self._refresh_view()

    # --- 코드 듣기 (EP) ---

    def _listen_volume_value(self) -> int:
        if getattr(self, "listen_volume", None) is not None:
            try:
                return int(self.listen_volume.get())
            except (tk.TclError, ValueError):
                pass
        state = getattr(self, "_state", None) or {}
        try:
            return max(0, min(100, int(round(float(state.get("ep_volume", 70))))))
        except (TypeError, ValueError, OverflowError):
            return 70

    def on_listen_volume(self, value):
        volume = max(0, min(100, int(round(float(value)))))
        widget = getattr(self, "listen_volume", None)
        if widget is not None and widget.get() != volume:
            widget.set(volume, notify=False)
        if getattr(self, "_state", None) is not None:
            self._state["ep_volume"] = volume
            if not self._save_state():
                self.status_var.set("소리 크기를 저장하지 못했습니다 — 이번 실행에만 적용됩니다")
        player = getattr(self, "_player", None)
        if player is not None:
            player.set_volume(volume)

    def _update_listen_button(self, playing: bool):
        btn = getattr(self, "listen_btn", None)
        if btn is None:
            return
        try:
            btn.configure(text="멈춤" if playing else "코드 듣기",
                          image=self._button_icon("stop" if playing else "play", "Soft.TButton"))
        except tk.TclError:
            pass

    def toggle_listen(self):
        if self._update_installing or self.running:
            return
        player = getattr(self, "_player", None)
        if player is not None and player.is_playing():
            self.stop_listening()
            self.status_var.set("코드 듣기를 멈췄어요")
            return
        self.start_listening(0)

    def on_card_clicked(self, index):
        if self._update_installing or self.running:
            return
        if not self.result.get("segments"):
            return
        self.start_listening(index)

    def start_listening(self, index=0) -> bool:
        segments = list(self.result.get("segments") or ())
        if not segments or self.running or self._update_installing:
            return False
        if self._show_as_text:
            self._show_as_text = False
            self._refresh_view()
        self.stop_listening(update_ui=False)
        player = chord_player.ChordPlayer(segments, volume=self._listen_volume_value(),
                                          tempo=self.result.get("tempo", 0))
        try:
            player.play(index)
        except chord_player.MidiUnavailable as exc:
            self._player = None
            message = str(exc) or chord_player.DEVICE_ERROR
            self.status_var.set(message)
            self.dialog("코드 듣기", "소리를 낼 수 없습니다", message, [("확인", None)])
            self.refresh_buttons()
            return False
        self._player = player
        self.refresh_buttons()
        self.cards.set_current(index if 0 <= index < len(segments) else 0)
        self._update_listen_button(True)
        self.status_var.set("코드 듣는 중 — 카드를 누르면 그 코드부터 들어요")
        self._schedule_listen_tick()
        return True

    def stop_listening(self, update_ui: bool = True):
        after_id = getattr(self, "_listen_after_id", None)
        self._listen_after_id = None
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except (tk.TclError, AttributeError):
                pass
        player, self._player = getattr(self, "_player", None), None
        if player is not None:
            try:
                player.stop()
            except Exception:
                pass
        if update_ui:
            cards = getattr(self, "cards", None)
            if cards is not None:
                try:
                    cards.set_current(None)
                except tk.TclError:
                    pass
            self._update_listen_button(False)
            try:
                self.refresh_buttons()
            except tk.TclError:
                pass

    def _schedule_listen_tick(self):
        after_id = getattr(self, "_listen_after_id", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except (tk.TclError, AttributeError):
                pass
        try:
            self._listen_after_id = self.root.after(50, self._listen_tick)
        except tk.TclError:
            self._listen_after_id = None

    def _listen_tick(self):
        self._listen_after_id = None
        if self._closed:
            return
        player = getattr(self, "_player", None)
        if player is None:
            return
        if not player.is_playing():
            # 재생이 끝난 것을 먼저 본 뒤 오류를 읽는다(오류가 먼저 생기고 재생 표시가 꺼지는 순서라 놓치지 않는다).
            error = player.error
            self._player = None
            cards = getattr(self, "cards", None)
            if cards is not None:
                try:
                    cards.set_current(None)
                except tk.TclError:
                    pass
            self._update_listen_button(False)
            if error is not None:
                message = str(error) or chord_player.DEVICE_ERROR
                self.status_var.set(message)
                self.refresh_buttons()
                self.dialog("코드 듣기", "소리를 낼 수 없습니다", message, [("확인", None)])
            else:
                self.refresh_buttons()
                self.status_var.set("코드 듣기를 마쳤어요")
            return
        index = player.current_index()
        cards = getattr(self, "cards", None)
        if cards is not None and index is not None and cards.current != index:
            cards.set_current(index)
        self._schedule_listen_tick()

    def on_analyze(self):
        if self._update_installing or self.busy or not self.last_input:
            return
        self.start(self.last_input)

    def start(self, path: str):
        self.stop_listening()
        self.running = True
        self._cancel.clear()
        if self.result.get("segments"):
            self._backup_result = (
                dict(self.result),
                getattr(self, "result_input", None) or self.last_input,
                getattr(self, "_result_id", 0),
                getattr(self, "_rendered_result_text", ""),
            )
        else:
            self._backup_result = None
        self._worker_result = {}
        self._analyzing_input = path
        self._analyzing_signature = _file_signature(path)  # 분석 도중 원본이 바뀐 것도 드러나게 시작할 때 잰다
        self._analyzing_sevenths = bool(self.sevenths_var.get()) if getattr(self, "sevenths_var", None) is not None else True
        self.refresh_buttons()
        self.folder_btn.pack_forget()
        self.status_var.set("분석 시작… (곡 길이에 따라 수십 초 걸릴 수 있습니다)")
        self.clear()
        self.progress["value"] = 2
        threading.Thread(target=run_analysis,
                         args=(path, self.q, self._worker_result, self._analyzing_sevenths, self._cancel),
                         daemon=True).start()

    def cancel_analysis(self):
        if self.running:
            self._cancel.set()
            self.refresh_buttons()
            self.status_var.set("중단하는 중… 현재 단계가 끝나면 멈춥니다")

    STAGE_RE = re.compile(r"\[(\d)/6\]\s*(.+)")

    def poll_queue(self):
        self._poll_after_id = None
        try:
            self._drain_queues()
        finally:  # 처리 중 예외가 나도 화면 갱신이 멈추지 않게 한다
            if not self._closed:
                self._poll_after_id = self.root.after(100, self.poll_queue)

    def _drain_queues(self):
        try:
            self._on_update_result(self._update_results.get_nowait())
        except queue.Empty:
            pass
        while not self._closed:
            try:
                call = self._ui_calls.get_nowait()
            except queue.Empty:
                break
            call()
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
                        stage = m.group(2).split(": ")[0].strip()  # 파일 위치는 위에 이미 보인다
                        self.status_var.set(f"진행 중 ({step}/6) — {stage}")

    def finish(self):
        worker = getattr(self, "_worker_result", None)
        active = worker if worker is not None else self.result
        self._worker_result = None
        analyzed_path = getattr(self, "_analyzing_input", None) or self.last_input
        analyzed_sevenths = getattr(self, "_analyzing_sevenths", True)
        self._analyzing_input = None
        backup = getattr(self, "_backup_result", None)
        self._backup_result = None

        self.running = False
        if active.get("segments"):
            self.result = active
            self.result_input = analyzed_path
            self._result_id = getattr(self, "_result_id", 0) + 1
            if getattr(self, "text", None) is not None:
                try:
                    self._rendered_result_text = self.text.get("1.0", "end-1c")
                except tk.TclError:
                    self._rendered_result_text = ""
            note = ""
            if analyzed_path:
                note = self._record_recent_analysis(analyzed_path, self.result, analyzed_sevenths,
                                                    self._analyzing_signature)
            self._update_result_banner()
            self.progress["value"] = 100
            self.status_var.set(f"완료 — {note}" if note else
                                "완료 — 필요하면 문서, 이미지, MIDI로 저장하세요")
        else:
            if backup is not None:
                self.result, self.result_input, self._result_id, self._rendered_result_text = backup
                if getattr(self, "text", None) is not None and self._rendered_result_text:
                    self.clear()
                    self.append(self._rendered_result_text)
                self._update_result_banner()
                self.progress["value"] = 100
            else:
                self.result = active
                self._update_result_banner()
                self.progress["value"] = 0
            suffix = " (이전 분석 결과를 유지했습니다)" if backup is not None else ""
            if active.get("cancelled"):
                self.status_var.set(f"분석을 중단했습니다 — 다시 하려면 [{self._analyze_label()}]을 누르세요{suffix}")
            else:
                self.status_var.set(f"분석 실패 — [{self._analyze_label()}]으로 다시 시도할 수 있습니다{suffix}")
                raw = active.get("error") or "코드 구간을 찾지 못했습니다."
                cause, action = explain_failure(raw)
                failed_name = shorten_middle(os.path.basename(analyzed_path or ""), 40) or "선택한 파일"
                kind = "file-access" if "찾을 수 없습니다" in raw or "오디오 로드 실패" in raw else "other"
                summary = report_link.failure_summary(raw, cause)
                self.dialog("분석 실패", f"'{failed_name}' 파일을 분석하지 못했습니다",
                            f"예상 원인: {cause}\n\n해결 방법: {action}",
                            [("다시 시도", self.on_analyze), ("다른 파일 선택", self.pick_file),
                             ("문제 보내기", lambda k=kind, s=summary: self.send_report(k, s)), ("닫기", None)],
                            detail=raw)
        self.refresh_buttons()
        self._show_pending_update()

    # --- 내보내기 (사용자가 버튼을 눌렀을 때만 파일 생성) ---

    def _result_source(self):
        return getattr(self, "result_input", None) or self.last_input

    def _ask_save_path(self, title, ext, filetypes, source_path=None, initial_path=None):
        """저장 위치를 물어본다. 기본값: 음원 폴더 / 음원이름_chords.<ext> (덮어쓰기는 OS 창이 확인)"""
        if initial_path:
            initialdir = os.path.dirname(os.path.abspath(initial_path))
            initialfile = os.path.basename(initial_path)
        else:
            src = source_path or self._result_source()
            base = os.path.splitext(os.path.basename(src))[0]
            initialdir = os.path.dirname(os.path.abspath(src))
            if not os.path.isdir(initialdir):
                fallback = (getattr(self, "_state", None) or {}).get("last_dir") or ""
                initialdir = fallback if (fallback and os.path.isdir(fallback)) else str(pathlib.Path.home())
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
                         lambda path: analyze.write_report(snapshot_lines, path),
                         source_path=self._result_source())

    def export_image(self):
        segments = self.result.get("segments")
        if segments:
            snapshot_segments = list(segments)
            duration, source = self.result["duration"], self._result_source()
            key_label = _key_text(self.result)
            self._export("이미지", ".png", [("PNG 이미지", "*.png")],
                         lambda path: analyze.save_visualization(snapshot_segments, duration, source, path,
                                                                 key_label=key_label),
                         source_path=source)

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
        tempo, key = self.result.get("tempo", 0), self.result.get("key", "")
        self._export("MIDI", ".mid", [("MIDI 파일", "*.mid")],
                     lambda path: analyze.save_midi(snapshot_segments, path, tempo_bpm=tempo, key=key),
                     source_path=self._result_source())

    def _export(self, label, ext, filetypes, save, source_path=None, initial_path=None, snapshot=None):
        if self.busy or self._update_installing:
            return
        if snapshot is None:
            snapshot = {
                "input": source_path if source_path is not None else self._result_source(),
                "selected_input": self.last_input,
                "result_id": getattr(self, "_result_id", 0),
                "had_segments": bool(self.result.get("segments")),
            }
        path = self._ask_save_path(f"{label} 저장", ext, filetypes, snapshot["input"], initial_path)
        if not path:
            return
        problem = save_path_problem(path)
        if problem:
            self.status_var.set("저장 위치로 사용할 수 없습니다")
            self.dialog("저장 위치 확인", "이 위치에는 저장할 수 없습니다",
                        f"{problem}\n\n문서·바탕화면 같은 다른 폴더를 골라 주세요.", [("닫기", None)])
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
        expected_selected = snapshot.get("selected_input", snapshot["input"])
        same_song = (
            self._result_source() == snapshot["input"]
            and self.last_input == expected_selected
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
                "현재 곡을 저장하려면 아래쪽 저장 버튼을 다시 눌러 주세요.",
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
            before = {} if self.kit is None else {"before": self.status_label}  # 좁으면 단추 말고 글이 줄을 바꾼다
            self.folder_btn.pack(side="right", **before)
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

    def _get_update_prefs(self) -> ssak_update.UpdateAlertPrefs:
        prefs = getattr(self, "_update_prefs", None)
        return prefs if isinstance(prefs, ssak_update.UpdateAlertPrefs) else ssak_update.UpdateAlertPrefs()

    def _start_update_check(self, *, manual: bool = False):
        # 워커 스레드에서 Tk를 호출하지 않도록 큐로 전달한다.
        prefs = self._get_update_prefs()
        if manual:
            self.update_btn.config(state="disabled")
            ssak_update.check_for_update(
                APP_VERSION,
                VERSION_INFO_URL,
                lambda d: self._update_results.put({**d, "_manual": True}),
                prefs=prefs,
                manual=True,
            )
            return

        if not prefs.auto_check_enabled:
            # 시작 시 자동 확인을 꺼도 기존 사용 중지(killswitch) 확인을 위해
            # version.json에 한 번만 접속한다. 새 버전 알림·내려받기는 실행하지 않는다.
            ssak_update.check_for_update(
                APP_VERSION,
                VERSION_INFO_URL,
                lambda d: self._update_results.put({**d, "_manual": False, "_safety_only": True}),
                manual=True,
            )
            return

        self.update_btn.config(state="disabled")
        worker = ssak_update.check_for_update(
            APP_VERSION,
            VERSION_INFO_URL,
            lambda d: self._update_results.put({**d, "_manual": False}),
            prefs=prefs,
            manual=False,
        )
        if worker is None:
            self.update_btn.config(state="normal")

    def check_updates(self):
        if self._update_installing:
            return
        self._update_requested = True
        self.status_var.set("업데이트 확인 중…")
        self._start_update_check(manual=True)

    def _snooze_updates(self):
        try:
            self._update_prefs = _save_update_prefs(
                ssak_update.snooze_update_alerts, self._update_prefs_path, days=ssak_update.SNOOZE_DAYS)
            message = "7일 동안 업데이트 알림을 표시하지 않습니다"
        except OSError:
            self._update_prefs = dataclasses.replace(
                self._get_update_prefs(), snooze_until=time.time() + ssak_update.SNOOZE_DAYS * 86400.0)
            message = "알림 보류를 저장하지 못했습니다 — 다음에 실행하면 다시 알릴 수 있습니다"
        self._refresh_update_suppression_ui()
        self.status_var.set(message)

    def _skip_update_version(self, version: str):
        try:
            self._update_prefs = _save_update_prefs(ssak_update.skip_update_version, self._update_prefs_path, version)
            message = f"v{version} 버전 업데이트 알림을 건너뜁니다"
        except OSError:
            self._update_prefs = dataclasses.replace(self._get_update_prefs(), skipped_version=version)
            message = "버전 건너뛰기를 저장하지 못했습니다 — 다음에 실행하면 다시 알릴 수 있습니다"
        self._refresh_update_suppression_ui()
        self.status_var.set(message)

    def _snooze_and_cancel_update(self):
        self._update.cancel()
        self._snooze_updates()

    def _skip_and_cancel_update(self, version: str):
        self._update.cancel()
        self._skip_update_version(version)

    def _show_pending_update(self):
        if self.busy or getattr(self, "_active_dialog", None) is not None:
            return
        d, self._pending_update = self._pending_update, None
        if d:
            self._on_update_result(d)

    def _on_update_result(self, d):
        kind = d.get("kind")
        requested = bool(d.get("_manual", self._update_requested))
        safety_only = bool(d.get("_safety_only", False))

        if safety_only and kind != "killswitch":
            return

        if kind == "killswitch":
            self._killswitch = d
        elif (self._pending_update or {}).get("kind") == "killswitch":
            # 아직 보여 주지 못한 사용 중지 안내를 다른 결과가 덮지 않게 한다
            self._update_requested = False
            self.update_btn.config(state="normal")
            return
        elif kind in ("uptodate", "new_version", "manual_update", "force_update"):
            self._killswitch = None  # 서버가 새로 준 정보에 사용 중지가 없다

        prefs = self._get_update_prefs()
        if kind in ("new_version", "manual_update", "force_update", "killswitch"):
            if not ssak_update.should_show_update_alert(d, prefs, manual=requested):
                self._update_requested = False
                self.update_btn.config(state="normal")
                return

        if (self.busy or getattr(self, "_active_dialog", None) is not None) and kind != "uptodate" and (kind != "error" or requested):
            self._pending_update = d
            return
        self._update_requested = False
        self.update_btn.config(state="normal")

        if kind in ("new_version", "force_update"):
            self._last_update_info = dict(d)
            latest = str(d.get("latest") or "")
            if latest and in_app_update_available() and self._update.signed_result(latest) is None:
                # 서명된 목록이 이 버전을 가리키는지 먼저 조용히 본다. 만료·파일 없음이면 처음부터 '공식 릴리스 페이지 열기'로 안내한다.
                self._update.probe(latest, lambda r=dict(d): self._on_update_result(r))
                return
            if self._update.usable_for(latest):
                self._offer_update(d)
            else:
                heading = f"새 버전(v{latest})이 있습니다" if latest else "새 버전 확인이 필요합니다"
                self._manual_dialog("새 버전 안내", heading, d, manual=requested)
        elif kind == "manual_update":
            latest = d.get("latest")
            heading = f"새 버전(v{latest})이 있습니다" if latest else "새 버전 확인이 필요합니다"
            self._manual_dialog("새 버전 안내", heading, d, manual=requested)
        elif kind == "killswitch":
            self._manual_dialog("사용 중지 안내", "이 버전은 사용을 멈춰 주세요", d, manual=requested)
        elif kind == "error" and requested:  # 시작할 때의 연결 실패는 조용히 넘어간다 (오프라인 사용)
            self._manual_dialog("업데이트 확인 실패", "업데이트를 확인하지 못했습니다", d,
                                note=self._failure_note(), retry=True, manual=requested)
        elif kind == "uptodate" and requested:
            self.status_var.set(f"최신 버전입니다 (v{APP_VERSION})")

    def _failure_note(self) -> str:
        if self._killswitch is None:
            return "현재 앱은 계속 사용할 수 있습니다."
        return f"이 버전은 사용을 멈춰 주세요.\n{self._killswitch.get('message') or ''}".rstrip()

    def _manual_dialog(self, title, heading, d, note="", retry=False, manual=False):
        """원인 안내 + 공식 릴리스 페이지 + 알림 보류/건너뛰기 버튼. 허용 목록에 없는 주소면 링크 버튼을 숨긴다."""
        self.status_var.set(heading)
        parts = [d.get("message") or "자동으로 업데이트할 수 없습니다."]
        if d.get("required"):
            parts.insert(0, "지금 쓰는 버전은 지원이 종료되었습니다.")
        latest = d.get("latest")
        if latest:
            ver_line = f"버전: {APP_VERSION} → {latest}"
            tag = d.get("release_tag")
            if tag:
                ver_line += f" ({tag})"
            parts.append(ver_line)
        if d.get("kind") in ("manual_update", "new_version") and d.get("release_notes"):
            parts.append("달라진 점:\n" + d["release_notes"])
        if manual and d.get("kind") in ("manual_update", "new_version") and not d.get("required"):
            prefs = self._get_update_prefs()
            hints = []
            if prefs.is_snoozed():
                rem_days = max(1, math.ceil((prefs.snooze_until - time.time()) / 86400.0))
                hints.append(f"※ 현재 7일 알림 보류 중입니다 (약 {rem_days}일 남음).")
            if prefs.skipped_version and latest and prefs.skipped_version == str(latest).lstrip("vV"):
                hints.append(f"※ 이 버전({latest})은 건너뛰기로 설정되어 있습니다.")
            if not prefs.auto_check_enabled:
                hints.append("※ 시작 시 자동 업데이트 확인이 꺼져 있습니다.")
            if hints:
                parts.append("\n".join(hints))
        if note:
            parts.append(note)
        buttons = []
        url = newer_release_page(latest)
        if (url and d.get("kind") in ("new_version", "manual_update", "force_update", "install_error")
                and is_allowed_release_url(d.get("manual_url"))):
            parts.append("이 버전의 배포 페이지에서 제공되는 파일을 확인할 수 있습니다.")
            buttons.append(("공식 릴리스 페이지 열기", lambda u=url: self.visit(u)))
        if retry:
            buttons.append(("다시 시도", self.check_updates))
        if d.get("kind") in ("manual_update", "new_version") and not d.get("required") and latest:
            buttons.append(("7일 동안 안 보기", self._snooze_updates))
            buttons.append(("이 버전 건너뛰기", lambda v=str(latest): self._skip_update_version(v)))
        buttons.append(("닫기", None))
        self.dialog(title, heading, "\n\n".join(parts), buttons)

    # --- 앱 안 업데이트 (설치판 + 서명된 목록이 이 버전을 가리킬 때만) ---

    UPDATE_LABEL = "지금 업데이트"

    def _update_busy_reason(self) -> str:
        """분석하거나 저장하는 동안에는 받기도 설치도 시작하지 않는다. 이유와 다음에 할 일을 한 문장으로 돌려준다."""
        if self.running:
            return "분석하는 중이라 업데이트를 시작하지 않았어요. 분석이 끝난 뒤에 다시 눌러 주세요."
        if self.exporting:
            return "파일을 저장하는 중이라 업데이트를 시작하지 않았어요. 저장이 끝난 뒤에 다시 눌러 주세요."
        token = self._last_recent_save  # 저장 스레드는 앱이 끝날 때까지 살아 있으므로 마지막 저장이 끝났는지로 본다
        if token is not None and not token["done"].is_set():
            return "분석 결과를 저장하는 중이라 업데이트를 시작하지 않았어요. 잠시 뒤에 다시 눌러 주세요."
        return ""

    def _save_for_update(self) -> bool:
        """설치 프로그램을 띄우기 전에 창 위치와 앱 설정을 저장한다. 저장하지 못하면 False (업데이트를 멈추고 앱을 켜 둔다)."""
        self.stop_listening(update_ui=False)
        try:
            self._capture_window_geometry()
            if getattr(self, "sevenths_var", None) is not None:
                self._state["use_sevenths"] = bool(self.sevenths_var.get())
            if getattr(self, "listen_volume", None) is not None:
                self._state["ep_volume"] = int(self.listen_volume.get())
        except (tk.TclError, ValueError):
            pass
        return bool(self._save_state())

    def _show_update_refused(self, reason: str):
        self.status_var.set(reason)
        self.dialog("업데이트를 시작하지 않았어요", "지금은 업데이트할 수 없어요", reason, [("확인", None)])

    def _offer_update(self, d):
        """새 버전 안내 + '지금 업데이트' (설치판 · 서명 확인됨)."""
        latest = str(d.get("latest") or "")
        parts = [f"버전: {APP_VERSION} → {latest}"]
        if d.get("release_notes"):
            parts.append("달라진 점:\n" + str(d["release_notes"]))
        parts.append("새 설치 파일을 받아 게시자 서명을 확인한 뒤 설치합니다. 설치하는 동안 앱이 닫혔다가 다시 열려요. "
                     "최근 분석 결과와 설정은 그대로예요.")
        buttons = [("나중에", None)]
        if latest and not d.get("required"):
            buttons.append(("7일 동안 안 보기", self._snooze_updates))
            buttons.append(("이 버전 건너뛰기", lambda v=latest: self._skip_update_version(v)))
        buttons.append((self.UPDATE_LABEL, lambda v=latest: self._begin_update(v)))
        self.status_var.set(f"새 버전(v{latest})이 있어요")
        self.dialog("새 버전 안내", f"새 버전(v{latest})이 있습니다", "\n\n".join(parts), buttons)

    def _begin_update(self, latest: str):
        self.stop_listening()
        reason = self._update.start(latest)
        if reason:
            self._show_update_refused(reason)
            return
        self._update_target = latest
        self.update_btn.config(state="disabled")
        self.status_var.set(f"v{latest} 업데이트 파일을 확인하는 중…")

    def _on_update_flow_state(self, state: str, info: dict):
        if self._closed:
            return
        label = f"v{self._update_target}" if self._update_target else "새 버전"
        if state == "checking":
            self.status_var.set(f"{label} 업데이트 파일을 확인하는 중…")
        elif state == "downloading":
            total = int(info.get("total") or 0)
            pct = int(int(info.get("done") or 0) * 100 / total) if total > 0 else 0
            self.status_var.set(f"{label} 내려받는 중 {pct}%  (내려받는 동안에는 앱을 그대로 쓸 수 있어요)")
        elif state == "ready":
            self.update_btn.config(state="normal")
            self._show_ready_dialog(info)
        elif state == "installing":
            self.stop_listening(update_ui=False)
            self._update_installing = True
            self.status_var.set("설치 프로그램을 여는 중입니다…")
        elif state == "handed_off":
            # 설치 프로그램이 떠 있는 것을 확인했다. 설정은 설치 전에 저장했으므로 확인창 없이 닫는다.
            self.stop_listening(update_ui=False)
            self._cleanup_resources()
            self._closed = True
            self.root.destroy()
        elif state == "cancelled":
            self.update_btn.config(state="normal")
            self.status_var.set("업데이트를 취소했어요")
        elif state == "failed":
            self._update_installing = False
            self.update_btn.config(state="normal")
            code = str(info.get("code") or "unknown")
            if code == "changed":
                self._update.forget_signed()
                self.check_updates()
                return
            last_info = self._last_update_info or {}
            message = str(info.get("message") or "업데이트를 마치지 못했어요.")
            self._manual_dialog("업데이트 보류", "업데이트를 설치하지 못했습니다",
                                {"message": message, "manual_url": last_info.get("manual_url"),
                                 "latest": last_info.get("latest"), "kind": "install_error"},
                                note=self._failure_note(), retry=True)

    def _show_ready_dialog(self, info):
        d = getattr(self, "_last_update_info", None) or {}
        parts = []
        if d.get("latest"):
            parts.append(f"버전: {APP_VERSION} → {d['latest']}")
        if d.get("release_notes"):
            parts.append("달라진 점:\n" + str(d["release_notes"]))
        parts.append(str(info.get("blocked") or "공식 배포 파일인지 확인을 마쳤습니다. 앱이 닫혔다가 새 버전으로 다시 열립니다.\n"
                         "최근 분석 결과와 설정은 자동으로 유지됩니다."))
        buttons = [("나중에", self._update.cancel)]
        if d.get("latest") and not d.get("required"):
            buttons.append(("7일 동안 안 보기", self._snooze_and_cancel_update))
            buttons.append(("이 버전 건너뛰기", lambda v=str(d["latest"]): self._skip_and_cancel_update(v)))
        buttons.append((self.INSTALL_LABEL, self._install_update))
        self.dialog("업데이트 준비 완료", "새 버전으로 업데이트할까요?", "\n\n".join(parts), buttons,
                    on_close=self._update.cancel)

    def _install_update(self):
        self.stop_listening()
        reason = self._update.confirm_install()
        if reason:
            self._show_update_refused(reason)
            # 설치를 시작하지 못했으면(분석 중 등) 받아 둔 파일은 그대로다. 안내를 닫은 뒤 같은 '업데이트 준비 완료' 창을 다시 보여 준다.
            self._show_ready_dialog(self._update.last_info)
            return
        self.status_var.set("업데이트를 적용하는 중입니다…")

    def _announce_update_outcome(self):
        """지난 앱 안 업데이트 시도의 결과를 한 번 알린다(설치판일 때만, 시도 기록이 있을 때만)."""
        outcome = self._update.announce_outcome()
        if outcome == "done":
            self.status_var.set(f"v{APP_VERSION}으로 업데이트했어요. 최근 분석 결과와 설정은 그대로예요.")
        elif outcome == "unfinished":
            version = self._update.unfinished
            self._update_target = version
            self.status_var.set(f"v{version} 업데이트가 끝나지 않았어요")
            buttons = [("나중에", None)]
            url = newer_release_page(version)
            if url:
                buttons.append(("공식 릴리스 페이지 열기", lambda: self.visit(url)))
            buttons.append(("다시 설치하기", self._resume_update))
            self.root.after(0, lambda: self.dialog(
                "업데이트가 끝나지 않았어요", f"v{version} 설치가 도중에 멈췄어요",
                "받아 둔 설치 파일로 다시 설치할 수 있어요. 설치하는 동안 앱이 닫혔다가 다시 열려요. "
                "최근 분석 결과와 설정은 그대로예요.", buttons))

    def _resume_update(self):
        self.stop_listening()
        reason = self._update.resume()
        if reason:
            self._show_update_refused(reason)
            return
        self._update_installing = True
        self.status_var.set("설치 프로그램을 여는 중입니다…")
        self.root.after(0, self._quit_for_update)

    def _quit_for_update(self):
        if self._closed:
            return
        self.stop_listening(update_ui=False)
        self._cleanup_resources()
        self._closed = True
        self.root.destroy()


def main():
    ui_kit.prepare_process()
    config_dir = default_config_dir()
    analyze.app_cache_dir = str(config_dir / "numba-cache")
    cli_files = [a for a in sys.argv[1:] if not a.startswith("-") or os.path.isfile(a)]
    instance = SingleInstance()
    root = tk.Tk()
    root.withdraw()  # 다 만든 뒤에 보여 준다
    if not instance.acquire():
        if not send_to_running_instance(config_dir, cli_files):
            ui_kit.show_notice(root, "이미 열려 있습니다",
                               "작업 표시줄에서 열려 있는 창을 선택한 뒤 [음원 열기]로 파일을 불러와 주세요.")
        root.destroy()
        return
    ui_kit.set_window_icon(root)
    App(root, config_dir=config_dir, startup_files=cli_files)
    root.deiconify()
    try:
        root.mainloop()
    finally:
        instance.release()


if __name__ == "__main__":
    main()
