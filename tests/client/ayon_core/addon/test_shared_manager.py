"""Addons manager shared across the process."""
from __future__ import annotations

import threading
import time

import pytest

from ayon_core.addon import (
    AddonsManager,
    get_addons_manager,
    reset_addons_manager,
    set_addons_manager,
)
from ayon_core.addon import base


@pytest.fixture
def init_calls(monkeypatch) -> list[AddonsManager]:
    """Replace addons initialization and record initialized managers."""
    calls: list[AddonsManager] = []

    def _initialize_addons(self):
        calls.append(self)
        # Addon calling the shared manager during initialization
        assert get_addons_manager() is self
        time.sleep(0.05)

    monkeypatch.setattr(
        AddonsManager, "initialize_addons", _initialize_addons
    )
    monkeypatch.setattr(AddonsManager, "connect_addons", lambda self: None)
    return calls


@pytest.mark.unit
def test_manager_is_initialized_once(init_calls):
    managers: list[AddonsManager] = []
    threads = [
        threading.Thread(target=lambda: managers.append(get_addons_manager()))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(init_calls) == 1
    assert all(manager is init_calls[0] for manager in managers)
    assert get_addons_manager() is init_calls[0]


@pytest.mark.unit
def test_other_thread_waits_for_initialization(monkeypatch):
    """Other threads must not receive half-initialized manager."""
    init_started = threading.Event()
    release_init = threading.Event()

    def _initialize_addons(self):
        init_started.set()
        release_init.wait(5)
        self.test_initialized = True

    monkeypatch.setattr(
        AddonsManager, "initialize_addons", _initialize_addons
    )
    monkeypatch.setattr(AddonsManager, "connect_addons", lambda self: None)

    managers: list[AddonsManager] = []
    init_thread = threading.Thread(
        target=lambda: managers.append(get_addons_manager())
    )
    init_thread.start()
    assert init_started.wait(5)

    other_thread = threading.Thread(
        target=lambda: managers.append(get_addons_manager())
    )
    other_thread.start()
    other_thread.join(0.2)
    # Still waiting for the initialization
    assert other_thread.is_alive()
    assert managers == []

    release_init.set()
    init_thread.join(5)
    other_thread.join(5)

    assert len(managers) == 2
    assert managers[0] is managers[1]
    assert all(
        getattr(manager, "test_initialized", False) for manager in managers
    )


@pytest.mark.unit
def test_set_manager_is_returned(init_calls):
    manager = AddonsManager(initialize=False)
    set_addons_manager(manager)

    assert get_addons_manager() is manager
    assert init_calls == []


@pytest.mark.unit
def test_reset_creates_new_manager(init_calls):
    manager = get_addons_manager()
    reset_addons_manager()

    assert get_addons_manager() is not manager
    assert len(init_calls) == 2


@pytest.mark.unit
def test_failed_initialization_is_not_stored(monkeypatch):
    def _initialize_addons(self):
        raise RuntimeError("Initialization failed")

    monkeypatch.setattr(
        AddonsManager, "initialize_addons", _initialize_addons
    )

    with pytest.raises(RuntimeError):
        get_addons_manager()
    assert base._SharedManagerCache.manager is None
