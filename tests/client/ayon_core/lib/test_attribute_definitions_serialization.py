"""Serialization roundtrip of attribute definitions."""
from __future__ import annotations

from ayon_core.lib.attribute_definitions import (
    ButtonDef,
    HiddenDef,
    deserialize_attr_def,
)


def test_hidden_def_roundtrip():
    attr_def = HiddenDef("token", default="abc")
    restored = deserialize_attr_def(attr_def.serialize())
    assert isinstance(restored, HiddenDef)
    assert restored.default == "abc"
    assert restored.visible is False


def test_button_def_roundtrip():
    attr_def = ButtonDef("refresh", None, text="Refresh")
    restored = deserialize_attr_def(attr_def.serialize())
    assert isinstance(restored, ButtonDef)
    assert restored.text == "Refresh"
    assert restored.callback is None
