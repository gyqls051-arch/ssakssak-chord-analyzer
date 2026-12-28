#!/usr/bin/env python3
"""
음원 코드 진행 / 조성(스케일) 분석기

librosa 기반으로 mp3/wav 파일을 분석해서 대략적인 코드 진행과 조성을 추출한다.

파이프라인 (FMP 교과서 + librosa 공식 예제의 표준 기법):
  1. 하모닉/퍼커시브 분리 (margin=8 강화 분리)
  2. CQT 크로마그램 추출
  3. nn_filter(비국소 필터) + median filter 로 크로마 노이즈 억제
  4. 비트 단위 크로마 집계
  5. 코드 템플릿 코사인 유사도 → softmax 확률화
  6. Viterbi(HMM) 디코딩으로 시퀀스 스무딩
  7. Krumhansl-Schmuckler 프로파일로 조성 추정

※ 참고용 근사치입니다. 디스토션 기타, 신스 레이어가 많은 밴드 음악은 정확도가
   떨어질 수 있습니다. 정밀한 채보를 대체할 수 없습니다.
"""

import argparse
import contextlib
import os
import pickle
import secrets
import sys
import tempfile
import threading

import numpy as np
import scipy.ndimage
import scipy.signal
import librosa

from chord_names import NOTE_NAMES, confidence_label, key_name, pitch_class, respell_chord, split_root

# Windows 콘솔(cp949 등)에서 한글이 깨지지 않도록 UTF-8로 강제 설정
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

SUPPORTED_EXTS = (".mp3", ".wav", ".flac", ".ogg")

# 코드/비트 분석은 22050Hz면 충분하고(librosa 기본 분석 레이트),
# 고차 하모닉이 크로마에 추가되지 않아 오히려 잡음이 줄 수 있다.
# 네이티브 44.1/48kHz 대비 STFT·CQT·HPSS 비용이 절반으로 준다.
ANALYSIS_SAMPLE_RATE = 22050
# CQT 크로마의 가장 높은 음(약 4.2kHz)이 담기는 최저 샘플레이트. 8kHz 전화 녹음은 이보다 낮아 올려서 분석한다.
MIN_CHROMA_SAMPLE_RATE = 11025

# ---------------------------------------------------------------------------
# numba 캐시 — 쓸 수 있을 때만 쓴다
# ---------------------------------------------------------------------------

_CACHE_SETUP_LOCK = threading.Lock()
_cache_setup_done = False

# 앱이 정해 주는 캐시 폴더 (gui.main 이 설정 폴더 안으로 정한다). None 이면 numba 가 고른다.
app_cache_dir = None


def make_numba_cache_optional():
    """numba 컴파일 캐시를 저장할 수 없는 PC에서도 분석이 되게 한다.

    librosa 는 함수마다 캐시 폴더를 요구해서, 쓸 수 있는 폴더가 하나도 없으면 불러오는 순간
    RuntimeError 가 나고, 폴더는 있는데 파일만 못 만들면 tempfile 이 거의 끝없이 다시 시도한다.
    캐시는 속도를 위한 것이므로 못 쓰면 메모리에서 컴파일만 한다 (첫 분석이 느려질 뿐이다).
    numba 를 불러오는 데 시간이 걸려 앱 시작이 아니라 첫 분석 직전에 부른다.

    app_cache_dir 이 정해져 있으면 그 안에만 저장한다. numba 는 캐시 폴더 이름을 소스 경로로 짓는데,
    실행 파일은 켤 때마다 다른 임시 폴더에 풀리므로 그대로 두면 매번 새 폴더가 쌓이고 다시 쓰지도 못한다.
    """
    global _cache_setup_done
    with _CACHE_SETUP_LOCK:
        if _cache_setup_done:
            return
        import contextlib
        from numba.core import caching

        def ensure_cache_path(self):
            path = self.get_cache_path()
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, f".probe-{secrets.token_hex(8)}")
            os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            os.unlink(probe)

        class NoCacheLocator(caching._CacheLocator):
            """다른 위치를 모두 못 쓸 때의 마지막 후보: 읽을 것도 저장할 곳도 없다."""

            def __init__(self, py_func, py_file):
                self._py_file = py_file
                self._lineno = py_func.__code__.co_firstlineno

            def ensure_cache_path(self):
                raise PermissionError("numba 캐시를 저장할 수 있는 폴더가 없습니다")

            def get_cache_path(self):
                return os.path.join(tempfile.gettempdir(), "ssakssak-chord-no-cache")

            def get_source_stamp(self):
                return 0

            def get_disambiguator(self):
                return str(self._lineno)

            @classmethod
            def from_function(cls, py_func, py_file):
                return cls(py_func, py_file)

        class AppCacheLocator(caching.UserWideCacheLocator):
            """소스 경로 대신 모듈 이름으로 폴더를 정해 다음 실행에서도 같은 캐시를 찾는다.

            실행 파일이 바뀌면 numba 가 표식(get_source_stamp)을 보고 같은 자리에 새로 쓴다.
            """

            def __init__(self, py_func, py_file):
                self._py_file = py_file
                self._lineno = py_func.__code__.co_firstlineno
                self._cache_path = os.path.join(app_cache_dir, py_func.__module__)

        @contextlib.contextmanager
        def ignore_cache_errors(self):
            # 디스크가 찼거나 캐시 파일이 깨졌어도 새로 컴파일하면 된다
            try:
                yield
            except (OSError, EOFError, pickle.UnpicklingError):
                pass

        caching._CacheLocator.ensure_cache_path = ensure_cache_path
        caching.Cache._guard_against_spurious_io_errors = ignore_cache_errors
        # 앱 폴더를 못 쓸 때 numba 기본 위치로 넘어가면 거기에 다시 쌓이므로 캐시 없이 돈다
        usual = [AppCacheLocator] if app_cache_dir else caching.CacheImpl._locator_classes
        caching.CacheImpl._locator_classes = [*usual, NoCacheLocator]
        _cache_setup_done = True


# ---------------------------------------------------------------------------
# 코드 템플릿
# ---------------------------------------------------------------------------

# quality 접미사 → 인터벌(반음). 트라이어드가 기본, --sevenths 시 7th 3종 추가.
TRIAD_QUALITIES = {
    "": (0, 4, 7),     # major
    "m": (0, 3, 7),    # minor
}
SEVENTH_QUALITIES = {
    "maj7": (0, 4, 7, 11),
    "7": (0, 4, 7, 10),
    "m7": (0, 3, 7, 10),
}

NO_CHORD = "N.C."


def build_templates(use_sevenths: bool):
    """코드 이름 리스트와 L2 정규화된 템플릿 행렬 (n_chords, 12)을 만든다."""
    qualities = dict(TRIAD_QUALITIES)
    if use_sevenths:
        qualities.update(SEVENTH_QUALITIES)

    names = []
    rows = []
    for root in range(12):
        for suffix, intervals in qualities.items():
            vec = np.zeros(12)
            for iv in intervals:
                vec[(root + iv) % 12] = 1.0
            names.append(f"{NOTE_NAMES[root]}{suffix}")
            rows.append(vec / np.linalg.norm(vec))
    return names, np.array(rows)


