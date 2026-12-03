import shutil
import sys
from pathlib import Path

import pytest

FEATURE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FEATURE_ROOT))

requires_hledger = pytest.mark.skipif(
    shutil.which("hledger") is None, reason="hledger binary not installed"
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
