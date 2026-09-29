"""Tests for the pure scoring core. No model, no audio: stdlib unittest."""

import unittest

from score_harvard import HARVARD, align, normalize, score


class Normalize(unittest.TestCase):
    def test_punctuation_case_and_contractions(self):
        # "It's" in the reference must equal "It is" in a transcript, or every read scores an error.
        self.assertEqual(normalize("It's easy, to TELL."), ["it", "is", "easy", "to", "tell"])


class Align(unittest.TestCase):
    def test_perfect_read(self):
        ops = align(["a", "b"], ["a", "b"])
        self.assertEqual([o[0] for o in ops], ["ok", "ok"])

    def test_preamble_and_signoff_are_free(self):
        # The operator speaks a position label first and "end transcription" last.
        ops = align(["a", "b"], ["position", "two", "a", "b", "end"])
        self.assertEqual([o[0] for o in ops], ["ok", "ok"])

    def test_substitution_deletion_insertion(self):
        kinds = [o[0] for o in align(["a", "b", "c"], ["a", "x", "c", "d", "c"])]
        self.assertIn("sub", kinds)
        ops = align(["a", "b", "c"], ["a", "c"])
        self.assertEqual([o[0] for o in ops], ["ok", "del", "ok"])
        ops = align(["a", "c"], ["a", "b", "c"])
        self.assertEqual([o[0] for o in ops], ["ok", "ins", "ok"])

    def test_empty_transcript_deletes_everything(self):
        self.assertEqual([o[0] for o in align(["a", "b"], [])], ["del", "del"])


class Score(unittest.TestCase):
    def test_perfect_list_scores_zero(self):
        r = score(HARVARD[1], " ".join(HARVARD[1]))
        self.assertEqual(r["errors"], 0)
        self.assertTrue(all(s["errors"] == 0 for s in r["sentences"]))

    def test_errors_land_in_the_right_sentence(self):
        text = " ".join(HARVARD[1]).replace("chopped", "top")
        r = score(HARVARD[1], text)
        self.assertEqual(r["errors"], 1)
        self.assertEqual([s["errors"] for s in r["sentences"]].index(1), 7)  # hogs sentence

    def test_reading_order_and_asides_are_not_errors(self):
        # Observed in test 4: sentences 5 and 6 swapped, then "I've messed up the order there".
        swapped = HARVARD[1][:4] + [HARVARD[1][5], HARVARD[1][4], "I've messed up the order there."] + HARVARD[1][6:]
        r = score(HARVARD[1], " ".join(swapped))
        self.assertEqual(r["errors"], 0)

    def test_skipped_sentence_counts_every_word(self):
        text = " ".join(HARVARD[1][:9])  # tenth sentence never read
        r = score(HARVARD[1], text)
        self.assertEqual(r["sentences"][9]["errors"], len(r["sentences"][9]["ref"]))

    def test_per_sentence_totals_match_overall(self):
        text = "position one " + " ".join(HARVARD[1]).replace("the smooth", "smooth") + " the end"
        r = score(HARVARD[1], text)
        self.assertEqual(sum(s["errors"] for s in r["sentences"]), r["errors"])

    def test_words_from_the_room_are_counted_as_stray(self):
        # Media rejection: a TV's speech lands between sentences; the score must not hide it.
        text = " ".join(HARVARD[1][:5]) + " breaking news tonight " + " ".join(HARVARD[1][5:])
        r = score(HARVARD[1], text)
        self.assertEqual(r["errors"], 0)
        self.assertEqual(r["stray"], ["breaking", "news", "tonight"])


if __name__ == "__main__":
    unittest.main()
