"""The phone's segment metadata, as a shared fixture. The phone's Kotlin tests produce it byte
for byte, and this test proves the base accepts it, so the two sides can't drift apart."""
import json
import unittest
from pathlib import Path

from voice_base.segments import parse_meta

FIXTURE = Path(__file__).resolve().parents[4] / "specs/004-voice-capture-stage0/contracts/segment-meta.example.json"


class Contract(unittest.TestCase):
    def test_the_base_accepts_the_phones_metadata(self):
        meta = parse_meta(json.loads(FIXTURE.read_text()))
        self.assertEqual(meta.id, "20260929T140000Z-0a1b2c3d")
        self.assertEqual(meta.media_playing, ((0, 5000), (120000, 180000)))
