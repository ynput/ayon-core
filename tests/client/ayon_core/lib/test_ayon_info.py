"""Tests for 'ayon_core.lib.ayon_info'."""
from __future__ import annotations

import pytest

from ayon_core.lib import ayon_info


@pytest.mark.unit
@pytest.mark.parametrize(
    "user_data, expected_level",
    [
        ({}, "user"),
        ({"isManager": True}, "manager"),
        ({"isService": True, "apiKey": "secret"}, "service"),
        ({"isAdmin": True, "isManager": True}, "admin"),
    ],
)
def test_get_ayon_user_info(monkeypatch, user_data, expected_level):
    """Level matches Settings > Users and user data is not exposed."""
    monkeypatch.setattr(
        ayon_info.ayon_api,
        "get_user",
        lambda: {
            "name": "jdoe",
            "attrib": {"fullName": "John Doe"},
            "data": user_data,
        },
    )

    assert ayon_info.get_ayon_user_info() == {
        "name": "jdoe",
        "full_name": "John Doe",
        "level": expected_level,
    }
