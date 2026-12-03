import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from dataclasses import dataclass

FEATURE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FEATURE_ROOT))

requires_hledger = pytest.mark.skipif(
    shutil.which("hledger") is None, reason="hledger binary not installed"
)

try:
    import icalendar  # noqa: F401
    _HAVE_ICALENDAR = True
except ImportError:
    _HAVE_ICALENDAR = False

requires_icalendar = pytest.mark.skipif(not _HAVE_ICALENDAR, reason="icalendar not installed")


requires_vdirsyncer = pytest.mark.skipif(
    shutil.which("vdirsyncer") is None, reason="vdirsyncer binary not installed"
)


@pytest.fixture
def vault(tmp_path) -> Path:
    """A copy of template/ configured with alice, bob, carol."""
    dest = tmp_path / "vault"
    shutil.copytree(FEATURE_ROOT / "template", dest)
    (dest / "household.yaml").write_text(
        "members:\n  - alice\n  - bob\n  - carol\n"
        "seat_holder: alice\n"
        "categories:\n  - utilities\n  - rent\n  - vehicles\n  - maintenance\n  - groceries\n"
        "shared_account: assets:shared-checking\n"
    )
    return dest


VDIR_CONF = """\
[general]
status_path = "{status}"

[pair household]
a = "local"
b = "remote"
collections = null
conflict_resolution = "b wins"

[storage local]
type = "filesystem"
path = "{local}"
fileext = ".ics"

[storage remote]
type = "filesystem"
path = "{remote}"
fileext = ".ics"
"""


@dataclass
class VdirPair:
    vault: Path
    remote: Path
    config: Path


@pytest.fixture
def vdir_pair(vault, tmp_path) -> VdirPair:
    """A vault and a filesystem "remote" paired by a real vdirsyncer config. Discover runs once."""
    local = vault / "Events" / ".ics"
    local.mkdir(parents=True, exist_ok=True)
    remote = tmp_path / "remote"
    remote.mkdir()
    config = tmp_path / "vdirsyncer.conf"
    config.write_text(VDIR_CONF.format(status=tmp_path / "status", local=local, remote=remote))
    with (vault / "household.yaml").open("a") as f:
        f.write(f"timezone: America/Los_Angeles\nvdirsyncer_config: {config}\n")
    if shutil.which("vdirsyncer"):
        subprocess.run(["vdirsyncer", "-c", str(config), "discover"], check=True,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    return VdirPair(vault, remote, config)
