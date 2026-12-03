import unittest

from voice_base.segments import parse_meta
from voice_base.transcripts import render, skipped_spans
from tests.helpers import meta_for


class Skipped(unittest.TestCase):
    def test_silence_around_and_between_speech_is_recorded(self):
        self.assertEqual(skipped_spans([(2.0, 3.0), (6.0, 7.5)], 10.0), [(0.0, 2.0), (3.0, 6.0), (7.5, 10.0)])

    def test_short_pauses_are_not_listed(self):
        self.assertEqual(skipped_spans([(0.0, 3.0), (3.5, 5.0)], 5.0), [])

    def test_no_speech_means_all_skipped(self):
        self.assertEqual(skipped_spans([], 30.0), [(0.0, 30.0)])


class Render(unittest.TestCase):
    def test_entry_is_marked_derived_and_linked_to_its_audio(self):
        # FR-007, US1 scenario 1.
        meta = parse_meta(meta_for(b"x", media_playing=[[0, 500]]))
        text = render(meta, [(0.0, " hello", -0.1), (65.2, "again ", -0.2)], "fake 1", "2026-09-29T14:05:00Z", "2026-09-29T14:00:00Z", [(1.0, 65.0)])
        self.assertIn("provenance: derived\n", text)
        self.assertIn(f"audio: audio/2026/09/29/{meta.id}.opus\n", text)
        self.assertIn("model: fake 1\n", text)
        self.assertIn("media_playing: [[0, 500]]\n", text)
        self.assertIn("skipped: [[1.0, 65.0]]\n", text)
        self.assertTrue(text.endswith("[00:00] hello\n[01:05] again\n"))

    def test_low_confidence_lines_are_marked_and_counted(self):
        # Bench test 7 (2026-09-29): whispering produced confident-sounding invented text at a
        # median avg_logprob of -0.88; real speech sat between -0.13 and -0.29.
        meta = parse_meta(meta_for(b"x"))
        text = render(meta, [(0.0, "real words", -0.15), (4.0, "the bird's going to slip", -0.88)],
                      "fake 1", "t", "t", [])
        self.assertIn("confidence_median: -0.52\n", text)
        self.assertIn("low_confidence_lines: 1\n", text)
        self.assertIn("[00:00] real words\n", text)
        self.assertIn("[00:04 low] the bird's going to slip\n", text)