def split_chord_name(chord_name: str):
    """코드 이름을 (루트, 접미사)로 분리. 'C#m' → ('C#', 'm').

    플랫 이름도 읽는다. 'Bbm' → ('Bb', 'm').
    """
    if not chord_name or chord_name == NO_CHORD:
        return None, None
    return split_root(chord_name)


# ---------------------------------------------------------------------------
# 조성(키) 추정 — Krumhansl-Schmuckler
# ---------------------------------------------------------------------------

KS_MAJOR_PROFILE = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
)
KS_MINOR_PROFILE = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
)


def estimate_key(chroma_mean: np.ndarray):
    """곡 전체 평균 크로마와 24개 키 프로파일을 비교해 (키, confidence, 점수표) 반환."""
    major = KS_MAJOR_PROFILE / np.linalg.norm(KS_MAJOR_PROFILE)
    minor = KS_MINOR_PROFILE / np.linalg.norm(KS_MINOR_PROFILE)
    chroma_norm = chroma_mean / (np.linalg.norm(chroma_mean) + 1e-9)

    scores = {}
    for root in range(12):
        scores[key_name(root, "Major")] = float(np.dot(chroma_norm, np.roll(major, root)))
        scores[key_name(root, "Minor")] = float(np.dot(chroma_norm, np.roll(minor, root)))

    best_key = max(scores, key=scores.get)
    sorted_scores = sorted(scores.values(), reverse=True)
    gap = sorted_scores[0] - sorted_scores[1]
    confidence = max(0.0, min(1.0, scores[best_key] * 0.5 + gap * 2.0))
    return best_key, confidence, scores


RELATIVE_KEY_MAX_GAP = 0.06    # 나란한조와 점수 차가 이보다 작으면 둘 다 보여 준다


def ambiguous_relative_key(best_key: str, scores: dict) -> str:
    """나란한조(같은 음을 쓰는 장조·단조)의 점수가 비슷하면 그 이름, 아니면 빈 문자열.

    C-Am-F-G 처럼 두 조가 같은 코드를 쓰면 음 분포만으로는 으뜸음을 가릴 수 없다.
    """
    root, quality = best_key.split(" ")
    shift, other = (9, "Minor") if quality == "Major" else (3, "Major")
    relative = key_name(pitch_class(root) + shift, other)
    return relative if scores[best_key] - scores[relative] < RELATIVE_KEY_MAX_GAP else ""


def key_signature(key: str):
    """조표를 (개수, 1=샵/-1=플랫, 0=장조/1=단조)로 반환. 나란한조는 조표가 같다."""
    root, quality = key.split(" ")
    major_root = (pitch_class(root) + (3 if quality == "Minor" else 0)) % 12
    sharps = major_root * 7 % 12
    count, kind = (sharps, 1) if sharps <= 6 else (12 - sharps, -1)
    return count, kind, int(quality == "Minor")


# ---------------------------------------------------------------------------
# 크로마 추출 (강화 파이프라인)
# ---------------------------------------------------------------------------

def extract_enhanced_chroma(y: np.ndarray, sr: int) -> np.ndarray:
    """librosa 공식 예제의 3단계 강화 크로마.

    1) margin=8 하모닉 분리  2) CQT 크로마  3) nn_filter + median filter
    """
    make_numba_cache_optional()
    y_harm = librosa.effects.harmonic(y=y, margin=8)
    chroma = librosa.feature.chroma_cqt(y=y_harm, sr=sr)
    # 비국소 필터: 비슷한 프레임끼리 중앙값 집계 → 지나가는 음/희소 노이즈 제거
    chroma_filt = np.minimum(
        chroma,
        librosa.decompose.nn_filter(chroma, aggregate=np.median, metric="cosine"),
    )
    # 수평(시간축) 미디언 필터로 국소 불연속 억제
    return scipy.ndimage.median_filter(chroma_filt, size=(1, 9))


# ---------------------------------------------------------------------------
# 비트 그리드
# ---------------------------------------------------------------------------

FALLBACK_GRID_SEC = 0.5    # 비트 검출 실패 시 균등 그리드 간격
MAX_BEAT_INTERVAL = 1.5    # 비트 간격이 이보다 크면(BPM<40) 신뢰 불가로 판단


def _localmax_mask(x: np.ndarray) -> np.ndarray:
    if len(x) < 2:
        return np.zeros(len(x), dtype=bool)
    mask = np.zeros(len(x), dtype=bool)
    if len(x) > 2:
        mask[1:-1] = (x[1:-1] > x[:-2]) & (x[1:-1] >= x[2:])
    mask[-1] = x[-1] > x[-2]
    return mask


def _track_beats_dp(onset_envelope: np.ndarray, bpm: float, frame_rate: float,
                    tightness: float = 100.0, trim: bool = True) -> np.ndarray:
    onset_envelope = np.asarray(onset_envelope, dtype=np.float64)
    if len(onset_envelope) == 0 or not onset_envelope.any() or bpm <= 0:
        return np.array([], dtype=int)

    frames_per_beat = max(1, int(round(frame_rate * 60.0 / bpm)))
    norm = onset_envelope / (onset_envelope.std(ddof=1) + np.finfo(onset_envelope.dtype).tiny)
    offsets = np.arange(-frames_per_beat, frames_per_beat + 1)
    window = np.exp(-0.5 * (offsets * 32.0 / frames_per_beat) ** 2)
    localscore = np.convolve(norm, window, mode="same")

    if len(localscore) == 0 or localscore.max() <= 0:
        return np.array([], dtype=int)

    score_thresh = 0.01 * localscore.max()
    backlink = np.full(len(localscore), -1, dtype=np.int64)
    cumscore = np.zeros(len(localscore), dtype=np.float64)
    first_beat = True
    nearest = int(round(frames_per_beat / 2.0))
    # 앞 비트까지의 거리(가까운 것부터)에 따른 감점. 파이썬 반복으로 매번 계산하면 192kHz 음원에서 1분 넘게 걸린다
    with np.errstate(divide="ignore"):
        penalty = tightness * (np.log(np.arange(nearest, 2 * frames_per_beat + 1)) - np.log(frames_per_beat)) ** 2

    for i, score_i in enumerate(localscore):
        best_score = -np.inf
        beat_location = -1
        start = i - nearest
        if start >= 0:
            previous = cumscore[max(0, i - 2 * frames_per_beat):start + 1][::-1]
            scores = previous - penalty[:len(previous)]
            best = int(np.argmax(scores))
            if scores[best] > best_score:
                best_score = scores[best]
                beat_location = start - best

        if beat_location >= 0:
            cumscore[i] = score_i + best_score
        else:
            cumscore[i] = score_i

        if first_beat and score_i < score_thresh:
            backlink[i] = -1
        else:
            backlink[i] = beat_location
            first_beat = False

    localmax = _localmax_mask(cumscore)
    localmax_scores = cumscore[localmax]
    threshold = 0.5 * np.median(localmax_scores) if len(localmax_scores) else -np.inf
    tail = len(cumscore) - 1
    for n in range(len(cumscore) - 1, -1, -1):
        if localmax[n] and cumscore[n] >= threshold:
            tail = n
            break

    beats = np.zeros(len(localscore), dtype=bool)
    n = tail
    while n >= 0:
        beats[n] = True
        n = backlink[n]

    beat_scores = localscore[beats]
    if len(beat_scores):
        width = np.hanning(5)
        smooth = np.convolve(beat_scores, width)[
            len(width) // 2:len(localscore) + len(width) // 2
        ]
        if trim and len(smooth):
            beat_threshold = 0.5 * float(np.sqrt(np.mean(smooth ** 2)))
        else:
            beat_threshold = 0.0
    else:
        beat_threshold = 0.0

    n = 0
    while n < len(localscore) and localscore[n] <= beat_threshold:
        beats[n] = False
        n += 1
    n = len(localscore) - 1
    while n >= 0 and localscore[n] <= beat_threshold:
        beats[n] = False
        n -= 1

    return np.flatnonzero(beats)


