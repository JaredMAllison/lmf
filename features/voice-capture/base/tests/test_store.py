import hashlib
import io
import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from voice_base.segments import InvalidSegment
from voice_base.store import Conflict, SegmentStore
from tests.helpers import SID, meta_for, opus_bytes, put


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SegmentStore(Path(self.tmp.name))
        self.audio = opus_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def test_received_only_when_both_parts_match(self):
        s = self.store
        self.assertFalse(s.audio_path(SID).exists())
        s.put_audio(SID, io.BytesIO(self.audio), len(self.audio), hashlib.sha256(self.audio).hexdigest())
        self.assertFalse(s.received(SID))  # no metadata yet: the phone must keep its copy
        s.put_meta(SID, json.dumps(meta_for(self.audio)).encode())
        self.assertTrue(s.received(SID))

    def test_audio_that_does_not_match_its_hash_is_not_stored(self):
        with self.assertRaises(InvalidSegment):
            self.store.put_audio(SID, io.BytesIO(self.audio), len(self.audio), "0" * 64)
        self.assertFalse(self.store.audio_path(SID).exists())
        self.assertEqual([p.name for p in self.store.audio_path(SID).parent.iterdir()], [])  # no temp left

    def test_an_interrupted_upload_leaves_nothing(self):
        # Edge case: a sync interrupted mid-file is never transcribed or duplicated.
        with self.assertRaises(InvalidSegment):
            self.store.put_audio(SID, io.BytesIO(self.audio[:100]), len(self.audio), hashlib.sha256(self.audio).hexdigest())
        self.assertEqual(list(self.store.audio_path(SID).parent.iterdir()), [])

    def test_resending_is_idempotent_and_different_content_conflicts(self):
        put(self.store, self.audio)
        sha = hashlib.sha256(self.audio).hexdigest()
        self.assertEqual(self.store.put_audio(SID, io.BytesIO(self.audio), len(self.audio), sha), "same")
        other = opus_bytes(hz=880)
        with self.assertRaises(Conflict):
            self.store.put_audio(SID, io.BytesIO(other), len(other), hashlib.sha256(other).hexdigest())
        with self.assertRaises(Conflict):
            self.store.put_meta(SID, json.dumps(meta_for(self.audio, mic="open")).encode())

    def test_metadata_must_name_the_same_segment(self):
        with self.assertRaises(InvalidSegment):
            self.store.put_meta("20260929T140000Z-ffffffff", json.dumps(meta_for(self.audio)).encode())

    def test_a_torn_liveness_line_is_skipped(self):
        # Review finding: power loss mid-append leaves a partial line; lapse detection must survive it.
        self.store.record_liveness(1_000, "a16", "passive")
        with open(Path(self.tmp.name) / "liveness" / "liveness.jsonl", "a") as f:
            f.write('{"received_ms": 12')
        self.store.record_liveness(2_000, "a16", "passive")
        self.assertEqual(self.store.liveness_times(), [1_000, 2_000])

    def test_startup_sweep_removes_temp_files_left_by_a_crash(self):
        stray = self.store.audio_path(SID).parent / ".tmp-abc123"
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"half an upload")
        self.assertEqual(self.store.sweep_temp(), 1)
        self.assertFalse(stray.exists())

    def test_the_receipt_is_durable_directories_are_synced(self):
        # Review finding: a file fsync without a directory fsync can lose the rename on power loss,
        # after the phone has already deleted its copy on the receipt.
        synced = []
        with mock.patch("voice_base.store._fsync_dir", side_effect=lambda d: synced.append(Path(d))):
            put(self.store, self.audio)
        day = self.store.audio_path(SID).parent
        root = Path(self.tmp.name)
        for d in [day, day.parent, day.parent.parent, root / "audio", root]:
            self.assertIn(d, synced, f"{d} not synced")
