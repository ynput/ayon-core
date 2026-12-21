"""Tests for the entity update helpers used by the integrators."""
from __future__ import annotations

import pytest

from ayon_core.plugins.loader import create_hero_version
from ayon_core.plugins.publish import (
    integrate,
    integrate_hero_version,
    integrate_traits,
)

PREPARE_CHANGES_FUNCS = [
    integrate.prepare_changes,
    integrate_hero_version.prepare_changes,
    integrate_traits.get_changed_attributes,
    create_hero_version.prepare_changes,
]


@pytest.mark.parametrize("prepare_changes", PREPARE_CHANGES_FUNCS)
def test_unchanged_data_is_not_updated(prepare_changes) -> None:
    """Keys missing from the new data are not a change.

    The server merges 'data' per key, so sending the full new data would be
    a no-op that is still checked against the user's field permissions.
    """
    old = {"name": "modelMain", "attrib": {}, "data": {"foo": 1}}
    new = {"name": "modelMain", "attrib": {}, "data": {}}
    assert prepare_changes(old, new) == {}


@pytest.mark.parametrize("prepare_changes", PREPARE_CHANGES_FUNCS)
def test_only_changed_data_keys_are_updated(prepare_changes) -> None:
    old = {"attrib": {"a": 1, "b": 2}, "data": {"foo": 1, "bar": 2}}
    new = {"attrib": {"a": 1, "b": 3}, "data": {"foo": 1, "bar": 3}}
    assert prepare_changes(old, new) == {
        "attrib": {"b": 3},
        "data": {"bar": 3},
    }
