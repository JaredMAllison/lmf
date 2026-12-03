import sys
from pathlib import Path

import pytest

FEATURE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FEATURE_ROOT))

NOW = "2026-01-01T10:00"


@pytest.fixture
def board():
    """One area 'Kitchen' with two open tasks; roster alice/bob/carol."""
    from community_project.model import seed_board

    return seed_board(
        {
            "id": "spring-clean",
            "title": "Spring clean",
            "deadline": "2026-01-03T09:00",
            "roster": ["alice", "bob", "carol"],
            "areas": [{"name": "Kitchen", "tasks": ["Wipe counters", "Mop floor"]}],
        },
        NOW,
    )
