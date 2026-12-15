"""Publish tab shows only settings sections that have settings, aligned."""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.lib import BoolDef, UILabelDef, UISeparatorDef
from ayon_core.tools.publisher.widgets.product_info import ProductInfoWidget

INSTANCE_ID = "instance"


class FakeController:
    """Controller providing what the settings of 'ProductInfoWidget' use."""

    def __init__(self, tmp_path, creator_defs, publish_defs):
        self._tmp_path = str(tmp_path)
        self._creator_defs = creator_defs
        self._publish_defs = publish_defs

    def register_event_callback(self, topic, callback):
        pass

    def get_creator_attribute_definitions(self, instance_ids):
        return self._creator_defs

    def get_publish_attribute_definitions(
        self, instance_ids, context_selected
    ):
        return self._publish_defs

    def get_instances_context_info(self, instance_ids):
        return {}

    def get_thumbnail_paths_for_instances(self, instance_ids):
        return dict.fromkeys(instance_ids)

    def get_thumbnail_temp_dir_path(self):
        return self._tmp_path

    def are_folder_paths_valid(self, folder_paths):
        return True


def _creator_defs():
    attr_def = BoolDef("use_cache", label="Use cache", default=False)
    return [(attr_def, {INSTANCE_ID: {"value": False, "default": False}})]


def _publish_defs():
    attr_def = BoolDef("review", label="Review", default=False)
    return [SimpleNamespace(
        plugin_name="Plugin",
        plugin_label="Plugin",
        attr_defs=[attr_def],
        instance_ids=[INSTANCE_ID],
        values={"review": [(INSTANCE_ID, False, False)]},
    )]


def _make_widget(qtbot, tmp_path, creator_defs, publish_defs):
    controller = FakeController(tmp_path, creator_defs, publish_defs)
    widget = ProductInfoWidget(controller, None)
    qtbot.addWidget(widget)
    # Identity fields are not part of the settings sections
    widget.global_attrs_widget.set_current_instances = mock.Mock()
    return widget


@pytest.mark.parametrize(
    "has_creator,has_publish",
    [(True, True), (True, False), (False, True), (False, False)],
)
def test_sections_follow_settings(qtbot, tmp_path, has_creator, has_publish):
    widget = _make_widget(
        qtbot,
        tmp_path,
        _creator_defs() if has_creator else [],
        _publish_defs() if has_publish else [],
    )

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    has_settings = has_creator or has_publish
    assert widget._creator_widget.isVisibleTo(widget) is has_creator
    assert widget._publish_widget.isVisibleTo(widget) is has_publish
    assert widget._filter_widget.isVisibleTo(widget) is has_settings
    filter_section = widget._publish_widget
    if has_creator:
        filter_section = widget._creator_widget
    assert widget._filter_section is filter_section
    label = widget._no_settings_label
    assert label.isVisibleTo(widget) is not has_settings
    assert label.text() == "This product has no settings"


def test_sections_inputs_are_aligned(qtbot, tmp_path):
    publish_defs = _publish_defs()
    publish_defs[0].attr_defs[0].label = (
        "Review with burnins and a slate of the product"
    )
    widget = _make_widget(qtbot, tmp_path, _creator_defs(), publish_defs)
    widget.resize(800, 600)
    widget.show()
    qtbot.waitExposed(widget)

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])
    QtWidgets.QApplication.processEvents()

    input_x = set()
    for attrs_widget in (
        widget.creator_attrs_widget, widget.publish_attrs_widget
    ):
        input_widget = attrs_widget._attr_def_widgets[0]
        input_x.add(input_widget.mapTo(widget, QtCore.QPoint()).x())
    assert len(input_x) == 1


def test_no_settings_label_hidden_without_selection(qtbot, tmp_path):
    widget = _make_widget(qtbot, tmp_path, [], [])

    widget.set_current_instances([], False, [])

    assert not widget._no_settings_label.isVisibleTo(widget)
    assert not widget._filter_widget.isVisibleTo(widget)


@pytest.mark.parametrize(
    "extra_defs",
    [
        [UISeparatorDef("sep")],
        [UISeparatorDef("sep"), UILabelDef("Options"), UISeparatorDef("sep2")],
    ],
)
def test_optional_plugin_with_only_ui_defs_is_pooled(
    qtbot, tmp_path, extra_defs
):
    active_def = BoolDef("active", label="Validate mesh", default=True)
    publish_defs = [SimpleNamespace(
        plugin_name="ValidateMesh",
        plugin_label="Validate Mesh",
        attr_defs=[active_def, *extra_defs],
        instance_ids=[INSTANCE_ID],
        values={"active": [(INSTANCE_ID, True, True)]},
    )]
    widget = _make_widget(qtbot, tmp_path, [], publish_defs)

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    attrs_widget = widget.publish_attrs_widget
    assert [
        section.title for section in attrs_widget.get_sections()
    ] == ["Optional plug-ins"]
    visible_defs = [
        attr_widget.attr_def.key
        for attr_widget in attrs_widget._attr_def_widgets
        if attr_widget.isVisibleTo(attrs_widget)
    ]
    assert visible_defs == ["active"]


def test_section_titles_from_labels(qtbot, tmp_path):
    """Labels after a separator title sections, without html tags."""
    creator_attr_defs = [
        BoolDef("use_cache", label="Use cache", default=False),
        UISeparatorDef("sep"),
        UILabelDef("<b>Export</b>"),
        BoolDef("shaders", label="Shaders", default=False),
    ]
    creator_defs = [
        (attr_def, {INSTANCE_ID: {"value": False, "default": False}})
        for attr_def in creator_attr_defs
    ]
    publish_defs = [SimpleNamespace(
        plugin_name="ExtractUSD",
        plugin_label="Extract USD",
        attr_defs=[
            UISeparatorDef("sep"),
            UILabelDef("<b>USD &amp; Options</b>"),
            BoolDef("strip", label="Strip namespaces", default=False),
        ],
        instance_ids=[INSTANCE_ID],
        values={"strip": [(INSTANCE_ID, False, False)]},
    )]
    widget = _make_widget(qtbot, tmp_path, creator_defs, publish_defs)

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    titles = [entry.title for entry in widget._outline_widget._entries]
    assert titles == ["Product settings", "Export", "USD & Options"]