# 빠르기 추정기는 120 BPM 근처를 선호해 180 을 90 으로, 80 을 160 으로 잡는 일이 많다.
# 코드는 보통 한 마디(4박)마다 바뀌므로, 추정값의 배수와 코드 길이에서 얻은 빠르기를 후보로 놓고
# 코드 길이 · 저음(킥) 주기 · 흔한 빠르기를 함께 보아 고른다.
# 값은 60~200 BPM 합성 음원(리듬 14종, 3박자 포함)으로 맞췄다.
TEMPO_MIN, TEMPO_MAX = 55.0, 210.0
TEMPO_RATIOS = (1 / 3, 1 / 2, 2 / 3, 1, 4 / 3, 3 / 2, 2, 3)
TEMPO_CENTER = 125.0           # 흔한 빠르기의 중심. 한 옥타브 벗어나면 0.5점 감점
CHORD_BEATS_SCORE = {1: 0.1, 2: 0.6, 3: 0.7, 4: 1.0, 6: 0.9, 8: 0.8, 12: 0.4, 16: 0.5}
CHORD_FIT_WEIGHT = 3.0
CHORD_FIT_MIN = 0.4            # 코드 길이가 어느 후보와도 안 맞으면 원래 추정을 그대로 쓴다
CHORD_TIME_SIGMA = 0.06        # 코드가 바뀐 시각의 오차(초)
BUSY_BASS_PENALTY = 1.0        # 반 박마다 킥이 나오면 후보가 너무 느리다
SLOW_BASS_PENALTY = 4.0        # 킥 주기가 두 박이 아니라 네 박이면 후보가 너무 빠르다
SLOW_BASS_MARGIN = 0.1         # 코드마다 베이스 음이 달라 생기는 차이는 무시한다
ONSET_SUPPORT_MIN = 0.1        # 그 간격으로 소리가 시작되지 않으면 더 빠르게 바꾸지 않는다
TEMPO_KEEP_BONUS = 0.4         # 근거가 비슷하면 원래 추정을 바꾸지 않는다


def chord_durations(chroma: np.ndarray, frame_rate: float) -> np.ndarray:
    """비트와 무관하게 약 0.1초 격자에서 잰 코드 길이(초) 목록."""
    step = max(1, int(round(0.093 * frame_rate)))
    edges = np.unique(np.append(np.arange(0, chroma.shape[1], step), chroma.shape[1]))
    if len(edges) < 3:
        return np.array([])
    names, templates = build_templates(use_sevenths=False)
    prob = chord_probabilities(aggregate_chroma(chroma, edges), templates)
    states = librosa.sequence.viterbi_discriminative(
        prob, librosa.sequence.transition_loop(len(names), SELF_TRANSITION))
    changes = np.flatnonzero(np.diff(states)) + 1
    return np.diff(edges[np.concatenate([[0], changes, [len(states)]])]) / frame_rate


def _autocorrelation(x: np.ndarray) -> np.ndarray:
    """지연(프레임)별 정규화 자기상관. 큰 소리 몇 번이 좌우하지 않게 위를 자른다."""
    x = np.minimum(x, 3 * x.mean())
    x = x - x.mean()
    n = len(x)
    corr = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * n)) ** 2)[:n] / np.arange(n, 0, -1)
    return corr / corr[0] if corr[0] > 0 else np.zeros(n)


def _peak_near(corr: np.ndarray, lag: float) -> float:
    center, reach = int(lag), max(1, int(lag * 0.02))
    if center + reach + 2 >= len(corr):
        return 0.0
    return max(0.0, float(corr[max(0, center - reach):center + reach + 2].max()))


def _snap_lag(corr: np.ndarray, lag: float) -> float:
    """지연을 ±3% 안의 자기상관 봉우리로 옮긴다. 봉우리가 없으면 그대로 둔다."""
    reach = max(2.0, lag * 0.03)
    low, high = int(lag - reach), int(lag + reach) + 1
    if low < 1 or high + 1 >= len(corr):
        return lag
    i = low + int(np.argmax(corr[low:high + 1]))
    left, mid, right = corr[i - 1:i + 2]
    if mid <= 0 or mid < left or mid < right:
        return lag
    curve = left - 2 * mid + right
    return i + (0.5 * (left - right) / curve if curve < 0 else 0.0)


def choose_tempo(tempo: float, onset_envelope: np.ndarray, bass_onsets: np.ndarray,
                 frame_rate: float, durations: np.ndarray) -> float:
    """추정 빠르기의 절반·두 배 등 후보 가운데 코드 길이와 저음 주기에 가장 맞는 것을 고른다."""
    if tempo <= 0 or len(durations) < 4:
        return tempo
    median = np.median(durations)
    typical = durations[np.abs(durations - median) < 0.15]
    chord_sec = float(typical.mean()) if len(typical) else np.inf  # 2초·4초 반반처럼 대표 길이가 없으면 후보에서 뺀다
    onset_corr = _autocorrelation(onset_envelope)
    bass_corr = _autocorrelation(bass_onsets)
    weights = np.minimum(durations, 8.0)

    best, best_score, best_fit = tempo, -np.inf, 0.0
    for candidate in [tempo * r for r in TEMPO_RATIOS] + [60.0 * n / chord_sec for n in (2, 4, 8)]:
        if not TEMPO_MIN <= candidate <= TEMPO_MAX:
            continue
        lag = _snap_lag(onset_corr, 60.0 * frame_rate / candidate)
        candidate = 60.0 * frame_rate / lag
        if candidate > tempo * 1.03 and _peak_near(onset_corr, lag) < ONSET_SUPPORT_MIN:
            continue
        period = 60.0 / candidate
        beats = np.maximum(1, np.round(durations / period))
        miss = durations - beats * period
        value = np.array([CHORD_BEATS_SCORE.get(int(n), 0.1) for n in beats])
        fit = float((value * np.exp(-0.5 * (miss / CHORD_TIME_SIGMA) ** 2) * weights).sum() / weights.sum())
        score = (
            CHORD_FIT_WEIGHT * fit
            - 0.5 * np.log2(candidate / TEMPO_CENTER) ** 2
            - BUSY_BASS_PENALTY * _peak_near(bass_corr, lag / 2)
            - SLOW_BASS_PENALTY * max(
                0.0, _peak_near(bass_corr, lag * 4) - _peak_near(bass_corr, lag * 2) - SLOW_BASS_MARGIN)
            + (TEMPO_KEEP_BONUS if abs(candidate / tempo - 1) < 0.03 else 0.0)
        )
        best_fit = max(best_fit, fit)
        if score > best_score:
            best, best_score = candidate, score
    return best if best_fit >= CHORD_FIT_MIN else tempo


