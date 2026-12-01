"""Tests for 'AddonsManager.get_addons_info'."""
from __future__ import annotations

import pytest

from ayon_core import __version__
from ayon_core.addon import base


@pytest.mark.unit
def test_get_addons_info_lists_core_and_addons_without_client_code(
    connection,
):
    """Core reports its loaded version, addons without client code None."""
    manager = base.AddonsManager()

    assert manager.get_addons_info() == [
        {
            "name": "applications",
            "version": None,
            "server_version": "1.2.0",
        },
        {
            "name": "core",
            "version": __version__,
            "server_version": "1.0.0",
        },
    ]
