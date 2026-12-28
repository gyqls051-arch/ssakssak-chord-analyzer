"""코드·조성 이름의 표기. 플랫 조(F, Bb, Eb ...)에서는 A# 대신 Bb처럼 적는다."""

import re

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
_PITCH = {name: i for names in (NOTE_NAMES, FLAT_NAMES) for i, name in enumerate(names)}
_KEY = re.compile(r"\b([A-G][#b]?) (Major|Minor)\b")
_CONFIDENCE = re.compile(r"\(confidence: (\d+\.\d+)\)$")
_REPORT_CHORD = re.compile(r"^(\[\d+:\d\d-\d+:\d\d\] )(\S+)$")


def pitch_class(name: str) -> int:
    """음 이름을 0(C)~11(B)로. C#과 Db는 같은 값이다."""
    return _PITCH[name]


def split_root(chord: str):
    """코드 이름을 (루트, 접미사)로 분리. 루트가 없으면 (None, None)."""
    for size in (2, 1):  # 'C#'와 'Db'를 'C'·'D'보다 먼저 본다
        if chord[:size] in _PITCH:
            return chord[:size], chord[size:]
    return None, None


def uses_flats(root: str, quality: str) -> bool:
    """조표가 플랫인 조인지. 샵과 플랫이 여섯 개로 같은 조(F# Major)는 샵으로 적는다."""
    return (pitch_class(root) + (3 if quality == "Minor" else 0)) * 7 % 12 > 6


def key_name(pitch: int, quality: str) -> str:
    root = NOTE_NAMES[pitch % 12]
    return f"{FLAT_NAMES[pitch % 12] if uses_flats(root, quality) else root} {quality}"


def respell_keys(text: str) -> str:
    """글 속의 조성 이름을 모두 관례대로 고친다. 'A# Major 또는 G Minor' → 'Bb Major 또는 G Minor'."""
    return _KEY.sub(lambda m: key_name(pitch_class(m[1]), m[2]) if m[1] in _PITCH else m[0], text)


def respell_chord(chord: str, key: str) -> str:
    """코드 이름을 조성에 맞게 적는다. 조성을 모르면 그대로 둔다."""
    match = _KEY.fullmatch(key)
    root, suffix = split_root(chord)
    if root is None or match is None or match[1] not in _PITCH:
        return chord
    names = FLAT_NAMES if uses_flats(match[1], match[2]) else NOTE_NAMES
    return names[pitch_class(root)] + suffix


def confidence_label(confidence: float) -> str:
    """조성 확신도를 말로. 점수는 완벽한 입력도 0.57쯤이고 조성이 없는 소리도 0.48쯤이라 백분율이 아니다.
    저장된 글에는 소수 둘째 자리까지만 있으므로 카드와 말이 같도록 그 자리에서 맞춘다."""
    confidence = round(confidence, 2)
    return "높음" if confidence >= 0.53 else "보통" if confidence >= 0.5 else "낮음"


def respell_report(lines, key: str) -> list[str]:
    """저장된 결과 글에서 조성(확신도 숫자는 말로)과 코드 줄만 고친다. 파일 경로는 건드리지 않는다."""
    out = []
    for line in lines:
        if line.startswith("추정 조성:"):
            line = _CONFIDENCE.sub(lambda m: f"(확신도: {confidence_label(float(m[1]))})", respell_keys(line))
        else:
            line = _REPORT_CHORD.sub(lambda m: m[1] + respell_chord(m[2], key), line)
        out.append(line)
    return out