def refine_tempo(beat_times: np.ndarray, tempo: float) -> float:
    """찾은 비트들에 직선을 맞춰 빠르기를 다듬는다.

    자기상관으로 잰 빠르기는 1% 안팎 어긋나서(150 → 152), 그대로 MIDI 에 쓰면
    뒤로 갈수록 코드가 한 박씩 밀린다.
    """
    if len(beat_times) < 8 or tempo <= 0:
        return tempo
    steps = np.diff(beat_times)
    index = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(steps / np.median(steps))))])
    refined = 60.0 / np.polyfit(index, beat_times, 1)[0]
    return float(refined) if abs(refined / tempo - 1) < 0.04 else tempo


def compute_beat_frames(y: np.ndarray, sr: int, n_frames: int, hop_length: int = 512,
                        out_sr: int = None, chroma: np.ndarray = None):
    """비트 경계 프레임 인덱스와 BPM을 반환. 검출 실패 시 균등 그리드로 대체.

    y 는 원본(네이티브) 샘플레이트 신호여야 한다. 클릭/드럼 과도응답은 고역 에너지에
    크게 의존하므로 다운샘플링 후에는 약해져 템포 옥타브 오류가 생길 수 있다.
    out_sr 을 주면 반환 프레임 인덱스만 out_sr/hop_length 그리드(크로마 그리드)로
    변환하고, 비트 추적 자체는 항상 네이티브 레이트에서 수행한다.
    n_frames 와 반환 인덱스는 out_sr 그리드 기준이다.
    chroma(out_sr 그리드)를 주면 코드 길이를 근거로 절반·두 배 빠르기 오류를 바로잡는다.
    """
    if out_sr is None:
        out_sr = sr
    make_numba_cache_optional()
    mel = librosa.feature.melspectrogram(y=y, sr=sr, hop_length=hop_length)
    onset_envelope = librosa.onset.onset_strength(
        S=librosa.power_to_db(mel), sr=sr, hop_length=hop_length, aggregate=np.median
    )
    if onset_envelope.any():
        tempo = librosa.feature.tempo(
            onset_envelope=onset_envelope, sr=sr, hop_length=hop_length
        )
        tempo_val = float(np.atleast_1d(tempo)[0])
        if chroma is not None:
            bass_bins = librosa.mel_frequencies(n_mels=len(mel), fmin=0, fmax=sr / 2) < 200
            bass = np.sqrt(mel[bass_bins].sum(axis=0))
            tempo_val = choose_tempo(
                tempo_val, onset_envelope, np.maximum(0, np.diff(bass, prepend=bass[:1])),
                float(sr) / hop_length, chord_durations(chroma, float(out_sr) / hop_length),
            )
        beat_frames = _track_beats_dp(
            onset_envelope, tempo_val, float(sr) / hop_length
        )
    else:
        tempo_val = 0.0
        beat_frames = np.array([], dtype=int)
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop_length)

    unreliable = (
        len(beat_times) < 4
        or tempo_val <= 0
        or (len(beat_times) >= 2 and np.median(np.diff(beat_times)) > MAX_BEAT_INTERVAL)
    )
    if unreliable:
        duration = librosa.frames_to_time(n_frames, sr=out_sr, hop_length=hop_length)
        grid_times = np.arange(0, duration, FALLBACK_GRID_SEC)
        beat_frames = librosa.time_to_frames(grid_times, sr=out_sr, hop_length=hop_length)
        tempo_val = 0.0
    else:
        tempo_val = refine_tempo(beat_times, tempo_val)
        if out_sr != sr:
            beat_frames = librosa.time_to_frames(beat_times, sr=out_sr, hop_length=hop_length)

    boundaries = np.unique(np.clip(
        np.concatenate([[0], np.atleast_1d(beat_frames), [n_frames]]), 0, n_frames
    )).astype(int)
    return boundaries, tempo_val


HALF_BEAT_BELOW_BPM = 110.0    # 이보다 느리면 반 박 단위로 코드를 읽는다


def halve_segments(boundaries: np.ndarray) -> np.ndarray:
    """구간마다 가운데 경계를 하나씩 넣는다. 느린 곡에서 두 박짜리 코드가 옆 코드에 묻히지 않게 한다."""
    middles = (boundaries[:-1] + boundaries[1:]) // 2
    return np.unique(np.concatenate([boundaries, middles]))


def aggregate_chroma(chroma: np.ndarray, boundaries: np.ndarray) -> np.ndarray:
    """경계 프레임 사이 구간별 평균 크로마 (12, n_segments)."""
    cols = []
    for s, e in zip(boundaries[:-1], boundaries[1:]):
        cols.append(chroma[:, s:e].mean(axis=1) if e > s else np.zeros(12))
    return np.array(cols).T


# ---------------------------------------------------------------------------
# 코드 인식 — 템플릿 매칭 + Viterbi 디코딩
# ---------------------------------------------------------------------------

SOFTMAX_GAMMA = 12.0       # 유사도 → 확률 변환 시 첨예도
SELF_TRANSITION = 0.9      # Viterbi 자기유지 확률 (높을수록 코드 변화에 보수적)
ENERGY_THRESHOLD = 1e-4    # 이보다 약한 구간은 N.C.(무화음) 처리


def chord_probabilities(seg_chroma: np.ndarray, templates: np.ndarray) -> np.ndarray:
    """구간별 크로마 → 코드 사후확률 (n_chords, n_segments). 열 합 = 1."""
    norms = np.linalg.norm(seg_chroma, axis=0, keepdims=True)
    unit = seg_chroma / np.maximum(norms, 1e-9)
    sim = templates @ unit                      # (n_chords, T), 값 범위 [0, 1]
    logits = SOFTMAX_GAMMA * sim
    logits -= logits.max(axis=0, keepdims=True)  # 수치 안정화
    prob = np.exp(logits)
    return prob / prob.sum(axis=0, keepdims=True)


