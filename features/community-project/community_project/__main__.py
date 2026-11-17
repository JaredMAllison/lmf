"""CLI: `serve` runs the board server; `new` creates a project from a seed file."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .model import seed_board
from .server import make_server, now_iso
from .store import Store


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="community_project")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the board server")
    s.add_argument("--data", required=True, type=Path)
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", default=7850, type=int)
    n = sub.add_parser("new", help="create a project from a seed JSON file")
    n.add_argument("--data", required=True, type=Path)
    n.add_argument("--seed", required=True, type=Path)
    a = p.parse_args(argv)

    store = Store(a.data)
    if a.cmd == "new":
        seed = json.loads(a.seed.read_text(encoding="utf-8"))
        pid = seed.get("id", "")
        if not store.valid_id(pid):
            print(f"invalid project id {pid!r}: use a-z, 0-9 and '-' only", file=sys.stderr)
            return 2
        try:
            store.create(seed_board(seed, now_iso()))
        except FileExistsError:
            print(f"project '{pid}' already exists", file=sys.stderr)
            return 1
        print(f"created /p/{pid}")
        return 0

    server = make_server(store, a.host, a.port)
    print(f"serving on http://{a.host}:{a.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
