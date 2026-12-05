"""Tests for 'EnumDef' attribute definition."""
from __future__ import annotations

import pytest

from ayon_core.lib.attribute_definitions import EnumDef


@pytest.mark.parametrize("value", [["a"], {"a": 1}])
def test_enum_def_convert_unhashable_value_returns_default(value):
    """Value stored while the definition was a multiselection."""
    attr_def = EnumDef("mode", items=["a", "b"], default="b")
    assert attr_def.convert_value(value) == "b"
