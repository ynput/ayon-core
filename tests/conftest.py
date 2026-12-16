"""conftest.py: pytest configuration file."""
import gc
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


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Collect garbage right after the test body, at a safe point.

    Widgets a test hands to ``qtbot.addWidget`` are only weakly
    referenced by pytest-qt, so they become garbage as soon as the test
    function returns. They usually sit in reference cycles (signal
    connections, closures), which leaves their destruction to Python's
    cyclic garbage collector - at whatever moment it happens to run.

    pytest-qt processes Qt events right after the test body. If the
    collector runs during that, it deletes widgets while Qt is in the
    middle of delivering events to them (e.g. polishing them), which
    crashes the interpreter. Collecting here destroys them before any
    event is processed instead.
    """
    try:
        return (yield)
    finally:
        gc.collect()
