"""All tunables in one place, env-driven so no vault path is hardcoded."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Config:
    vault_path: Path
    loom_url: str
    ledger_path: Path
    window_n: int
    lam: float               # query decay per turn (spec §6.1)
    mu: float                # display decay per refresh (spec §6.1)
    assistant_weight: float  # r_i for assistant turns (spec §5)
    k: float                 # mass -> length scale (spec §6.5)
    threshold: float         # display threshold (spec §6.5)
    port: int
    # Loopback by default: the panel renders vault paths derived from live
    # conversation (health logs, job-hunt notes, memory files) and the server
    # has no authentication. Binding all interfaces exposes that to every LAN
    # device and to anything reaching the LAN over WireGuard. LAN access is an
    # explicit opt-in via SB_BIND, not the default.
    bind: str = "127.0.0.1"

    @staticmethod
    def from_env() -> "Config":
        vault = Path(os.environ.get("VAULT_PATH", os.getcwd()))
        return Config(
            vault_path=vault,
            loom_url=os.environ.get("LOOM_URL", "http://127.0.0.1:8888"),
            ledger_path=Path(os.environ.get("SB_LEDGER", vault / ".suggestion-box" / "touches.jsonl")),
            window_n=int(os.environ.get("SB_WINDOW_N", "8")),
            lam=float(os.environ.get("SB_LAMBDA", "0.7")),
            mu=float(os.environ.get("SB_MU", "0.85")),
            assistant_weight=float(os.environ.get("SB_ASSISTANT_WEIGHT", "0.3")),
            k=float(os.environ.get("SB_K", "3.0")),
            threshold=float(os.environ.get("SB_THRESHOLD", "1.0")),
            port=int(os.environ.get("SB_PORT", "7834")),
            bind=os.environ.get("SB_BIND", "127.0.0.1"),
        )
