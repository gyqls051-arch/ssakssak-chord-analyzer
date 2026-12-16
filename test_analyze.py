#!/usr/bin/env python3
"""analyze.py 테스트 스위트.

실행:  python test_analyze.py        (또는 pytest test_analyze.py)

유닛 테스트(순수 로직) + 합성 오디오 통합 테스트로 구성.
코드 수정 후 반드시 이 테스트를 돌려서 회귀가 없는지 확인할 것.
"""

import os
import subprocess
import sys
import tempfile
import wave
import struct
import math

import numpy as np
import librosa

import analyze


PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


# ---------------------------------------------------------------------------
# 1. 템플릿
# ---------------------------------------------------------------------------

def test_templates():
    print("\n[1] 코드 템플릿")
    names, templates = analyze.build_templates(use_sevenths=False)
    check("트라이어드 템플릿 24개", len(names) == 24, f"got {len(names)}")
    check("템플릿 행렬 shape (24, 12)", templates.shape == (24, 12))
    check("모든 템플릿 L2 정규화", np.allclose(np.linalg.norm(templates, axis=1), 1.0))

    names7, templates7 = analyze.build_templates(use_sevenths=True)
    check("7th 포함 템플릿 60개", len(names7) == 60, f"got {len(names7)}")

    # 순수 템플릿 벡터를 넣으면 자기 자신이 최고 유사도여야 함
    idx_c = names.index("C")
    prob = analyze.chord_probabilities(templates[idx_c].reshape(12, 1), templates)
    check("C 템플릿 → C 코드 매칭", int(prob[:, 0].argmax()) == idx_c)

    idx_am = names.index("Am")
    prob = analyze.chord_probabilities(templates[idx_am].reshape(12, 1), templates)
    check("Am 템플릿 → Am 코드 매칭", int(prob[:, 0].argmax()) == idx_am)


# ---------------------------------------------------------------------------
# 2. 코드 이름 파싱 / 로마 숫자 변환 (샤프 루트 버그 회귀 테스트)
# ---------------------------------------------------------------------------

def test_chord_name_parsing():
    print("\n[2] 코드 이름 파싱")
    check("C → (C, '')", analyze.split_chord_name("C") == ("C", ""))
    check("C#m → (C#, m)  ※샤프 루트 버그 회귀", analyze.split_chord_name("C#m") == ("C#", "m"))
    check("A#maj7 → (A#, maj7)", analyze.split_chord_name("A#maj7") == ("A#", "maj7"))
    check("N.C. → (None, None)", analyze.split_chord_name(analyze.NO_CHORD) == (None, None))
    check("빈 문자열 → (None, None)", analyze.split_chord_name("") == (None, None))


def test_roman_conversion():
    print("\n[3] 로마 숫자 변환")
    check("C major 키에서 C → I", analyze.chord_to_roman("C", "C", True) == "I")
    check("C major 키에서 Am → vi", analyze.chord_to_roman("Am", "C", True) == "vi")
    check("C major 키에서 G → V", analyze.chord_to_roman("G", "C", True) == "V")
    check("A major 키에서 C#m → iii  ※샤프 루트 버그 회귀",
          analyze.chord_to_roman("C#m", "A", True) == "iii")
    check("A minor 키에서 Am → i", analyze.chord_to_roman("Am", "A", False) == "i")
    check("논다이어토닉 → None", analyze.chord_to_roman("C#", "C", True) is None)
    check("N.C. → None", analyze.chord_to_roman(analyze.NO_CHORD, "C", True) is None)


# ---------------------------------------------------------------------------
# 3. 조성 추정
# ---------------------------------------------------------------------------

def test_key_estimation():
    print("\n[4] 조성 추정")
    # C major 스케일 음만 있는 크로마 → C Major
    chroma = np.zeros(12)
    for pc in [0, 2, 4, 5, 7, 9, 11]:
        chroma[pc] = 1.0
    chroma[0] = 2.0  # 토닉 강조
    key, conf, _ = analyze.estimate_key(chroma)
    check("C major 스케일 → C Major", key == "C Major", f"got {key}")
    check("confidence 0~1 범위", 0.0 <= conf <= 1.0)

    # A minor 프로파일 회전 → A Minor
    chroma = np.roll(analyze.KS_MINOR_PROFILE, 9)
    key, _, _ = analyze.estimate_key(chroma)
    check("A minor 프로파일 → A Minor", key == "A Minor", f"got {key}")


# ---------------------------------------------------------------------------
# 4. 스무딩 / 세그먼트 병합
# ---------------------------------------------------------------------------

