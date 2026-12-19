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
        self.on_publish_value_set = None

    def register_event_callback(self, topic, callback):
        pass

    def get_creator_attribute_definitions(self, instance_ids):
        return self._creator_defs

    def get_publish_attribute_definitions(
        self, instance_ids, context_selected
    ):
        return self._publish_defs

    def set_instances_publish_attr_values(
        self, instance_ids, plugin_name, key, value
    ):
        if self.on_publish_value_set is not None:
            self.on_publish_value_set(plugin_name, key, value)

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
        section_label="Plugin",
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
def test_optional_plugin_with_only_ui_defs(qtbot, tmp_path, extra_defs):
    """Section of the plugin without options has no title."""
    active_def = BoolDef(
        "active",
        label="Validate mesh",
        default=True,
        section="Optional plug-ins",
    )
    publish_defs = [SimpleNamespace(
        plugin_name="ValidateMesh",
        section_label="Validate Mesh",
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


def _creator_info(attr_defs):
    return [
        (attr_def, {INSTANCE_ID: {"value": False, "default": False}})
        for attr_def in attr_defs
    ]


def _plugin_info(plugin_name, section_label, attr_defs, values=None):
    values = values or {}
    return SimpleNamespace(
        plugin_name=plugin_name,
        section_label=section_label,
        attr_defs=attr_defs,
        instance_ids=[INSTANCE_ID],
        values={
            attr_def.key: [
                (INSTANCE_ID, values.get(attr_def.key, False), False)
            ]
            for attr_def in attr_defs
            if attr_def.is_value_def
        },
    )


def _visible_keys(attrs_widget):
    return [
        attr_widget.attr_def.key
        for attr_widget in attrs_widget._attr_def_widgets
        if attr_widget.isVisibleTo(attrs_widget)
    ]


def _widgets_by_key(attrs_widget):
    return {
        attr_widget.attr_def.key: attr_widget
        for attr_widget in attrs_widget._attr_def_widgets
    }


def test_section_titles(qtbot, tmp_path):
    """Plugin options are titled by the plugin section label.

    Labels are rows, also a label after a separator.
    """
    creator_defs = _creator_info([
        BoolDef("use_cache", label="Use cache", default=False),
        UISeparatorDef("sep"),
        UILabelDef("<b>Export</b>"),
        BoolDef("shaders", label="Shaders", default=False),
    ])
    publish_defs = [_plugin_info("ExtractUSD", "Extract USD", [
        UISeparatorDef("sep"),
        UILabelDef("USD Options", key="usd_label"),
        BoolDef("strip", label="Strip namespaces", default=False),
        UISeparatorDef("sep_end"),
    ])]
    widget = _make_widget(qtbot, tmp_path, creator_defs, publish_defs)

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    titles = [entry.title for entry in widget._outline_widget._entries]
    assert titles == ["Product settings", "Extract USD"]
    assert _visible_keys(widget.publish_attrs_widget) == [
        "usd_label", "strip"
    ]


def test_publish_sections_from_definitions(qtbot, tmp_path):
    """Definition 'section' wins over section label of the plugin.

    Options of several plugins with the same section are in one section.
    Toggle of the only plugin in a section is in the section title.
    Sections with only toggles are after sections with options.
    """
    publish_defs = [
        _plugin_info("ValidateC", "Validate C", [
            BoolDef(
                "active",
                label="Validate C",
                default=True,
                section="Optional plug-ins",
            ),
        ], {"active": True}),
        _plugin_info("ExtractA", "Extract A", [
            BoolDef("active", label="Extract A", default=True),
            BoolDef("a_option", label="A option", default=False),
            BoolDef("a_farm", label="A on farm", section="Farm"),
        ], {"active": True}),
        _plugin_info("SubmitB", "Farm", [
            BoolDef("b_farm", label="B on farm", default=False),
        ]),
    ]
    widget = _make_widget(qtbot, tmp_path, [], publish_defs)

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    attrs_widget = widget.publish_attrs_widget
    sections = attrs_widget.get_sections()
    assert [section.title for section in sections] == [
        "Extract A", "Farm", "Optional plug-ins"
    ]
    toggles = [
        attr_widget
        for attr_widget in attrs_widget._attr_def_widgets
        if attr_widget.attr_def.key == "active"
    ]
    assert toggles[0].parent() is sections[0].anchor
    assert toggles[1].parent() is not sections[2].anchor
    assert _visible_keys(attrs_widget) == [
        "active", "a_option", "a_farm", "b_farm", "active"
    ]


def test_plugin_toggle_disables_options_in_all_sections(qtbot, tmp_path):
    publish_defs = [_plugin_info("ExtractA", "Extract A", [
        BoolDef("active", label="Extract A", default=True),
        BoolDef("a_option", label="A option", default=False),
        BoolDef("a_locked", label="A locked", enabled=False),
        BoolDef("a_farm", label="A on farm", section="Farm"),
    ], {"active": False})]
    widget = _make_widget(qtbot, tmp_path, [], publish_defs)
    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])
    attrs_widget = widget.publish_attrs_widget
    widgets = _widgets_by_key(attrs_widget)
    sections = attrs_widget.get_sections()
    assert sections[0].enabled is False
    assert not widgets["a_option"].isEnabled()
    assert not widgets["a_farm"].isEnabled()

    toggle = widgets["active"]
    attrs_widget._input_value_changed(True, toggle.attr_def.id)

    assert sections[0].enabled is True
    assert widgets["a_option"].isEnabled()
    assert widgets["a_farm"].isEnabled()
    assert not widgets["a_locked"].isEnabled()


