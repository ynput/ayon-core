"""Tests for CreatedInstance and its attribute values."""
from unittest.mock import MagicMock

from ayon_core.lib import BoolDef
from ayon_core.pipeline.create import (
    BaseCreator,
    Creator,
    CreatedInstance,
)
from ayon_core.pipeline.create.structures import CreatorAttributeValues


class _BaseTestCreator(Creator):
    product_type = "model"
    product_base_type = "model"

    def create(self, *args, **kwargs):
        pass

    def collect_instances(self):
        pass

    def update_instances(self, *args, **kwargs):
        pass

    def remove_instances(self, *args, **kwargs):
        pass


class _CreatorA(_BaseTestCreator):
    identifier = "test.creator.a"
    label = "A"


class _CreatorB(_BaseTestCreator):
    identifier = "test.creator.b"
    label = "B"


def _instance_data(creator, creator_attributes=None):
    data = {
        "folderPath": "/shots/sh010",
        "task": "comp",
        "variant": "Main",
        "productName": "modelMain",
        "productType": "model",
        "creator_identifier": creator.identifier,
    }
    if creator_attributes is not None:
        data["creator_attributes"] = creator_attributes
    return data


def test_unknown_creator_attribute_does_not_leak_to_other_instances():
    """Stored value without attribute definition must stay on its instance.

    E.g. workfile with an instance from an older creator version that had
    an attribute which was removed since.
    """
    create_context = MagicMock()
    creator_a = _CreatorA({}, create_context)
    creator_b = _CreatorB({}, create_context)

    CreatedInstance.from_existing(
        _instance_data(creator_a, {"removed_attribute": "old value"}),
        creator_a,
    )
    other_instance = CreatedInstance.from_existing(
        _instance_data(creator_b), creator_b
    )

    try:
        assert "removed_attribute" not in other_instance.creator_attributes
        assert other_instance.data_to_store()["creator_attributes"] == {}
    finally:
        leaked = list(BaseCreator.instance_attr_defs)
        BaseCreator.instance_attr_defs.clear()
    assert leaked == []


def test_attribute_values_do_not_mutate_passed_attr_defs():
    attr_defs = [BoolDef("known", default=False)]
    CreatorAttributeValues(
        MagicMock(), "creator_attributes", attr_defs, {"unknown": 1}
    )
    assert [attr_def.key for attr_def in attr_defs] == ["known"]


def test_publish_attr_defs_set_again_keep_values_and_origin_data():
    creator = _CreatorA({}, MagicMock())
    instance_data = _instance_data(creator)
    instance_data["publish_attributes"] = {"PluginA": {"enabled": True}}
    instance = CreatedInstance.from_existing(instance_data, creator)

    instance.set_publish_plugin_attr_defs(
        "PluginA", [BoolDef("enabled", default=False)]
    )
    instance.publish_attributes["PluginA"]["enabled"] = False
    instance.set_publish_plugin_attr_defs(
        "PluginA", [BoolDef("enabled", default=False)]
    )

    plugin_values = instance.publish_attributes["PluginA"]
    assert plugin_values["enabled"] is False
    assert plugin_values.origin_data == {"enabled": True}
