import tempfile
import unittest
from pathlib import Path

from voice_base.store import SegmentStore
from voice_base.worker import WorkerStatus, run_once, worker_pass
from tests.helpers import SID, FakeTranscriber, opus_bytes, put


class Worker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SegmentStore(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_received_segments_become_transcripts_oldest_first(self):
        # SC-001 at the base; edge case "transcripts arrive late and in order".
        late, early = "20260929T150000Z-00000002", "20260929T140000Z-00000001"
        put(self.store, opus_bytes(1.0), sid=late)
        put(self.store, opus_bytes(2.0), sid=early)
        fake = FakeTranscriber()
        self.assertEqual(run_once(self.store, fake, lambda: 0), 2)
        self.assertEqual(len(fake.seen), 2)
        self.assertAlmostEqual(fake.seen[0] / 16000, 2.0, delta=0.05)  # the early one went first
        text = self.store.transcript_path(early).read_text()
        self.assertIn("[00:00] hello there", text)
        self.assertEqual(self.store.pending(), [])

    def test_nothing_is_written_to_any_inbox(self):
        # FR-007: transcripts go to their own store only.
        put(self.store, opus_bytes())
        run_once(self.store, FakeTranscriber(), lambda: 0)
        written = sorted(str(p.relative_to(self.tmp.name)) for p in Path(self.tmp.name).rglob("*") if p.is_file())
        self.assertEqual(written, [f"audio/2026/09/29/{SID}.json", f"audio/2026/09/29/{SID}.opus", f"transcripts/2026/09/29/{SID}.md"])

    def test_a_failure_is_recorded_and_does_not_block_the_queue(self):
        put(self.store, opus_bytes(), sid="20260929T140000Z-00000001")
        put(self.store, opus_bytes(), sid="20260929T140000Z-00000002")
        self.assertEqual(run_once(self.store, FakeTranscriber(fail_on=1), lambda: 0), 1)
        self.assertIn("model fell over", self.store.error_path("20260929T140000Z-00000001").read_text())
        self.assertTrue(self.store.transcript_path("20260929T140000Z-00000002").exists())
        self.assertEqual(self.store.pending(), [])  # the failed one is not retried forever

    def test_undecodable_audio_is_an_error_not_a_crash(self):
        junk = b"not opus at all"
        put(self.store, junk)
        self.assertEqual(run_once(self.store, FakeTranscriber(), lambda: 0), 0)
        self.assertTrue(self.store.error_path(SID).exists())

    def test_a_segment_that_killed_the_process_becomes_an_error_on_restart(self):
        # Review finding: an OOM or native crash never reaches `except`, and the segment would
        # go first again after every restart.
        put(self.store, opus_bytes())
        self.store.begin_attempt(SID)  # the process died here
        recovered = self.store.recover_attempts()  # the next start
        self.assertEqual(recovered, [SID])
        self.assertIn("process ended", self.store.error_path(SID).read_text())
        self.assertEqual(self.store.pending(), [])

    def test_a_finished_attempt_leaves_no_marker(self):
        put(self.store, opus_bytes())
        run_once(self.store, FakeTranscriber(), lambda: 0)
        self.assertEqual(self.store.recover_attempts(), [])


class BrokenStore(SegmentStore):
    def pending(self):
        raise PermissionError("errors/ is not writable")


class WorkerLoop(unittest.TestCase):
    def test_a_failing_pass_is_recorded_and_the_loop_survives(self):
        # Review finding: an exception escaping the loop ended the thread while /health said ok.
        with tempfile.TemporaryDirectory() as d:
            status = WorkerStatus()
            worker_pass(BrokenStore(Path(d)), FakeTranscriber(), lambda: 5_000, status)  # must not raise
            self.assertIn("PermissionError", status.last_error)
            self.assertIsNone(status.last_ok_ms)

    def test_a_good_pass_records_when_it_finished(self):
        with tempfile.TemporaryDirectory() as d:
            status = WorkerStatus()
            worker_pass(SegmentStore(Path(d)), FakeTranscriber(), lambda: 7_000, status)
            self.assertEqual(status.last_ok_ms, 7_000)
            self.assertIsNone(status.last_error)
