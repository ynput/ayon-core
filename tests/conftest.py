"""conftest.py: pytest configuration file."""
import sys
from pathlib import Path

import pytest

client_path = Path(__file__).resolve().parent.parent / "client"

# add client path to sys.path
sys.path.append(str(client_path))


@pytest.fixture(autouse=True)
def _reset_shared_addons_manager():
    """Do not share addons manager created by one test with other tests."""
    yield
    from ayon_core.addon import set_addons_manager

    set_addons_manager(None)
