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
from voice_base.tiering import candidates, tier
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
        report = tier(self.root, TODAY, retain_days=30, apply=True,
                      archive=lambda paths: "snap", verify=lambda snap, paths: False)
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
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env)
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
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env)
        snaps = json.loads(subprocess.run(["restic", "snapshots", "--json"], env=self.env, check=True,
                                          capture_output=True).stdout)
        tags = {s["short_id"]: s.get("tags", []) for s in snaps}
        self.assertEqual(tags[report["snapshot"][:8]], ["voice-archive"])

    def test_the_archive_survives_even_a_host_wide_prune(self):
        # The nightly prune (ivy-backup.sh) groups by host AND paths, so every archive run is its own
        # group and would survive by accident. The tag must protect it on its own: prune by host only,
        # keeping a single automated snapshot, and the archive must still restore.
        report = tier(self.root, TODAY, retain_days=30, apply=True, env=self.env, host="gretchen")
        for _ in range(2):
            subprocess.run(["restic", "backup", "--tag", "automated", "--host", "gretchen", str(self.root)],
                           env=self.env, check=True, capture_output=True)
        subprocess.run(["restic", "forget", "--tag", "automated", "--host", "gretchen", "--group-by", "host",
                        "--keep-last", "1", "--prune"], env=self.env, check=True, capture_output=True)
        restored = subprocess.run(["restic", "dump", report["snapshot"], str(self.store.audio_path(OLD))],
                                  env=self.env, check=True, capture_output=True).stdout
        self.assertEqual(restored, self.audio)
