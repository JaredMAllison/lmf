"""Tiering old audio to the backup tier (FR-027): archive, verify, and only then delete locally.
The integration tests use a real restic repository in a temporary directory."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from voice_base.store import SegmentStore
from voice_base.tiering import candidates, restic_archive, tier
from tests.helpers import opus_bytes, put

OLD = "20260801T100000Z-00000001"   # 59 days before 2026-09-29
NEW = "20260925T100000Z-00000002"   # 4 days before
TODAY = date(2026, 9, 29)
HAS_RESTIC = shutil.which("restic") is not None


class Selection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = SegmentStore(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_old_transcribed_untiered_audio_is_a_candidate(self):
        put(self.store, opus_bytes(), sid=OLD)
        put(self.store, opus_bytes(), sid=NEW)
        put(self.store, opus_bytes(), sid="20260802T100000Z-00000003")  # old but never transcribed
        self.store.write_transcript(OLD, "x")
        self.store.write_transcript(NEW, "x")
        self.assertEqual(candidates(self.root, TODAY, retain_days=30), [OLD])
        (self.root / "tiered").mkdir()
        (self.root / "tiered" / f"{OLD}.json").write_text("{}")
        self.assertEqual(candidates(self.root, TODAY, retain_days=30), [])

    def test_a_dry_run_changes_nothing(self):
        put(self.store, opus_bytes(), sid=OLD)
        self.store.write_transcript(OLD, "x")
        report = tier(self.root, TODAY, retain_days=30, apply=False)
        self.assertEqual(report["candidates"], [OLD])
        self.assertEqual(report["deleted"], [])
        self.assertTrue(self.store.audio_path(OLD).exists())

    def test_nothing_is_deleted_if_verification_fails(self):
        put(self.store, opus_bytes(), sid=OLD)
        self.store.write_transcript(OLD, "x")
        report = tier(self.root, TODAY, retain_days=30, apply=True, env={"RESTIC_REPOSITORY": "sftp:x"},
                      archive=lambda paths: "snap", verify=lambda snap, paths: False, repository_id=lambda: "r1")
        self.assertEqual(report["deleted"], [])
        self.assertTrue(self.store.audio_path(OLD).exists())
        self.assertIn("not verified", report["error"])


@unittest.skipUnless(HAS_RESTIC, "restic not installed")
class WithRealRestic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "voice"
        self.store = SegmentStore(self.root)
        pw = base / "pw"
        pw.write_text("test-password\n")
        self.env = dict(os.environ, RESTIC_REPOSITORY=str(base / "repo"), RESTIC_PASSWORD_FILE=str(pw),
                        RESTIC_CACHE_DIR=str(base / "cache"))
        subprocess.run(["restic", "init"], env=self.env, check=True, capture_output=True)
        self.audio = opus_bytes()
        put(self.store, self.audio, sid=OLD)
        self.store.write_transcript(OLD, "x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_tiered_audio_is_archived_verified_then_removed_and_restorable(self):
        path = self.store.audio_path(OLD)
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, allow_local=True)
        self.assertEqual(report["deleted"], [OLD], report)
        self.assertFalse(path.exists())
        self.assertTrue(self.store.meta_path(OLD).exists())  # metadata stays local
        stone = json.loads((self.root / "tiered" / f"{OLD}.json").read_text())
        self.assertEqual(stone["snapshot"], report["snapshot"])
        self.assertEqual(stone["sha256"], hashlib.sha256(self.audio).hexdigest())
        restored = subprocess.run(["restic", "dump", report["snapshot"], str(path)], env=self.env,
                                  check=True, capture_output=True).stdout
        self.assertEqual(restored, self.audio)

    def test_archive_snapshots_are_tagged_so_the_nightly_prune_skips_them(self):
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, allow_local=True)
        snaps = json.loads(subprocess.run(["restic", "snapshots", "--json"], env=self.env, check=True,
                                          capture_output=True).stdout)
        tags = {s["short_id"]: s.get("tags", []) for s in snaps}
        self.assertEqual(tags[report["snapshot"][:8]], ["voice-archive"])

    def test_the_archive_survives_a_prune_with_no_tag_filter_when_keep_tag_is_set(self):
        # The protection that holds even if a future prune drops its tag filter: --keep-tag voice-archive.
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, host="gretchen", allow_local=True)
        for _ in range(2):
            subprocess.run(["restic", "backup", "--tag", "automated", "--host", "gretchen", str(self.root)],
                           env=self.env, check=True, capture_output=True)
        subprocess.run(["restic", "forget", "--host", "gretchen", "--group-by", "host", "--keep-last", "1",
                        "--keep-tag", "voice-archive", "--prune"], env=self.env, check=True, capture_output=True)
        restored = subprocess.run(["restic", "dump", report["snapshot"], str(self.store.audio_path(OLD))],
                                  env=self.env, check=True, capture_output=True).stdout
        self.assertEqual(restored, self.audio)

    def test_audio_changed_after_archiving_is_not_deleted(self):
        # Review finding: verification must read the archived bytes back, not trust a listing.
        path = self.store.audio_path(OLD)

        def archive_then_tamper(paths):
            snap = restic_archive(paths, self.env, "gretchen")
            path.write_bytes(path.read_bytes()[:-1] + b"X")  # same size, different content
            return snap
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, allow_local=True,
                      archive=archive_then_tamper)
        self.assertEqual(report["deleted"], [])
        self.assertTrue(path.exists())
        self.assertIn("not verified", report["error"])

    def test_a_snapshot_missing_the_file_is_not_verified(self):
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, allow_local=True,
                      archive=lambda paths: restic_archive([self.store.meta_path(OLD)], self.env, "gretchen"))
        self.assertEqual(report["deleted"], [])
        self.assertTrue(self.store.audio_path(OLD).exists())

    def test_the_record_names_the_repository_it_was_archived_to(self):
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, allow_local=True)
        stone = json.loads((self.root / "tiered" / f"{OLD}.json").read_text())
        config = json.loads(subprocess.run(["restic", "cat", "config"], env=self.env, check=True,
                                           capture_output=True).stdout)
        self.assertEqual(stone["repository_id"], config["id"])


class Repository(unittest.TestCase):
    """Review finding: the repository must be stated, not inherited from whatever the shell holds."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = SegmentStore(self.root)
        put(self.store, opus_bytes(), sid=OLD)
        self.store.write_transcript(OLD, "x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_repository_means_nothing_happens(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("RESTIC_")}
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=env)
        self.assertEqual(report["deleted"], [])
        self.assertIn("RESTIC_REPOSITORY", report["error"])

    def test_a_local_repository_is_refused_unless_allowed(self):
        env = dict(os.environ, RESTIC_REPOSITORY="/tmp/somewhere", RESTIC_PASSWORD_FILE="/tmp/pw")
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=env)
        self.assertEqual(report["deleted"], [])
        self.assertIn("not a remote", report["error"])
        self.assertTrue(self.store.audio_path(OLD).exists())

    def test_a_failure_in_the_delete_loop_is_reported_not_raised(self):
        # Review finding: tier() promised never to raise past its report.
        self.store.meta_path(OLD).write_text("not json")
        report = tier(self.root, TODAY, retain_days=30, apply=True, env={"RESTIC_REPOSITORY": "sftp:x"},
                      archive=lambda p: "snap", verify=lambda s, p: True, repository_id=lambda: "r1")
        self.assertEqual(report["deleted"], [])
        self.assertIn(OLD, report["error"])
        self.assertTrue(self.store.audio_path(OLD).exists())
        self.assertFalse((self.root / "tiered" / f"{OLD}.json").exists())
