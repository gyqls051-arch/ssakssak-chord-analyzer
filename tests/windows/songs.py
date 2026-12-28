"""코드·조성·빠르기를 알고 있는 노래를 만든다 (Windows 기능 확인용, 보통 시험에는 끼지 않는다)."""

import numpy as np
import soundfile

SR = 44100
NOTE = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8,
        "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11}
QUALITY = {"": (0, 4, 7), "m": (0, 3, 7), "maj7": (0, 4, 7, 11), "7": (0, 4, 7, 10), "m7": (0, 3, 7, 10)}


def parse(name):
    cut = 2 if name[1:2] in ("#", "b") else 1
    return NOTE[name[:cut]], name[cut:]


def same(a, b, triads_only=False):
    """이름이 달라도(C#=Db) 같은 코드인지. triads_only 면 7음은 보지 않는다."""
    if "N.C." in (a, b):
        return a == b
    (ra, qa), (rb, qb) = parse(a), parse(b)
    if triads_only:
        qa, qb = ("m" if q.startswith("m") and q != "maj7" else "" for q in (qa, qb))
    return ra == rb and qa == qb


# 이름: 조성, BPM, 코드 줄, 코드 하나의 박, 그 밖
SONGS = {
    "C장조 팝": dict(key="C Major", bpm=120, chords="C G Am F C G F C", ext="wav"),
    "A단조 E7": dict(key="A Minor", bpm=96, chords="Am Dm E Am Am F E Am", ext="mp3"),
    "Eb장조 발라드": dict(key="Eb Major", bpm=76, chords="Eb Bb Cm Ab Eb Ab Bb Eb", ext="mp3", drums="soft"),
    "F샵단조 댄스": dict(key="F# Minor", bpm=128, chords="F#m D A E F#m Bm C# F#m", ext="flac", drums="four"),
    "Bb장조 재즈 7th": dict(key="Bb Major", bpm=110, chords="Cm7 F7 Bbmaj7 Gm7 Cm7 F7 Bbmaj7 Bbmaj7", ext="wav",
                       drums="soft"),
    "G장조 두 박 코드": dict(key="G Major", bpm=100, chords="G D Em C G C D G", chord_beats=2, ext="ogg"),
    "D장조 왈츠": dict(key="D Major", bpm=132, chords="D G A D Bm G A D", chord_beats=3, ext="wav", drums="waltz"),
    "E장조 빠른 록": dict(key="E Major", bpm=168, chords="E A B E C#m A B E", ext="mp3", distort=True),
    "F단조 피아노만": dict(key="F Minor", bpm=88, chords="Fm Db Ab Eb Fm Bbm C Fm", ext="wav", drums=None, bass=False),
    "C단조 7th 느림": dict(key="C Minor", bpm=70, chords="Cm7 Fm7 G7 Cm7 Abmaj7 Fm7 G7 Cm7", ext="mp3", drums="soft"),
    "전화 녹음 8kHz": dict(key="C Major", bpm=120, chords="C G Am F C G F C", ext="wav", rate=8000),
    "전화 녹음 8kHz mp3": dict(key="G Major", bpm=92, chords="G Em C D G C D G", ext="mp3", rate=8000),
}
SCALES = {"Major": (0, 2, 4, 5, 7, 9, 11), "Minor": (0, 2, 3, 5, 7, 8, 10)}


def _tone(note, seconds, harmonics, decay, detune=0.0):
    t = np.arange(int(seconds * SR)) / SR
    f = 440 * 2 ** ((note + detune - 69) / 12)
    y = sum(np.sin(2 * np.pi * f * k * t + k) / k ** 1.4 for k in range(1, harmonics + 1) if f * k < SR / 2.2)
    return y * np.exp(-t * decay) * np.minimum(1, t / 0.006) * np.minimum(1, (seconds - t) / 0.02)