def test_smoothing():
    print("\n[5] 스무딩")
    seq = ["C"] * 8 + ["G"] * 1 + ["C"] * 8  # 1비트짜리 튐
    out = analyze.smooth_chords(seq, min_duration_beats=2)
    check("1비트 튐 제거", "G" not in out, f"got {out}")

    seq = ["C"] * 4 + ["G"] * 4
    out = analyze.smooth_chords(seq, min_duration_beats=2)
    check("정상 구간 유지", out == seq)

    check("빈 시퀀스 안전", analyze.smooth_chords([], 2) == [])
    check("min_duration=1이면 원본 유지", analyze.smooth_chords(["C", "G"], 1) == ["C", "G"])


def test_pattern_detection():
    print("\n[6] 패턴 감지")
    found = analyze.detect_common_patterns(["I", "V", "vi", "IV"])
    check("I-V-vi-IV 감지", "I-V-vi-IV" in found)
    found = analyze.detect_common_patterns(["ii", "V", "I"])
    check("ii-V-I 감지", "ii-V-I" in found)
    found = analyze.detect_common_patterns(["I", None, "V", None, "vi", "IV"])
    check("None 섞여도 감지", "I-V-vi-IV" in found)
    check("빈 시퀀스 안전", analyze.detect_common_patterns([]) == [])


# ---------------------------------------------------------------------------
# 5. 통합 테스트 — 합성 오디오
# ---------------------------------------------------------------------------

def make_test_wav(path, progression=("C", "Am", "F", "G"), bar_sec=2.0, sr=22050, repeats=2):
    freqs = {
        "C": [261.63, 329.63, 392.00],
        "Am": [220.00, 261.63, 329.63],
        "F": [174.61, 220.00, 261.63],
        "G": [196.00, 246.94, 293.66],
    }
    frames = []
    for name in list(progression) * repeats:
        n = int(sr * bar_sec)
        for i in range(n):
            t = i / sr
            v = sum(math.sin(2 * math.pi * f * t) for f in freqs[name]) / len(freqs[name])
            # 클릭 방지 페이드
            env = min(1.0, i / (sr * 0.02), (n - i) / (sr * 0.02))
            frames.append(int(v * env * 0.4 * 32767))
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(struct.pack("<%dh" % len(frames), *frames))