def decode_chords(seg_chroma: np.ndarray, names, templates: np.ndarray):
    """Viterbi 디코딩으로 구간별 코드 라벨을 결정. 무음 구간은 N.C."""
    prob = chord_probabilities(seg_chroma, templates)
    transition = librosa.sequence.transition_loop(len(names), SELF_TRANSITION)
    states = librosa.sequence.viterbi_discriminative(prob, transition)
    labels = [names[s] for s in states]

    energies = np.linalg.norm(seg_chroma, axis=0)
    return [NO_CHORD if e < ENERGY_THRESHOLD else lab for lab, e in zip(labels, energies)]


def smooth_chords(chord_seq, min_duration_beats=2):
    """Viterbi 후에도 남은, 너무 짧게 튀는 코드를 이웃 구간에 흡수시킨다."""
    if not chord_seq or min_duration_beats <= 1:
        return list(chord_seq)

    segments = []
    cur, start = chord_seq[0], 0
    for i in range(1, len(chord_seq)):
        if chord_seq[i] != cur:
            segments.append([cur, start, i - 1])
            cur, start = chord_seq[i], i
    segments.append([cur, start, len(chord_seq) - 1])

    changed = True
    while changed and len(segments) > 1:
        changed = False
        for i, (chord, s, e) in enumerate(segments):
            if e - s + 1 < min_duration_beats:
                left = segments[i - 1][2] - segments[i - 1][1] + 1 if i > 0 else -1
                right = segments[i + 1][2] - segments[i + 1][1] + 1 if i < len(segments) - 1 else -1
                if left == -1 and right == -1:
                    continue
                if right >= left:
                    segments[i + 1][1] = s
                else:
                    segments[i - 1][2] = e
                del segments[i]
                changed = True
                break

    out = [None] * len(chord_seq)
    for chord, s, e in segments:
        for i in range(s, e + 1):
            out[i] = chord
    return out


# ---------------------------------------------------------------------------
# 흔한 코드 진행 패턴 감지
# ---------------------------------------------------------------------------

ROMAN_MAJOR = ["I", "ii", "iii", "IV", "V", "vi", "vii°"]
ROMAN_MINOR = ["i", "ii°", "III", "iv", "v", "VI", "VII"]

SCALE_DEGREES_MAJOR = {0: 0, 2: 1, 4: 2, 5: 3, 7: 4, 9: 5, 11: 6}
SCALE_DEGREES_MINOR = {0: 0, 2: 1, 3: 2, 5: 3, 7: 4, 8: 5, 10: 6}

COMMON_PATTERNS = {
    "I-V-vi-IV": ["I", "V", "vi", "IV"],
    "vi-IV-I-V": ["vi", "IV", "I", "V"],
    "I-IV-V": ["I", "IV", "V"],
    "ii-V-I": ["ii", "V", "I"],
    "I-vi-IV-V": ["I", "vi", "IV", "V"],
}


def chord_to_roman(chord_name, key_root, is_major_key):
    """코드 이름을 키 기준 로마 숫자 디그리로 변환. 다이어토닉이 아니면 None."""
    root_name, _suffix = split_chord_name(chord_name)
    if root_name is None:
        return None

    degree = (pitch_class(root_name) - pitch_class(key_root)) % 12
    table = SCALE_DEGREES_MAJOR if is_major_key else SCALE_DEGREES_MINOR
    roman = ROMAN_MAJOR if is_major_key else ROMAN_MINOR
    return roman[table[degree]] if degree in table else None


def detect_common_patterns(roman_seq):
    cleaned = [r for r in roman_seq if r is not None]
    dedup = []
    for r in cleaned:
        if not dedup or dedup[-1] != r:
            dedup.append(r)

    found = []
    for pattern_name, pattern in COMMON_PATTERNS.items():
        plen = len(pattern)
        if any(dedup[i:i + plen] == pattern for i in range(len(dedup) - plen + 1)):
            found.append(pattern_name)
    return sorted(set(found))


# ---------------------------------------------------------------------------
# 유틸
# ---------------------------------------------------------------------------

def format_time(seconds: float) -> str:
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m}:{s:02d}"


def format_bpm(tempo_val: float) -> str:
    return "감지 실패" if tempo_val <= 0 else f"{tempo_val:.1f}"


def merge_labels_to_segments(labels, boundary_times):
    """구간별 라벨 → (코드, 시작초, 끝초) 세그먼트 목록으로 병합."""
    segments = []
    cur, start_idx = labels[0], 0
    for i in range(1, len(labels)):
        if labels[i] != cur:
            segments.append((cur, boundary_times[start_idx], boundary_times[i]))
            cur, start_idx = labels[i], i
    segments.append((cur, boundary_times[start_idx], boundary_times[len(labels)]))
    return segments


# ---------------------------------------------------------------------------
# 스테레오 믹스다운 (채널 간 지연 정렬)
# ---------------------------------------------------------------------------

# 스테레오 와이드닝 등으로 한 채널이 수 ms 지연 복제된 음원을 단순 평균하면
# 빗살 필터(comb filter) 간섭으로 특정 피치 클래스가 선택적으로 소실되어
# 예를 들어 C 코드가 Am으로 오인될 수 있다. 채널 간 지연이 뚜렷하면
# 시간 정렬 후 평균하고, 아니면 일반 평균을 사용한다.

STEREO_ALIGN_MAX_DELAY_SEC = 0.025   # 와이드닝 지연은 보통 5~30ms
STEREO_ALIGN_MIN_PEAK = 0.45         # 비영 지연 상관 최소값
STEREO_ALIGN_MIN_GAIN = 0.2          # 영 지연 대비 상관 향상 최소값


