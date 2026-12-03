"""Tests for the publisher instance list view."""

from __future__ import annotations

from qtpy import QtCore

from ayon_core.pipeline.create import InstanceContextInfo
from ayon_core.tools.publisher.models.create import InstanceItem
from ayon_core.tools.publisher.widgets.list_view_widgets import (
    InstanceListView,
)


def _make_instance(instance_id: str, group_label: str) -> InstanceItem:
    return InstanceItem(
        instance_id=instance_id,
        creator_identifier="creator",
        label=instance_id,
        group_label=group_label,
        product_base_type="pointcache",
        product_type="pointcache",
        product_name=instance_id,
        variant="Main",
        folder_path="/shot",
        task_name="fx",
        is_active=True,
        is_mandatory=False,
        has_promised_context=False,
        parent_instance_id=None,
        parent_flags=0,
    )


class FakeController:
    """Minimal controller providing what 'InstanceListView' uses."""

    def __init__(self, instances):
        self.instances = {item.id: item for item in instances}
        self.active_changes = []

    def get_convertor_items(self):
        return {}

    def get_instance_items(self):
        return list(self.instances.values())

    def get_instances_context_info(self, instance_ids=None):
        if instance_ids is None:
            instance_ids = self.instances
        return {
            instance_id: InstanceContextInfo("/shot", "fx", True, True)
            for instance_id in instance_ids
        }

    def set_instances_active_state(self, active_by_id):
        self.active_changes.append(dict(active_by_id))


def test_group_checkbox_does_not_expand_collapsed_group(qtbot):
    """Toggling a collapsed group's checkbox must not expand the group."""
    controller = FakeController([
        _make_instance("a", "Group"),
        _make_instance("b", "Group"),
    ])
    view = InstanceListView(controller, None)
    qtbot.addWidget(view)
    view.show()
    view.refresh()

    tree = view._instance_view
    group_index = view._proxy_model.mapFromSource(
        view._group_items["Group"].index()
    )
    group_widget = view._group_widgets["Group"]
    assert not tree.isExpanded(group_index)

    qtbot.mouseClick(group_widget.toggle_checkbox, QtCore.Qt.LeftButton)

    assert controller.active_changes == [{"a": False, "b": False}]
    assert not tree.isExpanded(group_index)

    qtbot.mouseClick(group_widget.name_label, QtCore.Qt.LeftButton)
    assert tree.isExpanded(group_index)