def test_beat_tracking():
    print("\n[6.5] 비트 추적")
    sr = 22050
    duration = 8.0
    y = np.zeros(int(sr * duration), dtype=np.float32)
    rng = np.random.default_rng(7)
    t = np.arange(len(y)) / sr
    y += 0.03 * np.sin(2 * np.pi * 261.63 * t).astype(np.float32)
    for beat in range(int(duration * 2) + 1):
        start = int(beat * 0.5 * sr)
        length = int(0.025 * sr)
        if start + length <= len(y):
            y[start:start + length] += (
                0.8 * np.hanning(length) * rng.standard_normal(length).astype(np.float32)
            )
    boundaries, tempo = analyze.compute_beat_frames(y, sr, 1 + len(y) // 512)
    beat_times = librosa.frames_to_time(boundaries, sr=sr)
    intervals = np.diff(beat_times)
    check("클릭 트랙 BPM 110~130", 110 <= tempo <= 130, f"got {tempo}")
    check("비트 간격 중앙값 0.5초 부근", len(intervals) and abs(float(np.median(intervals)) - 0.5) < 0.04,
          f"got {np.median(intervals) if len(intervals) else 'none'}")
    check("비트 경계 충분히 검출", len(boundaries) >= 12, f"got {len(boundaries)}")

    original_beat_track = librosa.beat.beat_track
    def forbidden_beat_track(*args, **kwargs):
        raise AssertionError("numba beat_track should not be called")
    librosa.beat.beat_track = forbidden_beat_track
    try:
        boundaries2, tempo2 = analyze.compute_beat_frames(y, sr, 1 + len(y) // 512)
    finally:
        librosa.beat.beat_track = original_beat_track
    check("numba beat_track 없이 비트 추적", tempo2 > 0 and len(boundaries2) >= 12,
          f"tempo={tempo2}, len={len(boundaries2)}")

    silent = np.zeros(sr * 2, dtype=np.float32)
    boundaries, tempo = analyze.compute_beat_frames(silent, sr, 1 + len(silent) // 512)
    check("무음은 균등 그리드 fallback", tempo == 0.0 and len(boundaries) >= 4,
          f"tempo={tempo}, len={len(boundaries)}")


def test_end_to_end():
    print("\n[7] 통합 테스트 (합성 C-Am-F-G 음원)")
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "synth.wav")
        out = os.path.join(tmp, "chords.txt")
        make_test_wav(wav)

        result = analyze.analyze(wav, out, visualize=False)

        detected = [c for c, _, _ in result["segments"] if c != analyze.NO_CHORD]
        check("조성 = C Major", result["key"] == "C Major", f"got {result['key']}")
        for expected in ["C", "Am", "F", "G"]:
            check(f"코드 {expected} 검출", expected in detected, f"detected={detected}")
        check("결과 파일 생성", os.path.isfile(out))
        with open(out, encoding="utf-8") as f:
            content = f.read()
        check("결과 파일에 조성 기록", "C Major" in content)
        check("report_lines 반환", any("C Major" in ln for ln in result["report_lines"]))

        # output_path=None 이면 파일을 만들지 않아야 함 (GUI 내보내기 방식)
        before = set(os.listdir(tmp))
        analyze.analyze(wav, output_path=None)
        after = set(os.listdir(tmp))
        check("output_path=None → 파일 자동 생성 없음", before == after,
              f"new files: {after - before}")


# ---------------------------------------------------------------------------
# 6. MIDI 내보내기
# ---------------------------------------------------------------------------

def test_midi_export():
    print("\n[7.5] MIDI 내보내기")
    check("C 코드 → 60,64,67 (C4/E4/G4)", analyze.chord_to_midi_notes("C") == [60, 64, 67])
    check("Am 코드 → 69,72,76", analyze.chord_to_midi_notes("Am") == [69, 72, 76])
    check("C#m 코드 루트 = 61  ※샤프 루트", analyze.chord_to_midi_notes("C#m")[0] == 61)
    check("N.C. → 빈 리스트", analyze.chord_to_midi_notes(analyze.NO_CHORD) == [])

    with tempfile.TemporaryDirectory() as tmp:
        mid = os.path.join(tmp, "out.mid")
        segments = [("C", 0.0, 2.0), ("Am", 2.0, 4.0), ("F", 4.0, 6.0), ("G", 6.0, 8.0)]
        ok = analyze.save_midi(segments, mid)
        check("MIDI 저장 성공 반환", ok is True)
        check("MIDI 파일 생성", os.path.isfile(mid))
        with open(mid, "rb") as f:
            header = f.read(4)
        check("유효한 MIDI 헤더(MThd)", header == b"MThd", f"got {header}")

        # 전부 N.C.면 저장하지 않음
        mid2 = os.path.join(tmp, "empty.mid")
        ok = analyze.save_midi([(analyze.NO_CHORD, 0.0, 4.0)], mid2)
        check("전부 N.C. → 저장 안 함", ok is False and not os.path.isfile(mid2))

        # 심층 검증 (mido 있을 때만): 템포/노트/타이밍이 정확히 기록됐는지
        try:
            import mido
        except ImportError:
            print("  [SKIP] mido 미설치 — 심층 MIDI 검증 생략")
            return

        mid3 = os.path.join(tmp, "deep.mid")
        # 120BPM 곡에서 0~2초 C, 2~4초 Am 이라고 가정
        analyze.save_midi([("C", 0.0, 2.0), ("Am", 2.0, 4.0)], mid3, tempo_bpm=120)
        mf = mido.MidiFile(mid3)

        tempos = [msg.tempo for track in mf.tracks for msg in track if msg.type == "set_tempo"]
        check("템포 이벤트 = 120 BPM", tempos and round(mido.tempo2bpm(tempos[0])) == 120,
              f"got {tempos}")

        # 절대 시간(초) 기준 노트온 수집
        events = []
        for track in mf.tracks:
            t_ticks = 0
            for msg in track:
                t_ticks += msg.time
                if msg.type == "note_on" and msg.velocity > 0:
                    sec = mido.tick2second(t_ticks, mf.ticks_per_beat, tempos[0])
                    events.append((round(sec, 2), msg.note))
        c_notes = sorted(n for s, n in events if s < 0.1)
        am_notes = sorted(n for s, n in events if 1.9 < s < 2.1)
        check("0초에 C 코드 + 베이스(48,60,64,67)", c_notes == [48, 60, 64, 67],
              f"got {c_notes}")
        check("2초에 Am 코드 + 베이스(57,69,72,76)", am_notes == [57, 69, 72, 76],
              f"got {am_notes}")
        check("총 노트 수 = 8 (코드 3음 + 베이스 1음 x 2)", len(events) == 8,
              f"got {len(events)}")

        # 퀀타이즈: 어중간한 시간(0.05초, 1.98초)이 정수 비트로 스냅되는지
        mid4 = os.path.join(tmp, "quant.mid")
        analyze.save_midi([("C", 0.05, 1.98), ("G", 1.98, 4.03)], mid4, tempo_bpm=120)
        mf = mido.MidiFile(mid4)
        tempos = [msg.tempo for tr in mf.tracks for msg in tr if msg.type == "set_tempo"]
        starts = set()
        for track in mf.tracks:
            t_ticks = 0
            for msg in track:
                t_ticks += msg.time
                if msg.type == "note_on" and msg.velocity > 0:
                    starts.add(round(t_ticks / mf.ticks_per_beat, 3))
        check("코드 시작이 정수 비트로 스냅 (0, 4비트)", starts == {0.0, 4.0}, f"got {starts}")
        timesigs = [msg for tr in mf.tracks for msg in tr if msg.type == "time_signature"]
        check("4/4 박자 기록", timesigs and timesigs[0].numerator == 4
              and timesigs[0].denominator == 4)


# ---------------------------------------------------------------------------
# 6.7 스테레오 지연 정렬 믹스다운
# ---------------------------------------------------------------------------

def test_stereo_mixdown():
    print("\n[6.7] 스테레오 지연 정렬 믹스다운")
    sr = 44100
    rng = np.random.default_rng(11)
    x = rng.standard_normal(sr * 2).astype(np.float32)

    # b 가 a 보다 264샘플(6ms) 늦는 경우
    d = 264
    b = np.concatenate([np.zeros(d, dtype=np.float32), x[:-d]])
    lag, peak, zero = analyze.estimate_interchannel_lag(x, b, sr)
    check("지연 추정 -264샘플", lag == -d, f"got {lag}")
    check("피크 상관 ~1.0", peak > 0.95, f"got {peak}")
    check("영 지연 상관 낮음", abs(zero) < 0.2, f"got {zero}")

    mixed = analyze.mixdown_mono(np.stack([x, b]), sr)
    naive = (x + b) * 0.5
    rms_x = float(np.sqrt(np.mean(x ** 2)))
    check("정렬 믹스다운 에너지 보존",
          abs(float(np.sqrt(np.mean(mixed ** 2))) / rms_x - 1.0) < 0.05,
          f"ratio={float(np.sqrt(np.mean(mixed ** 2))) / rms_x:.3f}")
    check("단순 평균은 에너지 손실(빗살 간섭 확인)",
          float(np.sqrt(np.mean(naive ** 2))) / rms_x < 0.8,
          f"ratio={float(np.sqrt(np.mean(naive ** 2))) / rms_x:.3f}")
    check("정렬 결과 원본과 상관 ~1.0",
          float(np.corrcoef(mixed, x[:len(mixed)])[0, 1]) > 0.95)

    # 반대 방향 지연(b가 빠름)도 정렬되어야 함
    b2 = np.concatenate([x[d:], np.zeros(d, dtype=np.float32)])
    lag2, _, _ = analyze.estimate_interchannel_lag(x, b2, sr)
    check("반대 방향 지연 추정 +264샘플", lag2 == d, f"got {lag2}")
    mixed2 = analyze.mixdown_mono(np.stack([x, b2]), sr)
    check("반대 방향 정렬 상관 ~1.0",
          float(np.corrcoef(mixed2, x[d:d + len(mixed2)])[0, 1]) > 0.95)

    # 동일 채널은 정렬하지 않음(길이 손실 없음)
    same = analyze.mixdown_mono(np.stack([x, x]), sr)
    check("동일 채널은 길이 유지(정렬 생략)", len(same) == len(x),
          f"{len(same)} vs {len(x)}")

    # 무관한 채널은 정렬하지 않음
    indep = rng.standard_normal(sr * 2).astype(np.float32)
    lag3, peak3, zero3 = analyze.estimate_interchannel_lag(x, indep, sr)
    mixed3 = analyze.mixdown_mono(np.stack([x, indep]), sr)
    check("무관한 채널은 길이 유지(정렬 생략)", len(mixed3) == len(x),
          f"peak={peak3:.2f} len={len(mixed3)}")

    # 모노 입력은 그대로
    mono = analyze.mixdown_mono(x, sr)
    check("모노 입력 그대로", len(mono) == len(x) and np.allclose(mono, x))


def test_stereo_delay_chord_integration():
    print("\n[6.8] 지연 스테레오 C 코드 통합 (C → Am 오인 회귀)")
    sr = 22050
    duration = 4.0
    t = np.arange(int(sr * duration)) / sr
    # C 코드(C4 E4 G4) + 클릭 트랙
    mono = (0.3 * np.sin(2 * np.pi * 261.63 * t)
            + 0.3 * np.sin(2 * np.pi * 329.63 * t)
            + 0.3 * np.sin(2 * np.pi * 392.00 * t)).astype(np.float32)
    for beat in range(int(duration * 2) + 1):
        start = int(beat * 0.5 * sr)
        length = int(0.02 * sr)
        if start + length <= len(mono):
            mono[start:start + length] += 0.5 * np.hanning(length) * np.random.default_rng(beat).standard_normal(length).astype(np.float32)
    d = int(0.006 * sr)  # 6ms 지연
    right = np.concatenate([np.zeros(d, dtype=np.float32), mono[:-d]])
    stereo = np.stack([mono, right])

    aligned = analyze.mixdown_mono(stereo, sr)
    chroma_aligned = analyze.extract_enhanced_chroma(aligned, sr)
    naive = (mono + right) * 0.5
    chroma_naive = analyze.extract_enhanced_chroma(naive, sr)

    mid = chroma_aligned.shape[1] // 2
    names, templates = analyze.build_templates(use_sevenths=False)
    vec = chroma_aligned[:, mid].reshape(12, 1)
    prob = analyze.chord_probabilities(vec, templates)
    check("정렬 믹스다운 중앙 프레임 → C", names[int(prob[:, 0].argmax())] == "C",
          f"got {names[int(prob[:, 0].argmax())]}")
    vec_n = chroma_naive[:, mid].reshape(12, 1)
    prob_n = analyze.chord_probabilities(vec_n, templates)
    check("단순 평균은 C 가 아니거나 불안정(버그 재현 확인)",
          names[int(prob_n[:, 0].argmax())] != "C" or prob_n[:, 0].max() < prob[:, 0].max(),
          f"naive={names[int(prob_n[:, 0].argmax())]}")


# ---------------------------------------------------------------------------
# 6.9 빠르기 — 절반/두 배 오류, MIDI 격자
# ---------------------------------------------------------------------------

SONG_CHORDS = [("F#", 6, (0, 4, 7)), ("D#m", 3, (0, 3, 7)), ("B", 11, (0, 4, 7)), ("C#", 1, (0, 4, 7))]


def make_song(bpm, chord_beats=4, chords=16, eighths=False, backbeat=False, kick_every=2, sr=44100, seed=1):
    """톱니파 화음 + 베이스 + 드럼. 반환: (신호, [(코드, 시작초, 끝초)])"""
    beat = 60.0 / bpm
    rng = np.random.default_rng(seed)
    y = np.zeros(int(chords * chord_beats * beat * sr) + sr // 4)
    truth = []

    def add(at, sound):
        i = int(round(at * sr))
        n = min(len(sound), len(y) - i)
        y[i:i + n] += sound[:n]

    def tone(pitch, sec, partials, decay=0.0):
        t = np.arange(int(sec * sr)) / sr
        f = 440.0 * 2 ** ((pitch - 69) / 12)
        wave_ = sum(np.sin(2 * np.pi * h * f * t) / h for h in range(1, partials + 1))
        return wave_ * np.minimum(1, t / 0.01) * np.minimum(1, (t[-1] - t) / 0.03) * np.exp(-t * decay)

    def noise(sec, decay, gain):
        t = np.arange(int(sec * sr)) / sr
        return gain * rng.standard_normal(len(t)) * np.exp(-t * decay)

    kick_t = np.arange(int(0.09 * sr)) / sr
    kick = 0.25 * np.sin(2 * np.pi * 72 * kick_t) * np.exp(-kick_t * 45)
    for c in range(chords):
        name, root, intervals = SONG_CHORDS[c % 4]
        start = c * chord_beats * beat
        truth.append((name, start, start + chord_beats * beat))
        for iv in intervals:
            add(start, 0.12 * tone(60 + (root + iv) % 12, chord_beats * beat, 8))
        for b in range(0, chord_beats, 2):
            add(start + b * beat, 0.3 * tone(36 + root, 2 * beat, 3, decay=3))
    for b in range(chords * chord_beats):
        add(b * beat, noise(0.025, 220, 0.06))
        if b % kick_every == 0:
            add(b * beat, kick)
        if backbeat and b % 2 == 1:
            add(b * beat, noise(0.1, 40, 0.16))
        if eighths:
            add((b + 0.5) * beat, noise(0.025, 220, 0.06))
    return (y / np.abs(y).max() * 0.8).astype(np.float32), truth


def chord_hits(segments, truth):
    return sum(any(c == name and s <= (t0 + t1) / 2 < e for c, s, e in segments) for name, t0, t1 in truth)


def test_tempo_octave():
    print("\n[6.9] 빠르기 절반/두 배 오류")
    import soundfile
    cases = [
        ("180 톱니파 (예전: 90)", 180, {}),
        ("170 스네어 (예전: 85)", 170, {"backbeat": True}),
        ("150 8분 음표 (예전: 100)", 150, {"eighths": True, "kick_every": 1}),
        ("120", 120, {}),
        ("100 두 박 코드 (200 이 되면 안 됨)", 100, {"chord_beats": 2, "eighths": True, "backbeat": True}),
        ("90 (180 이 되면 안 됨)", 90, {}),
        ("80 8분 음표 (예전: 160)", 80, {"eighths": True, "backbeat": True}),
        ("72", 72, {}),
        ("60", 60, {}),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        wav, mid = os.path.join(tmp, "song.wav"), os.path.join(tmp, "song.mid")
        for label, bpm, options in cases:
            y, truth = make_song(bpm, **options)
            soundfile.write(wav, y, 44100)
            result = analyze.analyze(wav, use_sevenths=True)
            check(f"{label} → {bpm} BPM ±0.5%", abs(result["tempo"] / bpm - 1) < 0.005, f"got {result['tempo']:.2f}")
            hits = chord_hits(result["segments"], truth)
            # 첫 코드 F# 은 D#m7 과 음이 겹쳐 하나까지는 봐준다
            check(f"{label} 코드 정확", hits >= len(truth) - 1, f"{hits}/{len(truth)}")
            if options.get("chord_beats", 4) != 4:
                continue
            analyze.save_midi(result["segments"], mid, tempo_bpm=result["tempo"], key=result["key"])
            tempo, starts = read_midi(mid)
            # 코드는 정확히 4박마다 시작한다 — 빠르기가 1%만 어긋나도 뒤쪽에서 깨진다
            check(f"{label} MIDI 템포·마디 일치", abs(tempo / bpm - 1) < 0.005 and starts[-1] == 60
                  and len(starts) >= 15 and all(s % 4 == 0 for s in starts),
                  f"tempo={tempo:.2f} starts={starts}")


def read_midi(path):
    """MIDI 파일의 (BPM, 음이 시작하는 박 목록). 외부 패키지 없이 이 앱이 쓰는 형식만 읽는다."""
    with open(path, "rb") as f:
        data = f.read()
    ticks = struct.unpack(">H", data[12:14])[0]
    tempo, starts, pos = 0.0, set(), 14
    while pos < len(data):
        end = pos + 8 + struct.unpack(">I", data[pos + 4:pos + 8])[0]
        pos, now = pos + 8, 0
        while pos < end:
            delta = 0
            while True:
                byte = data[pos]
                pos += 1
                delta = delta << 7 | byte & 0x7F
                if byte < 0x80:
                    break
            now += delta
            status = data[pos]
            if status == 0xFF:
                kind, size = data[pos + 1], data[pos + 2]
                if kind == 0x51:
                    tempo = 6e7 / int.from_bytes(data[pos + 3:pos + 6], "big")
                pos += 3 + size
            elif status >> 4 == 0xC:
                pos += 2
            else:
                if status >> 4 == 9 and data[pos + 2]:
                    starts.add(now / ticks)
                pos += 3
        pos = end
    return tempo, sorted(starts)


def test_refine_tempo():
    print("\n[6.10] 비트로 빠르기 다듬기")
    beats = np.arange(64) * 0.4 + 0.1                         # 150 BPM
    jitter = np.round(beats * 44100 / 512) * 512 / 44100       # 프레임 단위 반올림
    check("152 → 150", abs(analyze.refine_tempo(jitter, 152.0) - 150.0) < 0.1)
    check("비트가 하나 빠져도 같음", abs(analyze.refine_tempo(np.delete(jitter, 20), 152.0) - 150.0) < 0.1)
    check("비트가 적으면 그대로", analyze.refine_tempo(jitter[:5], 152.0) == 152.0)


# ---------------------------------------------------------------------------
# 6.11 나란한조 · 조표
# ---------------------------------------------------------------------------

def test_relative_key():
    print("\n[6.11] 나란한조")
    names, templates = analyze.build_templates(use_sevenths=False)

    def key_of(progression):
        chroma = sum(templates[names.index(c)] for c in progression.split())
        best, _, scores = analyze.estimate_key(chroma)
        return best, analyze.ambiguous_relative_key(best, scores)

    check("Am F C G → 둘 다 표시", set(key_of("Am F C G")) == {"C Major", "A Minor"}, f"got {key_of('Am F C G')}")
    check("C F G C → C Major 하나만", key_of("C F G C") == ("C Major", ""), f"got {key_of('C F G C')}")
    check("Am Dm E Am → A Minor 하나만", key_of("Am Dm E Am") == ("A Minor", ""), f"got {key_of('Am Dm E Am')}")
    scores = {f"{n} {q}": 0.0 for n in analyze.NOTE_NAMES for q in ("Major", "Minor")}
    check("A Minor 의 나란한조 = C Major", analyze.ambiguous_relative_key("A Minor", scores) == "C Major")
    check("F# Major 의 나란한조 = D# Minor", analyze.ambiguous_relative_key("F# Major", scores) == "D# Minor")

    check("조표: C/Am 없음", analyze.key_signature("C Major")[0] == analyze.key_signature("A Minor")[0] == 0)
    check("조표: G 샵 1개", analyze.key_signature("G Major") == (1, 1, 0))
    check("조표: F 플랫 1개", analyze.key_signature("F Major") == (1, -1, 0))
    check("조표: C Minor 플랫 3개", analyze.key_signature("C Minor") == (3, -1, 1))

    with tempfile.TemporaryDirectory() as tmp:
        wav, out, mid = (os.path.join(tmp, n) for n in ("am.wav", "am.txt", "am.mid"))
        make_test_wav(wav, progression=("Am", "F", "C", "G"))
        result = analyze.analyze(wav, out, visualize=True)
        check("결과에 두 조 표시", set(result["key_label"].split(" 또는 ")) == {"C Major", "A Minor"},
              f"got {result['key_label']}")
        check("key 는 한 조 그대로", result["key"] in ("C Major", "A Minor"))
        with open(out, encoding="utf-8") as f:
            check("문서에 두 조 표시", f"추정 조성: {result['key_label']}  (" in f.read())
        check("이미지 저장", os.path.getsize(os.path.join(tmp, "am_timeline.png")) > 0)
        analyze.save_midi(result["segments"], mid, tempo_bpm=result["tempo"], key=result["key"])
        with open(mid, "rb") as f:
            check("MIDI 조표 기록", b"\xff\x59\x02\x00" in f.read())


# ---------------------------------------------------------------------------
# 6.12 numba 캐시를 쓸 수 없는 PC
# ---------------------------------------------------------------------------

def test_unwritable_numba_cache():
    print("\n[6.12] 캐시 폴더를 쓸 수 없음")
    here = os.path.dirname(os.path.abspath(__file__))
    setup = ("import sys; sys.path.insert(0, sys.argv[1]); from numba.core import caching; "
             "caching.CacheImpl._locator_classes = caching.CacheImpl._locator_classes[:1]; import analyze; ")

    def run(code, cache_dir, *args):
        try:
            return subprocess.run([sys.executable, "-B", "-c", setup + code, here, *args], capture_output=True,
                                  text=True, encoding="utf-8", timeout=180, env={**os.environ, "NUMBA_CACHE_DIR": cache_dir})
        except subprocess.TimeoutExpired:
            return None

    with tempfile.TemporaryDirectory() as tmp:
        blocker = os.path.join(tmp, "file")
        with open(blocker, "w"):
            pass
        r = run("analyze.make_numba_cache_optional(); import librosa; librosa.resample; librosa.util.localmax",
                os.path.join(blocker, "cache"))
        check("폴더를 못 만들어도 엔진을 불러옴", r and r.returncode == 0, r and r.stderr[-300:])

        if sys.platform != "win32":
            return
        denied, wav = os.path.join(tmp, "denied"), os.path.join(tmp, "song.wav")
        os.mkdir(denied)
        make_test_wav(wav, repeats=1)
        user = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ['USERNAME']}"
        subprocess.run(["icacls", denied, "/deny", f"{user}:(OI)(CI)(WD)"], check=True, capture_output=True)
        try:
            r = run("r = analyze.analyze(sys.argv[2]); assert r['key'] == 'C Major'", denied, wav)
            check("파일만 못 만드는 폴더에서도 분석 완료", r and r.returncode == 0, r.stderr[-300:] if r else "시간 초과")
            left = [f for _, _, files in os.walk(denied) for f in files]
            check("캐시 폴더에 남긴 파일 없음", not left, f"{left[:3]}")
        finally:
            subprocess.run(["icacls", denied, "/remove:d", user, "/T"], check=True, capture_output=True)


def test_app_cache_is_reused():
    """실행 파일처럼 소스가 매번 다른 폴더에 풀려도 앞서 만든 캐시를 다시 쓰고, 다른 곳에는 남기지 않는다."""
    print("\n[6.13] 앱 캐시 다시 쓰기")
    here = os.path.dirname(os.path.abspath(__file__))
    code = """
import inspect, os, sys
sys.path.insert(0, sys.argv[1])
sys.frozen = True                          # 실행 파일처럼
import analyze
analyze.app_cache_dir = sys.argv[2]
unpacked = sys.argv[3]                     # 이번 실행에 풀린 폴더
real = inspect.getfile
inspect.getfile = lambda f: os.path.join(unpacked, "librosa", "x.py") if "librosa" in str(f) else real(f)
analyze.make_numba_cache_optional()
from numba.core import event
import librosa, numpy as np
with event.install_recorder("numba:run_pass") as seen:  # 실제로 컴파일할 때만 지나는 단계
    librosa.util.localmax(np.arange(9.0)); librosa.zero_crossings(np.arange(9.0))
print(len(seen.buffer))
"""

    def run(cache, unpacked, local):
        r = subprocess.run([sys.executable, "-B", "-c", code, here, cache, unpacked], capture_output=True, text=True,
                           encoding="utf-8", timeout=180, env={**os.environ, "LOCALAPPDATA": local})
        return int(r.stdout) if r.returncode == 0 else r.stderr[-300:]

    def files(folder):
        return sorted(os.path.join(d, f) for d, _, names in os.walk(folder) for f in names)

    with tempfile.TemporaryDirectory() as tmp:
        cache, local = os.path.join(tmp, "app", "numba-cache"), os.path.join(tmp, "local")
        os.mkdir(local)
        first = run(cache, os.path.join(tmp, "_MEI1"), local)
        made = files(cache)
        second = run(cache, os.path.join(tmp, "_MEI2"), local)
        check("처음에는 컴파일해서 저장", isinstance(first, int) and first > 0 and made, first)
        check("폴더가 바뀌어도 다시 컴파일하지 않음", second == 0, second)
        check("캐시 파일이 늘지 않음", files(cache) == made)

        with open(os.path.join(tmp, "file"), "w"):
            pass
        blocked = run(os.path.join(tmp, "file", "cache"), os.path.join(tmp, "_MEI3"), local)
        check("앱 폴더를 못 써도 계산됨", isinstance(blocked, int) and blocked > 0, blocked)
        check("numba 공용 폴더에 남긴 파일 없음", not files(local), files(local)[:3])


# ---------------------------------------------------------------------------
# 7. 에러 처리
# ---------------------------------------------------------------------------

def test_error_handling():
    print("\n[8] 에러 처리")
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "analyze.py")

    r = subprocess.run([sys.executable, script, "--input", "no_such_file.mp3"],
                       capture_output=True, text=True, encoding="utf-8")
    check("없는 파일 → exit 1", r.returncode == 1, f"rc={r.returncode}")

    with tempfile.NamedTemporaryFile(suffix=".xyz", delete=False) as tf:
        bad = tf.name
    try:
        r = subprocess.run([sys.executable, script, "--input", bad],
                           capture_output=True, text=True, encoding="utf-8")
        check("미지원 포맷 → exit 1", r.returncode == 1, f"rc={r.returncode}")
    finally:
        os.unlink(bad)

    # 손상된(빈) wav 파일
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tf.write(b"not a wav file")
        corrupt = tf.name
    try:
        r = subprocess.run([sys.executable, script, "--input", corrupt],
                           capture_output=True, text=True, encoding="utf-8")
        check("손상 파일 → exit 1", r.returncode == 1, f"rc={r.returncode}")
    finally:
        os.unlink(corrupt)


# ---------------------------------------------------------------------------

def main():
    test_templates()
    test_chord_name_parsing()
    test_roman_conversion()
    test_key_estimation()
    test_smoothing()
    test_pattern_detection()
    test_beat_tracking()
    test_stereo_mixdown()
    test_stereo_delay_chord_integration()
    test_end_to_end()
    test_midi_export()
    test_tempo_octave()
    test_refine_tempo()
    test_relative_key()
    test_unwritable_numba_cache()
    test_app_cache_is_reused()
    test_error_handling()

    print("\n" + "=" * 60)
    print(f"결과: {PASS} PASS / {FAIL} FAIL")
    print("=" * 60)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
