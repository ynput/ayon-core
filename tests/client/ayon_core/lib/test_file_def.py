"""Tests for 'FileDef' attribute definition."""
from __future__ import annotations

from ayon_core.lib.attribute_definitions import FileDef, deserialize_attr_def


def test_file_def_folders_only_without_extensions():
    """'extensions=None' with 'folders=True' allows folders only."""
    attr_def = FileDef("folder", folders=True)
    assert attr_def.folders is True
    assert attr_def.extensions == set()

    restored = deserialize_attr_def(attr_def.serialize())
    assert restored == attr_def
