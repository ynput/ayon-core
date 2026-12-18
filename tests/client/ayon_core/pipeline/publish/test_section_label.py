"""Tests for section label of publish plugins."""
from __future__ import annotations

import pyblish.api
import pytest

from ayon_core.pipeline.publish import AYONPyblishPluginMixin


class ExtractPlain(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    pass


class ExtractLabeled(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    label = "Extract Labeled"


class SubmitFarm(pyblish.api.InstancePlugin, AYONPyblishPluginMixin):
    label = "Submit to Farm"
    section_label = "Farm"


@pytest.mark.parametrize(
    "plugin,expected",
    [
        (ExtractPlain, "ExtractPlain"),
        (ExtractLabeled, "Extract Labeled"),
        (SubmitFarm, "Farm"),
    ],
)
def test_get_section_label(plugin, expected):
    assert plugin.get_section_label() == expected
