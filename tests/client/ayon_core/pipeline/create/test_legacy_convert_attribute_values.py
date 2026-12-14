"""Publish plugins with the legacy 'convert_attribute_values' signature.

Legacy plugins implement 'convert_attribute_values(cls, attribute_values)'
and return converted publish attributes.
"""
from __future__ import annotations

from unittest.mock import patch

import pyblish.api
import pytest

from ayon_core.lib import TextDef
from ayon_core.pipeline import AYONPyblishPluginMixin
from ayon_core.pipeline.create import (
    CreateContext,
    CreatedInstance,
    Creator,
    deregister_creator_plugin,
    register_creator_plugin,
)
from ayon_core.pipeline.plugin_discover import DiscoverResult


def _convert(plugin_name, attribute_values):
    values = dict(attribute_values.get(plugin_name) or {})
    if values.get("value") == "old":
        values["value"] = "converted"
    return {plugin_name: values}


class _LegacyInstancePlugin(
    pyblish.api.InstancePlugin, AYONPyblishPluginMixin
):
    families = ["model"]

    @classmethod
    def get_attribute_defs(cls):
        return [TextDef("value")]

    @classmethod
    def convert_attribute_values(cls, attribute_values):
        return _convert(cls.__name__, attribute_values)


class _LegacyContextPlugin(
    pyblish.api.ContextPlugin, AYONPyblishPluginMixin
):
    @classmethod
    def get_attribute_defs(cls):
        return [TextDef("value")]

    @classmethod
    def convert_attribute_values(cls, attribute_values):
        return _convert(cls.__name__, attribute_values)


class _Host:
    name = "test"

    def get_current_context(self):
        return {
            "project_name": "project",
            "folder_path": "/shots/sh010",
            "task_name": "comp",
        }

    def get_context_data(self):
        return {
            "publish_attributes": {
                _LegacyContextPlugin.__name__: {"value": "old"},
            },
        }

    def update_context_data(self, data, changes):
        pass

    def get_context_title(self):
        return "Test"


class _TestCreator(Creator):
    identifier = "test.legacy.convert"
    label = "Test"
    product_base_type = "model"
    product_type = "model"

    def collect_instances(self):
        instance = CreatedInstance.from_existing(
            {
                "folderPath": "/shots/sh010",
                "task": "comp",
                "variant": "Main",
                "productName": "modelMain",
                "productType": "model",
                "creator_identifier": self.identifier,
                "publish_attributes": {
                    _LegacyInstancePlugin.__name__: {"value": "old"},
                },
            },
            self,
        )
        self._add_instance_to_context(instance)

    def create(self, *args, **kwargs):
        pass

    def update_instances(self, *args, **kwargs):
        pass

    def remove_instances(self, *args, **kwargs):
        pass


@pytest.fixture
def create_context():
    def discover():
        result = DiscoverResult(pyblish.api.Plugin)
        result.plugins = [_LegacyInstancePlugin, _LegacyContextPlugin]
        return result

    context_module = "ayon_core.pipeline.create.context"
    register_creator_plugin(_TestCreator)
    try:
        with patch(
            f"{context_module}.ayon_api.get_folders", lambda *a, **kw: []
        ), patch(
            f"{context_module}.ayon_api.get_tasks", lambda *a, **kw: []
        ), patch(
            f"{context_module}.get_project_settings", lambda *a, **kw: {}
        ), patch(
            "ayon_core.pipeline.publish.publish_plugins_discover", discover
        ):
            yield CreateContext(_Host())
    finally:
        deregister_creator_plugin(_TestCreator)


def test_legacy_instance_values_are_converted(create_context):
    instance, = create_context.instances
    values = instance.publish_attributes[_LegacyInstancePlugin.__name__]
    assert values["value"] == "converted"


def test_legacy_context_values_are_converted(create_context):
    values = create_context.publish_attributes[_LegacyContextPlugin.__name__]
    assert values["value"] == "converted"
