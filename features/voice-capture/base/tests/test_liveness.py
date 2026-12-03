import unittest

from voice_base.liveness import gaps


class Gaps(unittest.TestCase):
    def test_regular_signals_have_no_gaps(self):
        self.assertEqual(gaps(range(0, 3_600_001, 60_000), 0, 3_600_000, 300_000), [])

    def test_a_long_silence_is_a_gap(self):
        self.assertEqual(gaps([0, 60_000, 700_000, 760_000], 0, 760_000, 300_000), [(60_000, 700_000)])

    def test_an_agent_dead_right_now_is_a_gap_to_now(self):
        # FR-013: the lapse is visible while it is happening, not only after the agent returns.
        self.assertEqual(gaps([0, 60_000], 0, 1_000_000, 300_000), [(60_000, 1_000_000)])

    def test_no_signals_at_all_is_one_gap(self):
        self.assertEqual(gaps([], 0, 1_000_000, 300_000), [(0, 1_000_000)])

    def test_exactly_the_threshold_is_not_a_gap(self):
        # SC-005: "no gap longer than 5 minutes".
        self.assertEqual(gaps([0, 300_000], 0, 300_000, 300_000), [])
