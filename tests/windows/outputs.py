"""내보낸 파일을 열어 내용을 읽는다 (외부 MIDI 패키지 없이)."""

import re
import struct


def read_midi(path):
    """{tempo, key, notes: [(시작 박, 끝 박, 음)], program}"""
    with open(path, "rb") as f:
        data = f.read()
    assert data[:4] == b"MThd", "MIDI 머리글이 없음"
    ticks = struct.unpack(">H", data[12:14])[0]
    out = {"tempo": 0.0, "key": None, "notes": [], "program": None}
    pos, open_notes = 14, {}
    while pos < len(data):
        assert data[pos:pos + 4] == b"MTrk"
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
                body = data[pos + 3:pos + 3 + size]
                if kind == 0x51:
                    out["tempo"] = 6e7 / int.from_bytes(body, "big")
                elif kind == 0x59:
                    out["key"] = struct.unpack(">bB", body)
                pos += 3 + size
            elif status >> 4 == 0xC:
                out["program"] = data[pos + 1]
                pos += 2
            else:
                note, velocity = data[pos + 1], data[pos + 2]
                if status >> 4 == 9 and velocity:
                    open_notes[note] = now
                elif note in open_notes:
                    out["notes"].append((open_notes.pop(note) / ticks, now / ticks, note))
                pos += 3
        pos = end
    out["notes"].sort()
    return out


def midi_chords(midi):
    """[(시작 박, 끝 박, 가장 낮은 음을 뿌리로 한 음 묶음)]"""
    groups = {}
    for start, end, note in midi["notes"]:
        groups.setdefault((start, end), []).append(note)
    return [(s, e, min(n) % 12, frozenset((x - min(n)) % 12 for x in n)) for (s, e), n in sorted(groups.items())]


def read_report(path):
    """{bpm, key, segments: [(시작초, 끝초, 코드)]} — 저장된 문서에서 다시 읽는다."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    bpm = re.search(r"추정 BPM: ([\d.]+)", text)
    key = re.search(r"추정 조성: (.+?)\s+\(", text)
    segments = [(int(a) * 60 + int(b), int(c) * 60 + int(d), name) for a, b, c, d, name in
                re.findall(r"^\[(\d+):(\d\d)-(\d+):(\d\d)\] (\S+)$", text, re.M)]
    return {"text": text, "bpm": float(bpm.group(1)) if bpm else 0.0, "key": key.group(1) if key else "",
            "segments": segments}