def test_toggle_that_changes_definitions(qtbot, tmp_path):
    """Definitions changed by a toggle are refreshed before it returns.

    Options of the other plugin, equal to the old ones, keep their state.
    """
    active_by_plugin = {"ExtractA": True, "ExtractB": True}

    def get_publish_defs():
        return [
            _plugin_info(plugin_name, plugin_name, [
                BoolDef("active", label=plugin_name, default=True),
                BoolDef("option", label="Option", visible=active),
            ], {"active": active})
            for plugin_name, active in active_by_plugin.items()
        ]

    widget = _make_widget(qtbot, tmp_path, [], get_publish_defs())
    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])
    attrs_widget = widget.publish_attrs_widget
    controller = attrs_widget._controller

    def on_publish_value_set(plugin_name, key, value):
        active_by_plugin[plugin_name] = value
        controller._publish_defs = get_publish_defs()
        attrs_widget._refresh_content()

    controller.on_publish_value_set = on_publish_value_set
    toggle = next(
        attr_widget
        for attr_widget in attrs_widget._attr_def_widgets
        if attr_widget.attr_def.label == "ExtractA"
    )
    attrs_widget._input_value_changed(False, toggle.attr_def.id)

    options = [
        attr_widget
        for attr_widget in attrs_widget._attr_def_widgets
        if attr_widget.attr_def.key == "option"
        and attr_widget.isVisibleTo(attrs_widget)
    ]
    assert len(options) == 1
    assert options[0].isEnabled()


def test_reused_option_widget_is_enabled(qtbot, tmp_path):
    """Widget disabled by plugin toggle is enabled when reused."""
    off_defs = [_plugin_info("ExtractA", "Extract A", [
        BoolDef("active", label="Extract A", default=True),
        BoolDef("a_option", label="A option", default=False),
    ], {"active": False})]
    widget = _make_widget(qtbot, tmp_path, [], off_defs)
    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])
    attrs_widget = widget.publish_attrs_widget
    option_widget = _widgets_by_key(attrs_widget)["a_option"]
    assert not option_widget.isEnabled()

    attrs_widget._controller._publish_defs = [
        _plugin_info("ExtractA", "Extract A", [
            BoolDef("a_option", label="A option", default=False),
        ])
    ]
    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    assert _widgets_by_key(attrs_widget)["a_option"] is option_widget
    assert option_widget.isEnabled()


def test_creator_sections_after_settings_without_section(qtbot, tmp_path):
    creator_defs = _creator_info([
        BoolDef("first", label="First", default=False),
        BoolDef("cached", label="Cached", section="Cache"),
        BoolDef("second", label="Second", default=False),
    ])
    widget = _make_widget(qtbot, tmp_path, creator_defs, [])

    widget.set_current_instances([SimpleNamespace(id=INSTANCE_ID)], False, [])

    attrs_widget = widget.creator_attrs_widget
    sections = attrs_widget.get_sections()
    assert [section.title for section in sections] == [
        "Product settings", "Cache"
    ]
    layout = attrs_widget._attr_def_layout
    widgets = _widgets_by_key(attrs_widget)
    rows = {
        key: layout.getItemPosition(layout.indexOf(widgets[key]))[0]
        for key in ("first", "second", "cached")
    }
    header_row = layout.getItemPosition(layout.indexOf(sections[1].anchor))[0]
    assert rows["first"] < rows["second"] < header_row < rows["cached"]

    attrs_widget.set_filter_text("first")
    assert sections[1].anchor.isHidden()
