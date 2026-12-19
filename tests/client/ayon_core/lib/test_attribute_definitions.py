"""Tests for attribute definitions."""
from __future__ import annotations

from ayon_core.lib.attribute_definitions import (
    BoolDef,
    TextDef,
    UILabelDef,
    UISeparatorDef,
    deserialize_attr_def,
)


def test_text_def_syntax_default_is_none():
    attr_def = TextDef("script", multiline=True)
    assert attr_def.syntax is None


def test_text_def_syntax_roundtrip():
    attr_def = TextDef("script", multiline=True, syntax="python")
    data = attr_def.serialize()
    assert data["syntax"] == "python"

    restored = deserialize_attr_def(data)
    assert isinstance(restored, TextDef)
    assert restored.syntax == "python"
    assert restored == attr_def


def test_text_def_without_syntax_serializes_none():
    data = TextDef("script", multiline=True).serialize()
    assert data["syntax"] is None
    assert deserialize_attr_def(data).syntax is None


def test_text_def_clone_keeps_syntax():
    attr_def = TextDef("script", multiline=True, syntax="python")
    assert attr_def.clone().syntax == "python"


def test_text_def_compare_syntax():
    python_def = TextDef("script", multiline=True, syntax="python")
    plain_def = TextDef("script", multiline=True)
    assert python_def != plain_def
    assert python_def == TextDef("script", multiline=True, syntax="python")


def test_section_roundtrip():
    attr_def = BoolDef("review", label="Review", section="Review")
    data = attr_def.serialize()
    assert data["section"] == "Review"
    assert deserialize_attr_def(data).section == "Review"
    assert attr_def.clone().section == "Review"


def test_section_default_is_none():
    for attr_def in (
        BoolDef("review"),
        UILabelDef("Label"),
        UISeparatorDef("sep"),
    ):
        assert attr_def.section is None
        assert deserialize_attr_def(attr_def.serialize()).section is None


def test_section_is_not_compared():
    """Section is for UI only, like label, definitions still merge."""
    assert BoolDef("review", section="A") == BoolDef("review", section="B")
