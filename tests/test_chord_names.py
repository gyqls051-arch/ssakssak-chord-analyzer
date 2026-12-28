"""조성에 맞춘 코드 이름 표기와, 예전 최근 분석 결과의 변환을 확인한다."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_loaded = sys.modules.pop("analyze", None)  # 다른 시험이 넣은 가짜 모듈과 섞이지 않게 한다
import analyze  # noqa: E402
import chord_names  # noqa: E402
if _loaded is not None:
    sys.modules["analyze"] = _loaded


class ChordNamesTest(unittest.TestCase):
    def test_flat_keys(self):
        names = [chord_names.key_name(i, "Major") for i in range(12)]
        self.assertEqual(names, [f"{n} Major" for n in
                                 ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")])
        for key, sharp, flat in (("Bb Major", "D#m7", "Ebm7"), ("F Minor", "G#maj7", "Abmaj7")):
            self.assertEqual(chord_names.respell_chord(sharp, key), flat)
            self.assertEqual(chord_names.respell_chord(flat, key), flat)
        self.assertEqual(chord_names.respell_chord("C#m", "A Major"), "C#m")
        for same in (("N.C.", "F Major"), ("A#", ""), ("A#", "모름")):
            self.assertEqual(chord_names.respell_chord(*same), same[0])

    def test_analysis_estimates_and_parses_flat_names(self):
        names, templates = analyze.build_templates(False)
        best, _conf, scores = analyze.estimate_key(sum(templates[names.index(c)] for c in ("A#", "F", "Gm", "D#")))
        self.assertEqual((best, analyze.ambiguous_relative_key(best, scores)), ("Bb Major", "G Minor"))
        self.assertEqual(analyze.key_signature("Bb Major"), (2, -1, 0))
        self.assertEqual(analyze.split_chord_name("Bbm"), ("Bb", "m"))
        self.assertEqual(analyze.split_chord_name("B"), ("B", ""))
        self.assertEqual(analyze.chord_to_roman("Eb", "Bb", True), "IV")
        self.assertEqual(analyze.chord_to_roman("Eb", "A#", True), "IV")
        for sharp, flat in (("A#", "Bb"), ("D#m7", "Ebm7"), ("C#maj7", "Dbmaj7")):
            self.assertEqual(analyze.chord_to_midi_notes(sharp), analyze.chord_to_midi_notes(flat))

    def test_confidence_is_said_in_words(self):
        def label(chroma):
            return chord_names.confidence_label(analyze.estimate_key(chroma)[1])
        self.assertEqual(label(analyze.KS_MAJOR_PROFILE), "높음")
        self.assertEqual(label(analyze.np.ones(12)), "낮음")
        self.assertEqual(chord_names.confidence_label(0.51), "보통")
        for confidence in (0.526, 0.524, 0.496, 0.494):  # 저장된 글(소수 둘째 자리)과 카드(원래 값)가 같은 말이어야 한다
            text = chord_names.respell_report([f"추정 조성: C Major  (confidence: {confidence:.2f})"], "C Major")[0]
            self.assertIn(f"(확신도: {chord_names.confidence_label(confidence)})", text)

    def test_saved_report_changes_only_key_and_chord_lines(self):
        lines = ["파일: C:/A# Major/[0:00-0:02] A#", "추정 조성: A# Major 또는 G Minor  (confidence: 0.53)",
                 "[0:00-0:02] A#", "[59:58-60:02] D#m7", "[60:02-60:04] N.C."]
        fixed = chord_names.respell_report(lines, "Bb Major")
        self.assertEqual(fixed, ["파일: C:/A# Major/[0:00-0:02] A#", "추정 조성: Bb Major 또는 G Minor  (확신도: 높음)",
                                 "[0:00-0:02] Bb", "[59:58-60:02] Ebm7", "[60:02-60:04] N.C."])
        self.assertEqual(chord_names.respell_report(fixed, "Bb Major"), fixed)


if __name__ == "__main__":
    unittest.main()
