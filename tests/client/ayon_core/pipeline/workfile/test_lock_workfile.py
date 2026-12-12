"""Workfile lock profiles are filtered by host."""
import pytest

from ayon_core.pipeline.workfile.lock_workfile import is_workfile_lock_enabled


def _settings(profiles):
    return {"core": {"tools": {"Workfiles": {
        "workfile_lock_profiles": profiles
    }}}}


@pytest.mark.parametrize(
    "host_name, expected",
    [
        ("nuke", True),
        ("maya", False),
    ],
)
def test_lock_profile_for_other_host_does_not_apply(host_name, expected):
    settings = _settings([{"host_names": ["nuke"], "enabled": True}])
    assert is_workfile_lock_enabled(
        host_name, "project", settings
    ) is expected


def test_host_specific_profile_wins_over_generic():
    settings = _settings([
        {"host_names": [], "enabled": False},
        {"host_names": ["maya"], "enabled": True},
    ])
    assert is_workfile_lock_enabled("maya", "project", settings) is True
