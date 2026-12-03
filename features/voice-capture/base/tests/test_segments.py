import unittest

from voice_base.segments import InvalidSegment, check_id, day_dir, parse_meta
from tests.helpers import SID, meta_for


class SegmentIds(unittest.TestCase):
    def test_valid_id_gives_its_day(self):
        self.assertEqual(str(day_dir(SID)), "2026/09/29")

    def test_traversal_and_junk_are_refused(self):
        # Security: the id becomes a path component, so anything but the exact shape is refused.
        for bad in ["../../etc/passwd", "20260929T140000Z-0a1b2c3d/..", "", "20260929T140000Z-0A1B2C3D", SID + "\n"]:
            # A trailing newline once passed: "$" matches before it.
            with self.assertRaises(InvalidSegment, msg=repr(bad)):
                check_id(bad)


class Metadata(unittest.TestCase):
    def test_a_valid_document_parses(self):
        meta = parse_meta(meta_for(b"x"))
        self.assertEqual(meta.id, SID)
        self.assertEqual(meta.mic, "throat")

    def test_missing_and_unknown_fields_are_refused(self):
        doc = meta_for(b"x")
        del doc["mic"]
        with self.assertRaises(InvalidSegment):
            parse_meta(doc)
        with self.assertRaises(InvalidSegment):
            parse_meta(meta_for(b"x", surprise=1))

    def test_the_id_must_carry_the_start_time(self):
        # The id's timestamp files the segment by day, so it must agree with start_ms.
        with self.assertRaises(InvalidSegment):
            parse_meta(meta_for(b"x", start_ms=1_000))

    def test_values_are_checked(self):
        for override in [dict(mic="lapel"), dict(mode="loud"), dict(declared="yes"), dict(codec="mp3"),
                         dict(bitrate=24000.5), dict(end_ms=1), dict(media_playing=[[5, 1]]),
                         dict(sha256="ABC"), dict(schema=2), dict(start_ms=True)]:
            with self.assertRaises(InvalidSegment, msg=str(override)):
                parse_meta(meta_for(b"x", **override))
