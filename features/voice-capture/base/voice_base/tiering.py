"""Tier old audio off the base to the backup tier (FR-027): archive, verify, and only then delete.

Run on the HOST, not in the container: it needs the backup repository's credentials (restic,
from the environment: RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE). The repository must be stated and
must be remote: a stale or local value in the shell would otherwise receive the only copy.
Standard library only.

    python3 -m voice_base.tiering --data ~/Documents/vault/voice              # preview
    python3 -m voice_base.tiering --data ~/Documents/vault/voice --apply      # archive and remove

Archives go into snapshots tagged `voice-archive`. A `restic forget --tag automated` never
selects them. Any forget WITHOUT a tag filter must carry `--keep-tag voice-archive`, or it will
age them out (wearable-adr-002 §4: archive, don't delete).

Before deleting anything, every archived file is read back with `restic dump` and its sha256
must equal the segment's recorded hash, as must the local file's. Only the `.opus` leaves the base; its metadata and transcript stay, and a
record in `tiered/<id>.json` says which snapshot holds the audio.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .segments import SEGMENT_ID

TAG = "voice-archive"


def candidates(root: Path, today: date, retain_days: int = 30):
    """Audio older than retain_days, already transcribed, and not yet tiered. Oldest first."""
    cutoff = today - timedelta(days=retain_days)
    out = []
    for audio in sorted(Path(root, "audio").glob("*/*/*/*.opus")):
        sid = audio.stem
        m = SEGMENT_ID.fullmatch(sid)
        if not m:
            continue
        day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        transcript = Path(root, "transcripts", *m.groups(), f"{sid}.md")
        if day <= cutoff and transcript.exists() and not Path(root, "tiered", f"{sid}.json").exists():
            out.append(sid)
    return out


def _restic(args, env):
    return subprocess.run(["restic", *args], env=env, check=True, capture_output=True, text=True).stdout


def restic_archive(paths, env, host):
    """Back the files up into a new `voice-archive` snapshot. Returns its id."""
    out = _restic(["backup", "--json", "--tag", TAG, "--host", host, *map(str, paths)], env)
    for line in out.splitlines():
        msg = json.loads(line)
        if msg.get("message_type") == "summary":
            return msg["snapshot_id"]
    raise RuntimeError("restic backup reported no snapshot")


def _expected_sha(audio: Path) -> str:
    return json.loads(audio.with_suffix(".json").read_text())["sha256"]


def restic_verify(snapshot, paths, env):
    """True only if every file reads back from the snapshot with the segment's recorded sha256,
    and the local file still has that hash too. Reads the archived bytes; a listing is not proof."""
    for p in paths:
        p = Path(p).resolve()
        want = _expected_sha(p)
        archived = subprocess.run(["restic", "dump", snapshot, str(p)], env=env, check=True, capture_output=True).stdout
        if hashlib.sha256(archived).hexdigest() != want or hashlib.sha256(p.read_bytes()).hexdigest() != want:
            return False
    return True


def restic_repository_id(env) -> str:
    return json.loads(_restic(["cat", "config"], env))["id"]


REMOTE_SCHEMES = ("sftp:", "rest:", "s3:", "b2:", "azure:", "gs:", "swift:", "rclone:")


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def tier(root, today, retain_days=30, apply=False, env=None, archive=None, verify=None, host=None,
         allow_local=False, repository_id=None):
    """Preview (apply=False) or perform the tiering. Returns a report; never raises past it."""
    root = Path(root).resolve()
    env = env if env is not None else dict(os.environ)
    host = host or os.uname().nodename
    archive = archive or (lambda paths: restic_archive(paths, env, host))
    verify = verify or (lambda snap, paths: restic_verify(snap, paths, env))
    repository_id = repository_id or (lambda: restic_repository_id(env))
    ids = candidates(root, today, retain_days)
    report = {"candidates": ids, "snapshot": None, "deleted": [], "error": None}
    if not apply or not ids:
        return report
    repo = env.get("RESTIC_REPOSITORY", "")
    if not repo:
        report["error"] = "RESTIC_REPOSITORY is not set: nothing was deleted"
        return report
    if not repo.startswith(REMOTE_SCHEMES) and not allow_local:
        report["error"] = f"{repo!r} is not a remote repository (the backup tier): nothing was deleted"
        return report
    paths = {sid: _audio(root, sid) for sid in ids}
    try:
        repo_id = repository_id()
        snap = archive(list(paths.values()))
        report["snapshot"] = snap
        if not verify(snap, list(paths.values())):
            report["error"] = f"snapshot {snap} not verified: nothing was deleted"
            return report
    except Exception as e:
        report["error"] = f"{type(e).__name__}: {e}: nothing was deleted"
        return report
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    errors = []
    for sid, audio in paths.items():
        record = root / "tiered" / f"{sid}.json"
        try:
            stone = {"id": sid, "snapshot": snap, "repository_id": repo_id, "path": str(audio),
                     "size": audio.stat().st_size, "sha256": _expected_sha(audio), "tiered_at": now}
            _write_atomic(record, json.dumps(stone))  # the record first
            try:
                audio.unlink()                          # then the delete
            except Exception:
                record.unlink(missing_ok=True)          # never claim tiered while the audio is still here
                raise
            report["deleted"].append(sid)
        except Exception as e:
            errors.append(f"{sid}: {type(e).__name__}: {e} (kept)")
    if errors:
        report["error"] = "; ".join(errors)
    return report


def _audio(root: Path, sid: str) -> Path:
    y, m, d = SEGMENT_ID.fullmatch(sid).groups()
    return root / "audio" / y / m / d / f"{sid}.opus"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tier old voice audio to the backup tier (FR-027).")
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--retain-days", type=int, default=30)
    ap.add_argument("--host", default=None, help="restic --host for the archive snapshot (match the nightly backup)")
    ap.add_argument("--apply", action="store_true", help="archive and remove; without it, only preview")
    ap.add_argument("--allow-local", action="store_true", help="accept a local repository (testing only)")
    args = ap.parse_args(argv)
    report = tier(args.data.expanduser(), date.today(), args.retain_days, args.apply, host=args.host,
                  allow_local=args.allow_local)
    print(json.dumps(report, indent=2))
    return 1 if report["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