def estimate_interchannel_lag(a: np.ndarray, b: np.ndarray, sr: int,
                              max_delay_sec: float = STEREO_ALIGN_MAX_DELAY_SEC,
                              excerpt_sec: float = 8.0):
    """두 채널의 지연을 정규화 상호상관으로 추정한다.

    반환 (lag, peak, zero):
      lag   : scipy.signal.correlate(a, b) 기준 피크 지연(샘플).
              lag < 0 이면 b 가 a 보다 -lag 샘플 늦음.
      peak  : 피크 정규화 상관값
      zero  : 영 지연 정규화 상관값
    """
    n = min(len(a), len(b))
    if n < 256:
        return 0, 0.0, 0.0
    excerpt = min(n, int(excerpt_sec * sr))
    start = max(0, (n - excerpt) // 2)
    x = np.asarray(a[start:start + excerpt], dtype=np.float64)
    z = np.asarray(b[start:start + excerpt], dtype=np.float64)
    x = x - x.mean()
    z = z - z.mean()
    denom = float(np.sqrt(np.sum(x * x) * np.sum(z * z)))
    if denom <= 0:
        return 0, 0.0, 0.0
    corr = scipy.signal.correlate(x, z, mode="full", method="fft")
    lags = scipy.signal.correlation_lags(len(x), len(z), mode="full")
    corr = corr / denom
    max_lag = int(max_delay_sec * sr)
    mask = np.abs(lags) <= max_lag
    win_corr = corr[mask]
    win_lags = lags[mask]
    if len(win_corr) == 0:
        return 0, 0.0, 0.0
    peak_idx = int(np.argmax(win_corr))
    peak = float(win_corr[peak_idx])
    lag = int(win_lags[peak_idx])
    zero_idx = int(np.argmax(win_lags == 0))
    zero = float(win_corr[zero_idx])
    return lag, peak, zero


def aligned_stereo_mean(a: np.ndarray, b: np.ndarray, lag: int) -> np.ndarray:
    """지연 lag 을 보정한 두 채널의 평균을 반환한다."""
    if lag < 0:
        d = -lag  # b 가 늦음 → b 의 앞 d 샘플을 버림
        n = min(len(a), len(b) - d)
        return (a[:n] + b[d:d + n]) * 0.5
    d = lag  # b 가 빠름 → a 의 앞 d 샘플을 버림
    n = min(len(a) - d, len(b))
    return (a[d:d + n] + b[:n]) * 0.5


def mixdown_mono(y: np.ndarray, sr: int) -> np.ndarray:
    """다채널 오디오를 모노로 변환한다.

    스테레오이고 채널 간 인위적 지연이 뚜렷하면 정렬 후 평균한다.
    그 외에는 일반 평균(librosa.to_mono)을 사용한다.
    """
    if y.ndim == 1 or (y.ndim == 2 and y.shape[0] == 1):
        return np.asarray(y).reshape(-1)
    if y.ndim != 2 or y.shape[0] != 2:
        return librosa.to_mono(y)
    a, b = y[0], y[1]
    lag, peak, zero = estimate_interchannel_lag(a, b, sr)
    if abs(lag) >= 2 and peak >= STEREO_ALIGN_MIN_PEAK and (peak - zero) >= STEREO_ALIGN_MIN_GAIN:
        return aligned_stereo_mean(a, b, lag)
    return librosa.to_mono(y)


# ---------------------------------------------------------------------------
# 메인 분석 루틴
# ---------------------------------------------------------------------------

def analyze(input_path: str, output_path: str = None, use_sevenths: bool = False,
            min_duration_beats: int = 2, visualize: bool = False):
    """음원을 분석해서 결과 dict를 반환.

    output_path 가 None 이면 파일 저장 없이 분석만 한다 (GUI 내보내기 버튼용).
    반환: {"segments", "key", "key_label", "confidence", "duration", "tempo", "report_lines"}
    key 는 가장 점수가 높은 조 하나, key_label 은 화면과 문서에 보여 줄 글("C Major 또는 A Minor")이다.
    """
    if not os.path.isfile(input_path):
        print(f"[오류] 파일을 찾을 수 없습니다: {input_path}", file=sys.stderr)
        sys.exit(1)

    ext = os.path.splitext(input_path)[1].lower()
    if ext not in SUPPORTED_EXTS:
        extra = " (m4a는 배포 파일에 디코더가 포함되어 있지 않아 mp3/wav/flac/ogg로 변환해 주세요)" if ext == ".m4a" else ""
        print(f"[오류] 지원하지 않는 포맷입니다: {ext} ({'/'.join(e[1:] for e in SUPPORTED_EXTS)} 지원){extra}",
              file=sys.stderr)
        sys.exit(1)

    print(f"[1/6] 오디오 로드 중: {input_path}")
    make_numba_cache_optional()
    librosa.resample  # 분석 엔진을 불러오다 난 오류를 음원 파일 탓으로 돌리지 않게 미리 부른다
    try:
        y, sr = librosa.load(input_path, sr=None, mono=False)
    except Exception as e:
        print(f"[오류] 오디오 로드 실패: {e}", file=sys.stderr)
        sys.exit(1)

    if y is None or y.size == 0:
        print("[오류] 오디오 데이터가 비어 있습니다.", file=sys.stderr)
        sys.exit(1)

    y = mixdown_mono(y, sr)
    y_native, sr_native = y, sr
    if sr > ANALYSIS_SAMPLE_RATE or sr < MIN_CHROMA_SAMPLE_RATE:
        y = librosa.resample(y, orig_sr=sr, target_sr=ANALYSIS_SAMPLE_RATE)
        sr = ANALYSIS_SAMPLE_RATE

    duration = librosa.get_duration(y=y, sr=sr)
    print(f"       길이: {format_time(duration)} / 샘플레이트: {sr}Hz")

    print("[2/6] 강화 크로마 추출 중 (하모닉 분리 + 노이즈 필터링)...")
    chroma = extract_enhanced_chroma(y, sr)

    print("[3/6] 비트/템포 감지 중...")
    boundaries, tempo_val = compute_beat_frames(y_native, sr_native, chroma.shape[1], out_sr=sr,
                                                 chroma=chroma)
    beat_count = len(boundaries) - 1
    min_segments = min_duration_beats
    if 0 < tempo_val < HALF_BEAT_BELOW_BPM:
        boundaries = halve_segments(boundaries)
        min_segments = min_duration_beats * 2
    boundary_times = librosa.frames_to_time(boundaries, sr=sr)
    if tempo_val <= 0:
        print(f"       비트 검출 실패 → {FALLBACK_GRID_SEC}초 간격 균등 그리드로 대체")
    print(f"       추정 BPM: {format_bpm(tempo_val)}, 분석 구간 수: {beat_count}")

    print("[4/6] 비트 단위 크로마 집계 중...")
    seg_chroma = aggregate_chroma(chroma, boundaries)

    print("[5/6] 코드 인식(Viterbi) 및 조성 추정 중...")
    names, templates = build_templates(use_sevenths)
    labels = decode_chords(seg_chroma, names, templates)
    labels = smooth_chords(labels, min_duration_beats=min_segments)

    chroma_mean = chroma.mean(axis=1)
    best_key, confidence, key_scores = estimate_key(chroma_mean)
    relative_key = ambiguous_relative_key(best_key, key_scores)
    key_label = f"{best_key} 또는 {relative_key}" if relative_key else best_key

    print("[6/6] 결과 정리 중...")
    segments = merge_labels_to_segments([respell_chord(c, best_key) for c in labels], boundary_times)

    # --- 출력 ---
    print()
    print("=" * 60)
    print("코드 진행 분석 결과 (참고용 근사치입니다)")
    print("=" * 60)
    print(f"파일: {input_path}")
    print(f"길이: {format_time(duration)}   추정 BPM: {format_bpm(tempo_val)}")
    print(f"추정 조성: {key_label}  (확신도: {confidence_label(confidence)})")
    print("-" * 60)

    lines = [
        "코드 진행 분석 결과 (참고용 근사치)",
        f"파일: {input_path}",
        f"길이: {format_time(duration)}   추정 BPM: {format_bpm(tempo_val)}",
        f"추정 조성: {key_label}  (확신도: {confidence_label(confidence)})",
        "",
        "코드 진행:",
    ]

    display = ""
    for chord, t0, t1 in segments:
        display += f"[{format_time(t0)}-{format_time(t1)}] {chord}  "
        lines.append(f"[{format_time(t0)}-{format_time(t1)}] {chord}")
    print(display.strip())
    print("-" * 60)

    patterns = set()
    for key in filter(None, (best_key, relative_key)):
        key_root, key_quality = key.split(" ")
        patterns.update(detect_common_patterns(
            [chord_to_roman(c, key_root, key_quality == "Major") for c, _, _ in segments]))
    patterns = sorted(patterns)

    pattern_msg = f"감지된 흔한 코드 패턴: {', '.join(patterns) if patterns else '없음'}"
    print(pattern_msg)
    lines += ["", pattern_msg, "",
              "※ 본 결과는 자동 분석에 의한 참고용 근사치이며, 실제 코드와 다를 수 있습니다."]

    if output_path:
        write_report(lines, output_path)
        if visualize:
            img_path = os.path.splitext(output_path)[0] + "_timeline.png"
            save_visualization(segments, duration, input_path, img_path, key_label=key_label)

    print("\n(주의) 이 결과는 참고용 근사치입니다. 디스토션 기타나 신스 레이어가 많은")
    print("       밴드 음악은 정확도가 떨어질 수 있습니다.")
    return {
        "segments": segments,
        "key": best_key,
        "key_label": key_label,
        "confidence": confidence,
        "duration": duration,
        "tempo": tempo_val,
        "report_lines": lines,
    }


@contextlib.contextmanager
def replacing(path: str):
    """옆의 임시 파일에 다 쓴 뒤 바꿔치기한다. 중간에 실패하면 옛 파일이 그대로 남는다."""
    target = os.path.realpath(path) if os.path.islink(path) else path
    tmp = os.path.join(os.path.dirname(target), f".ssak-{secrets.token_hex(8)}{os.path.splitext(target)[1]}")
    try:
        yield tmp
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_report(lines, output_path: str) -> bool:
    """결과 텍스트를 파일로 저장."""
    try:
        with replacing(output_path) as tmp, open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print(f"결과가 저장되었습니다: {output_path}")
        return True
    except OSError as e:
        print(f"[오류] 결과 저장 실패: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# MIDI 내보내기
# ---------------------------------------------------------------------------

MIDI_VELOCITY = 80
MIDI_BASE_OCTAVE = 4  # 코드 루트를 C4(=MIDI 60) 옥타브에 배치


def chord_to_midi_notes(chord_name: str):
    """코드 이름 → MIDI 노트 번호 리스트. N.C./알 수 없는 코드는 빈 리스트."""
    root, suffix = split_chord_name(chord_name)
    if root is None:
        return []
    qualities = {**TRIAD_QUALITIES, **SEVENTH_QUALITIES}
    intervals = qualities.get(suffix)
    if intervals is None:
        return []
    root_midi = 12 * (MIDI_BASE_OCTAVE + 1) + pitch_class(root)  # C4 = 60
    return [root_midi + iv for iv in intervals]


def save_midi(segments, midi_path: str, tempo_bpm: float = 0, key: str = ""):
    """감지된 코드 세그먼트를 MIDI 파일로 저장.

    tempo_bpm(곡의 실제 BPM)을 MIDI 템포로 기록하고, 코드 경계를
    정수 비트로 스냅(퀀타이즈)한다 → DAW에서 마디/그리드에 딱 맞게 정렬된다.
    비트 검출값은 완벽한 격자가 아니므로 스냅하지 않으면 코드가 4.3비트
    같은 어중간한 위치에 찍혀 마디가 안 맞아 보인다.
    BPM을 모르면(감지 실패) 60 BPM(1비트=1초)으로 기록하고 스냅하지 않는다.
    key("C Major")를 주면 조표를 기록한다. 나란한조는 조표가 같아 어느 쪽이든 맞는다.
    """
    from midiutil import MIDIFile

    quantize = bool(tempo_bpm and tempo_bpm > 0)
    bpm = tempo_bpm if quantize else 60
    beats_per_sec = bpm / 60.0

    mf = MIDIFile(1)
    mf.addTempo(track=0, time=0, tempo=bpm)
    mf.addTimeSignature(track=0, time=0, numerator=4, denominator=2,
                        clocks_per_tick=24)  # 4/4
    if key:
        mf.addKeySignature(0, 0, *key_signature(key))
    mf.addProgramChange(0, 0, 0, 4)  # Electric Piano 1 (앱에서 듣는 소리와 같은 악기)

    # 곡의 첫 박이 격자 한가운데(0.5박)쯤이면 몇 ms 차이로 반올림이 갈려 4박 코드가 3박·5박이 된다.
    # 코드가 바뀌는 시각들이 격자에서 함께 벗어난 만큼(±0.5박)을 빼고 맞춘다.
    offset = 0.0
    if quantize:
        changes = np.array([t0 for _chord, t0, _t1 in segments[1:]]) * beats_per_sec
        shared = float(np.angle(np.exp(2j * np.pi * changes).sum())) / (2 * np.pi)

        def on_bar(offset):  # 마디(3박 또는 4박) 간격에 맞는 코드 변화의 수
            beats = np.rint(changes - offset).astype(int)
            return max(np.bincount(beats % bar).max(initial=0) for bar in (3, 4))

        # 느린 곡은 코드를 반 박 단위로 읽어 반 박 일찍·늦게 잡힌 코드가 섞인다. 마디에 더 잘 맞는 쪽으로 함께 올리거나 내린다
        offset = max((shared, shared - 0.25, shared + 0.25), key=on_bar)
        offset = (offset + 0.5) % 1 - 0.5

    written = 0
    for chord, t0, t1 in segments:
        if quantize:
            start_beat = max(0, round(t0 * beats_per_sec - offset))
            end_beat = max(round(t1 * beats_per_sec - offset), start_beat + 1)
        else:
            start_beat = t0 * beats_per_sec
            end_beat = start_beat + max((t1 - t0) * beats_per_sec, 0.1)
        notes = chord_to_midi_notes(chord)
        if notes:
            # 루트음을 한 옥타브 아래 베이스로 깔아 원곡처럼 들리게 한다
            notes = [notes[0] - 12] + notes
        for note in notes:
            mf.addNote(track=0, channel=0, pitch=note, time=start_beat,
                       duration=end_beat - start_beat, volume=MIDI_VELOCITY)
            written += 1

    if written == 0:
        print("[안내] MIDI로 내보낼 코드가 없습니다 (전부 N.C.).")
        return False

    with replacing(midi_path) as tmp, open(tmp, "wb") as f:
        mf.writeFile(f)
    print(f"MIDI 파일이 저장되었습니다: {midi_path} (템포 {bpm:.0f} BPM, 비트 단위 정렬)")
    return True


# ---------------------------------------------------------------------------
# 시각화
# ---------------------------------------------------------------------------

TIMELINE_ROW_SEC = 60      # 한 줄에 담는 시간
TIMELINE_MAX_ROWS = 120    # 두 시간이 넘으면 줄을 늘리지 않고 한 줄에 더 담는다 (그림 크기 한도)
TIMELINE_WIDTH_IN = 12     # 1인치에 5초


def timeline_rows(segments, duration):
    """코드 구간을 여러 줄로 나눈다. (한 줄의 초, [[(코드, 줄 안 시작초, 줄 안 끝초), ...], ...])"""
    row_sec = max(TIMELINE_ROW_SEC, duration / TIMELINE_MAX_ROWS)
    rows = [[] for _ in range(max(1, min(TIMELINE_MAX_ROWS, int(np.ceil(duration / row_sec)))))]
    for chord, t0, t1 in segments:
        for i in range(max(0, int(t0 // row_sec)), len(rows)):
            left, right = max(t0 - i * row_sec, 0), min(t1 - i * row_sec, row_sec)
            if t1 <= i * row_sec:
                break
            if right > left:
                rows[i].append((chord, left, right))
    return row_sec, rows


def save_visualization(segments, duration, input_path, img_path, key_label=""):
    """코드 타임라인을 PNG 이미지로 저장. 성공 시 True."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("[안내] matplotlib이 설치되어 있지 않아 시각화를 건너뜁니다.")
        return False

    # Windows 한글 폰트 (없으면 기본 폰트로 진행, 경고만 억제)
    if sys.platform == "win32":
        plt.rcParams["font.family"] = ["Malgun Gothic", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False

    row_sec, rows = timeline_rows(segments, duration)
    fig, ax = plt.subplots(figsize=(TIMELINE_WIDTH_IN, 1.2 + 0.7 * len(rows)))
    unique_chords = sorted(set(c for c, _, _ in segments))
    cmap = plt.get_cmap("tab20")
    colors = {c: cmap(i % 20) for i, c in enumerate(unique_chords)}

    sec_per_pt = row_sec / (TIMELINE_WIDTH_IN * 0.9 * 72)
    for y, row in enumerate(rows):
        for chord, t0, t1 in row:
            ax.barh(y, t1 - t0, left=t0, height=0.8, color=colors[chord], edgecolor="white")
            width = (t1 - t0) / sec_per_pt  # 칸 너비(pt). 8pt 글자는 한 자에 약 5.5pt
            if width >= len(chord) * 5.5 + 2:
                ax.text((t0 + t1) / 2, y, chord, ha="center", va="center", fontsize=8)
            elif width >= 9:  # 좁은 칸은 세로로 적는다
                ax.text((t0 + t1) / 2, y, chord, ha="center", va="center", fontsize=7, rotation=90)

    ax.set_xlim(0, row_sec)
    ax.set_ylim(len(rows) - 0.5, -0.5)  # 첫 줄이 맨 위
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([format_time(i * row_sec) for i in range(len(rows))])
    ax.set_xlabel("줄 시작부터 지난 시간 (초)" + (f"   ·   추정 조성: {key_label}" if key_label else ""))
    name = os.path.basename(input_path).replace("$", r"\$")  # $ 두 개 사이는 수식으로 읽혀 글자가 깨지거나 저장이 실패한다
    ax.set_title(f"코드 타임라인 — {name}")

    plt.tight_layout()
    try:
        with replacing(img_path) as tmp:
            plt.savefig(tmp, dpi=150)
        print(f"코드 타임라인 이미지가 저장되었습니다: {img_path}")
        return True
    except OSError as e:
        print(f"[오류] 이미지 저장 실패: {e}", file=sys.stderr)
        return False
    finally:
        plt.close(fig)


# ---------------------------------------------------------------------------
# 진입점 (CLI / 더블클릭 / 드래그 앤 드롭)
# ---------------------------------------------------------------------------

def _run_and_pause(input_path: str):
    """더블클릭/드롭 실행용: 분석 후 Enter 대기 (창이 바로 닫히지 않게)."""
    input_path = input_path.strip('"').strip("'").strip()
    base = os.path.splitext(input_path)[0]
    try:
        analyze(
            input_path=input_path,
            output_path=base + "_chords.txt",
            use_sevenths=False,
            min_duration_beats=2,
            visualize=True,
        )
    except SystemExit:
        pass
    except Exception as e:
        print(f"\n[오류] 분석 중 문제가 발생했습니다: {e}")
    print()
    try:
        input("Enter 키를 누르면 창이 닫힙니다...")
    except (EOFError, KeyboardInterrupt):
        pass


def interactive_main():
    """더블클릭(인자 없이 실행): 파일 경로를 물어본 뒤 분석."""
    print("=" * 60)
    print("  싹싹곡분석")
    print("=" * 60)
    print()
    print("분석할 mp3/wav 파일을 이 창으로 드래그 앤 드롭 한 뒤 Enter를 누르세요.")
    print("(또는 파일 경로를 직접 입력)")
    print()

    while True:
        try:
            raw = input("파일 경로: ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        path = raw.strip('"').strip("'").strip()
        if not path:
            continue
        if not os.path.isfile(path):
            print(f"[오류] 파일을 찾을 수 없습니다: {path}")
            print("다시 입력해주세요.\n")
            continue
        break

    _run_and_pause(path)


def main():
    # 인자 없이 실행(더블클릭 포함) → 대화형 모드
    if len(sys.argv) == 1:
        interactive_main()
        return

    # exe 아이콘 위에 파일을 드래그 앤 드롭 → 경로가 그대로 첫 인자로 들어옴
    if len(sys.argv) == 2 and not sys.argv[1].startswith("-"):
        _run_and_pause(sys.argv[1])
        return

    parser = argparse.ArgumentParser(
        description="오디오 파일의 코드 진행과 조성을 분석합니다 (참고용 근사치).",
    )
    parser.add_argument("--input", required=True, help="입력 오디오 파일 경로 (mp3/wav/flac/ogg)")
    parser.add_argument("--output", default="chords.txt", help="결과를 저장할 텍스트 파일 경로 (기본: chords.txt)")
    parser.add_argument("--sevenths", action="store_true", help="7th 코드까지 확장해서 인식 (기본은 트라이어드만)")
    parser.add_argument("--min-duration", type=int, default=2, help="스무딩 최소 지속 비트 수 (기본: 2)")
    parser.add_argument("--visualize", action="store_true", help="코드 타임라인 이미지(PNG)도 함께 저장")
    parser.add_argument("--midi", action="store_true", help="코드 진행을 MIDI 파일로도 저장")
    args = parser.parse_args()

    result = analyze(
        input_path=args.input,
        output_path=args.output,
        use_sevenths=args.sevenths,
        min_duration_beats=args.min_duration,
        visualize=args.visualize,
    )
    if args.midi:
        save_midi(result["segments"], os.path.splitext(args.output)[0] + ".mid",
                  tempo_bpm=result["tempo"], key=result["key"])


if __name__ == "__main__":
    main()