def make(key, bpm, chords, chord_beats=4, repeats=3, drums="rock", bass=True, melody=True, distort=False,
         lead_in=0.23, seed=1, **_):
    """(소리 2채널, [(코드, 시작초, 끝초)]). 피아노 반주 + 베이스 + 드럼 + 코드에 없는 음도 지나가는 멜로디."""
    rng = np.random.default_rng(seed)
    names = chords.split() * repeats
    beat = 60.0 / bpm
    total = lead_in + len(names) * chord_beats * beat + 1.0
    comp, low, lead, drum = (np.zeros(int(total * SR) + SR) for _ in range(4))

    def add(track, at, sound, gain):
        i = int(at * SR)
        n = min(len(sound), len(track) - i)
        track[i:i + n] += sound[:n] * gain

    root, quality = key.split()
    scale = [(NOTE[root] + s) % 12 for s in SCALES[quality]]
    truth, pitch = [], 72
    for c, name in enumerate(names):
        start = lead_in + c * chord_beats * beat
        end = start + chord_beats * beat
        truth.append((name, start, end))
        chord_root, q = parse(name)
        tones = [(chord_root + i) % 12 for i in QUALITY[q]]
        for b in range(chord_beats):
            hold = (chord_beats if b == 0 else 1) * beat
            for i, pc in enumerate(tones):
                add(comp, start + b * beat + i * 0.007, _tone(55 + (pc - 55) % 12, hold, 10, 1.6),
                    (0.16 if b == 0 else 0.07) * rng.uniform(0.85, 1.1))
        if bass:
            for b in range(chord_beats):
                note = 36 + chord_root - (12 if chord_root > 7 else 0) + (7 if b % 4 == 2 else 0)
                add(low, start + b * beat, _tone(note, beat * 0.95, 5, 2.0), 0.28)
        if melody:
            at = 0.0
            while at < chord_beats:
                step = rng.choice([0.5, 1.0, 1.0, 2.0])
                step = min(step, chord_beats - at)
                near = [p for p in range(67, 85) if p % 12 in (tones if at % 1 == 0 and rng.random() < 0.7 else scale)]
                pitch = min(near, key=lambda p: abs(p - pitch - rng.integers(-4, 5)))
                add(lead, start + at * beat, _tone(pitch, step * beat * 0.95, 5, 0.8), 0.14)
                at += step
    if drums:
        def noise(sec, decay):
            t = np.arange(int(sec * SR)) / SR
            return rng.standard_normal(len(t)) * np.exp(-t * decay)
        t = np.arange(int(0.2 * SR)) / SR
        kick = np.sin(2 * np.pi * (52 * t + 90 / 30 * (1 - np.exp(-30 * t)))) * np.exp(-t * 18)
        level = {"soft": 0.4}.get(drums, 1.0)
        for b in range(len(names) * chord_beats):
            at, inside = lead_in + b * beat, b % (3 if drums == "waltz" else 4)
            if drums == "four" or inside == 0 or (drums != "waltz" and inside == 2):
                add(drum, at, kick, 0.55 * level)
            if (drums == "waltz" and inside) or (drums != "waltz" and inside % 2):
                add(drum, at, noise(0.18, 25), 0.16 * level)
            for half in (0, 0.5):
                add(drum, at + half * beat, noise(0.04, 120), 0.06 * level)
    if distort:
        comp = np.tanh(comp * 6) * 0.22
    center = low + drum + lead
    y = np.stack([center + comp * 0.9, center + np.roll(comp, 7) * 0.75])
    n = int(total * SR)
    y = y[:, :n]
    return y / np.abs(y).max() * 0.85, truth


def write(path, y, rate=SR):
    """확장자에 맞는 파일로 쓴다. rate 가 낮으면 전화 녹음처럼 한 채널로 줄인다."""
    if rate != SR:
        import scipy.signal
        from math import gcd
        g = gcd(rate, SR)
        y = scipy.signal.resample_poly(y.mean(axis=0), rate // g, SR // g)[None]
        y = y / np.abs(y).max() * 0.85
    # 긴 ogg 를 한 번에 쓰면 libsndfile 이 Windows 에서 스택이 넘쳐 꺼지므로 나눠 쓴다
    with soundfile.SoundFile(path, "w", rate, len(y)) as f:
        for i in range(0, y.shape[1], 8192):
            f.write(y[:, i:i + 8192].T.astype(np.float32))
