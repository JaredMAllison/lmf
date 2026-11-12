"""The only place vdirsyncer is run. It is the only thing that talks to the network."""
import subprocess
from pathlib import Path

TIMEOUT = 300


class VdirError(Exception):
    pass


def run_vdirsyncer(config: Path, *args: str) -> str:
    """Run `vdirsyncer -c <config> <args>` and return stdout.

    List args, no shell. stdin is closed so vdirsyncer can never wait on a prompt (its
    "create this missing folder?" question then fails instead of being answered for us).
    """
    config = Path(config)
    if not config.is_file():
        raise VdirError(f"vdirsyncer config {config} is not a file")
    cmd = ["vdirsyncer", "-c", str(config), *args]
    try:
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except FileNotFoundError as e:
        raise VdirError("vdirsyncer is not installed (apt install vdirsyncer)") from e
    except subprocess.TimeoutExpired as e:
        raise VdirError(f"vdirsyncer {' '.join(args)} timed out after {TIMEOUT}s") from e
    except OSError as e:
        raise VdirError(f"could not run vdirsyncer: {e}") from e
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit status {proc.returncode}"
        raise VdirError(f"vdirsyncer {' '.join(args)} failed: {detail}")
    return proc.stdout
