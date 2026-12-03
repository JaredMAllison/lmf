"""File storage for boards and their change logs. All disk I/O lives here.

Layout in the data directory:
  <id>.json         the board (replaced atomically on every save)
  <id>.log.jsonl    the change log (append-only, one JSON object per line)
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ID_RE = re.compile(r"^[a-z0-9-]{1,64}$")


class Store:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def valid_id(self, pid: str) -> bool:
        return isinstance(pid, str) and bool(ID_RE.fullmatch(pid))

    def _board_path(self, pid: str) -> Path:
        if not self.valid_id(pid):
            raise KeyError(pid)
        return self.dir / f"{pid}.json"

    def _log_path(self, pid: str) -> Path:
        if not self.valid_id(pid):
            raise KeyError(pid)
        return self.dir / f"{pid}.log.jsonl"

    def create(self, board: dict) -> None:
        path = self._board_path(board["id"])
        if path.exists():
            raise FileExistsError(board["id"])
        self.save(board)

    def load(self, pid: str) -> dict:
        path = self._board_path(pid)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise KeyError(pid) from None

    def save(self, board: dict) -> None:
        path = self._board_path(board["id"])
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(board, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def append_log(self, pid: str, entries: list[dict]) -> None:
        if not entries:
            return
        with open(self._log_path(pid), "a", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def read_log(self, pid: str) -> list[dict]:
        path = self._log_path(pid)
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a line cut short by a crash
        return out

    def list_projects(self) -> list[dict]:
        out = []
        for path in sorted(self.dir.glob("*.json")):
            pid = path.stem
            if not self.valid_id(pid):
                continue
            b = self.load(pid)
            out.append({"id": b["id"], "title": b["title"], "deadline": b["deadline"]})
        return out
