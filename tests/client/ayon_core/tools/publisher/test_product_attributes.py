"""Tests for publisher creator and publish plugin attribute widgets."""

from __future__ import annotations

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.lib import BoolDef, NumberDef, TextDef
from ayon_core.lib.events import Event
from ayon_core.tools.attribute_defs import BaseAttrDefWidget
from ayon_core.tools.publisher.abstract import PublishAttrDefsInfo
from ayon_core.tools.publisher.widgets.product_attributes import (
    CreatorAttrsWidget,
    PublishPluginAttrsWidget,
)

CREATE_ATTRS_TOPIC = "create.context.create.attrs.changed"
PUBLISH_ATTRS_TOPIC = "create.context.publish.attrs.changed"


class FakeController:
    """Minimal controller providing what the attribute widgets use."""

    def __init__(self):
        self.callbacks = {}
        self.creator_result = []
        self.publish_result = []
        self.create_values = []
        self.publish_values = []

    def register_event_callback(self, topic, callback):
        self.callbacks.setdefault(topic, []).append(callback)

    def emit(self, topic, data):
        event = Event(topic, data)
        for callback in self.callbacks.get(topic, []):
            callback(event)

    def get_creator_attribute_definitions(self, instance_ids):
        return self.creator_result

    def set_instances_create_attr_values(self, instance_ids, key, value):
        self.create_values.append((instance_ids, key, value))

    def get_publish_attribute_definitions(self, instance_ids, include_context):
        return self.publish_result

    def set_instances_publish_attr_values(
        self, instance_ids, plugin_name, key, value
    ):
        self.publish_values.append((instance_ids, plugin_name, key, value))


def _creator_result(attr_defs, values):
    return [
        (
            attr_def,
            {"instance": {"value": values[attr_def.key], "default": None}},
        )
        for attr_def in attr_defs
    ]


def _creator_defs(extra=False):
    attr_defs = [
        TextDef("comment", label="Comment"),
        NumberDef("count", label="Count"),
        BoolDef("extra", label="Extra"),
    ]
    if extra:
        attr_defs.append(TextDef("extra_text", label="Extra text"))
    return attr_defs


def _widgets_by_key(widget):
    # Let layouts show newly added widgets
    QtWidgets.QApplication.processEvents()
    return {
        attr_widget.attr_def.key: attr_widget
        for attr_widget in widget.findChildren(BaseAttrDefWidget)
        if not attr_widget.isHidden()
    }


def test_creator_attrs_widgets_are_reused(qtbot):
    """Equal definitions keep their widgets when definitions are reset."""
    controller = FakeController()
    values = {"comment": "a", "count": 1, "extra": False}
    controller.creator_result = _creator_result(_creator_defs(), values)
    widget = CreatorAttrsWidget(controller, None)
    qtbot.addWidget(widget)
    widget.show()
    widget.set_current_instances(["instance"])
    before = _widgets_by_key(widget)

    values = {"comment": "ab", "count": 1, "extra": True, "extra_text": ""}
    controller.creator_result = _creator_result(
        _creator_defs(extra=True), values
    )
    controller.emit(CREATE_ATTRS_TOPIC, {"instance_ids": ["instance"]})
    after = _widgets_by_key(widget)

    assert set(after) == {"comment", "count", "extra", "extra_text"}
    for key in ("comment", "count", "extra"):
        assert after[key] is before[key]
    assert after["comment"].current_value() == "ab"
    assert after["extra"].current_value() is True

    # Reused widget sends changes with the new definition
    after["comment"].set_value("abc")
    assert controller.create_values[-1] == (["instance"], "comment", "abc")

    controller.creator_result = _creator_result(_creator_defs(), values)
    controller.emit(CREATE_ATTRS_TOPIC, {"instance_ids": ["instance"]})
    final = _widgets_by_key(widget)
    assert set(final) == {"comment", "count", "extra"}
    assert after["extra_text"].isHidden()


def test_creator_attrs_changed_definition_gets_new_widget(qtbot):
    """Definition with different options is not reused."""
    controller = FakeController()
    values = {"comment": "a", "count": 1, "extra": False}
    controller.creator_result = _creator_result(_creator_defs(), values)
    widget = CreatorAttrsWidget(controller, None)
    qtbot.addWidget(widget)
    widget.show()
    widget.set_current_instances(["instance"])
    before = _widgets_by_key(widget)

    attr_defs = _creator_defs()
    attr_defs[1] = NumberDef("count", label="Count", maximum=10)
    controller.creator_result = _creator_result(attr_defs, values)
    controller.emit(CREATE_ATTRS_TOPIC, {"instance_ids": ["instance"]})
    after = _widgets_by_key(widget)

    assert after["comment"] is before["comment"]
    assert after["count"] is not before["count"]
    assert before["count"].isHidden()


def _bool_result(values_by_id):
    return [
        (
            BoolDef("flag", label="Flag"),
            {
                instance_id: {"value": value, "default": False}
                for instance_id, value in values_by_id.items()
            },
        )
    ]


@pytest.mark.parametrize("value", [True, False])
def test_creator_attrs_bool_mixed_then_single(qtbot, value):
    """Bool toggle shows the instance value again after a mixed selection."""
    controller = FakeController()
    widget = CreatorAttrsWidget(controller, None)
    qtbot.addWidget(widget)
    widget.show()

    controller.creator_result = _bool_result({"a": value})
    widget.set_current_instances(["a"])
    bool_widget = _widgets_by_key(widget)["flag"]
    checkbox = bool_widget._input_widget

    controller.creator_result = _bool_result({"a": value, "b": not value})
    widget.set_current_instances(["a", "b"])
    assert checkbox.checkState() == QtCore.Qt.PartiallyChecked

    controller.creator_result = _bool_result({"a": value})
    widget.set_current_instances(["a"])
    assert _widgets_by_key(widget)["flag"] is bool_widget
    expected = QtCore.Qt.Checked if value else QtCore.Qt.Unchecked
    assert checkbox.checkState() == expected
    assert bool_widget.current_value() is value
    assert controller.create_values == []


def _publish_result(attr_defs, values, instance_ids):
    return [
        PublishAttrDefsInfo(
            "Plugin",
            attr_defs,
            {
                attr_def.key: [
                    (instance_id, values[instance_id][attr_def.key], None)
                    for instance_id in instance_ids
                ]
                for attr_def in attr_defs
            },
            instance_ids,
            "Plugin",
        )
    ]


def test_publish_attrs_widgets_are_reused(qtbot):
    """Reused widgets show values of newly selected instances."""
    controller = FakeController()
    attr_defs = [TextDef("note", label="Note"), BoolDef("more", label="More")]
    values = {
        "a": {"note": "first", "more": False},
        "b": {"note": "second", "more": True},
    }
    controller.publish_result = _publish_result(attr_defs, values, ["a"])
    widget = PublishPluginAttrsWidget(controller, None)
    qtbot.addWidget(widget)
    widget.show()
    widget.set_current_instances(["a"], False)
    before = _widgets_by_key(widget)
    assert before["note"].current_value() == "first"

    attr_defs = [TextDef("note", label="Note"), BoolDef("more", label="More")]
    controller.publish_result = _publish_result(attr_defs, values, ["b"])
    widget.set_current_instances(["b"], False)
    after = _widgets_by_key(widget)

    assert after["note"] is before["note"]
    assert after["more"] is before["more"]
    assert after["note"].current_value() == "second"
    assert after["more"].current_value() is True

    after["note"].set_value("third")
    assert controller.publish_values[-1] == (
        ["b"], "Plugin", "note", "third"
    )
