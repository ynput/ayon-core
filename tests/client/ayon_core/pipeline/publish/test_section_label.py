"""Tests for section label of publish plugins."""
from __future__ import annotations

import pyblish.api
import pytest

from ayon_core.lib import BoolDef
from ayon_core.pipeline.publish import (
    AYONPyblishPluginMixin,
    OptionalPyblishPluginMixin,
)


class ExtractPlain(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    pass


class ExtractLabeled(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    label = "Extract Labeled"


class SubmitFarm(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    label = "Submit to Farm"
    section_label = "Farm"


class ValidateOptional(
    pyblish.api.InstancePlugin, OptionalPyblishPluginMixin
):
    label = "Validate Optional"
    optional = True

    @classmethod
    def get_attribute_defs(cls):
        return super().get_attribute_defs() + [
            BoolDef("strict", label="Strict"),
        ]


@pytest.mark.parametrize(
    "plugin,expected",
    [
        (ExtractPlain, "ExtractPlain"),
        (ExtractLabeled, "Extract Labeled"),
        (SubmitFarm, "Farm"),
        (ValidateOptional, "Validate Optional"),
    ],
)
def test_get_section_label(plugin, expected):
    assert plugin.get_section_label() == expected


class SubmitOptional(ValidateOptional):
    section_label = "Farm"


def test_optional_toggle_section():
    """Only the toggle is in the optional section, options of the plugin
    stay in its own section."""
    toggle, option = ValidateOptional.get_attribute_defs()
    assert toggle.section == "Optional plug-ins"
    assert option.section is None


def test_optional_toggle_follows_section_label():
    toggle, option = SubmitOptional.get_attribute_defs()
    assert toggle.section == "Farm"
    assert option.section is None
