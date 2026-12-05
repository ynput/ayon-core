"""Tests for 'FileDef' value conversion."""
from __future__ import annotations

import pytest

from ayon_core.lib.attribute_definitions import FileDef


@pytest.mark.parametrize("value", ["", "  ", [""]])
def test_file_def_empty_string_is_empty_item(value):
    """Empty path must not turn into a file item named '.'."""
    attr_def = FileDef("file")
    assert attr_def.convert_value(value) == attr_def.default


@pytest.mark.parametrize("value", ["", [""]])
def test_file_def_multi_empty_string_is_empty_list(value):
    attr_def = FileDef("files", single_item=False)
    assert attr_def.convert_value(value) == []
