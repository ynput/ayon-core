"""Tests for the publisher overview widget."""

from __future__ import annotations

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.lib.events import EventSystem
from ayon_core.pipeline.create import InstanceContextInfo
from ayon_core.tools.publisher.models.create import InstanceItem
from ayon_core.tools.publisher.widgets import overview_widget
from ayon_core.tools.publisher.widgets.widgets import InstancesSelection


class FakeController:
    """Minimal controller providing what the overview and its views use."""

    def __init__(self, instance_items):
        self._event_system = EventSystem()
        self._items_by_id = {item.id: item for item in instance_items}

    def register_event_callback(self, topic, callback):
        self._event_system.add_callback(topic, callback)

    def emit(self, topic):
        self._event_system.emit(topic, {}, "test")

    def get_instance_items(self):
        return list(self._items_by_id.values())

    def get_instance_items_by_id(self, instance_ids=None):
        if instance_ids is None:
            return dict(self._items_by_id)
        return {
            instance_id: self._items_by_id.get(instance_id)
            for instance_id in instance_ids
        }

    def get_instances_context_info(self, instance_ids=None):
        if instance_ids is None:
            instance_ids = self._items_by_id
        context_info = InstanceContextInfo("/shots/sh010", "comp", True, True)
        return {instance_id: context_info for instance_id in instance_ids}

    def get_convertor_items(self):
        return {}

    def get_creator_icon(self, identifier):
        return None


class FakeCreateWidget(QtWidgets.QWidget):
    def __init__(self, controller, parent):
        super().__init__(parent)


class FakeProductInfoWidget(QtWidgets.QWidget):
    """Records each rebuild request of the attributes panel."""

    convert_requested = QtCore.Signal()

    def __init__(self, controller, parent):
        super().__init__(parent)
        self.calls = []

    def set_current_instances(
        self, instances, context_selected, convertor_identifiers
    ):
        self.calls.append(InstancesSelection(
            {instance.id for instance in instances},
            context_selected,
            set(convertor_identifiers),
        ))


def _instance_item(idx):
    return InstanceItem(
        instance_id=f"instance_{idx}",
        creator_identifier="render",
        label=f"renderMain{idx}",
        group_label="Render",
        product_base_type="render",
        product_type="render",
        product_name=f"renderMain{idx}",
        variant=f"Main{idx}",
        folder_path="/shots/sh010",
        task_name="comp",
        is_active=True,
        is_mandatory=False,
        has_promised_context=False,
        parent_instance_id=None,
        parent_flags=0,
    )


@pytest.fixture
def overview(qtbot, monkeypatch):
    monkeypatch.setattr(overview_widget, "CreateWidget", FakeCreateWidget)
    monkeypatch.setattr(
        overview_widget, "ProductInfoWidget", FakeProductInfoWidget
    )
    controller = FakeController([_instance_item(idx) for idx in range(5)])
    widget = overview_widget.OverviewWidget(controller, None)
    qtbot.addWidget(widget)
    widget.show()
    controller.emit("create.model.reset")
    return widget


def _switch(overview, view_type):
    overview._view_type_switch._buttons_by_type[view_type].click()


@pytest.mark.parametrize("view_type", ["list", "list-parent-grouping"])
def test_view_switch_rebuilds_attributes_once(overview, view_type):
    """Switching views keeps the selection and rebuilds the panel once."""
    cards = overview._product_view_cards
    panel = overview._product_attributes_widget
    panel.calls.clear()
    selection = InstancesSelection({f"instance_{idx}" for idx in range(4)})
    cards.set_selected_items(selection)
    cards.selection_changed.emit()
    assert panel.calls == [selection]

    for target in (view_type, "card", view_type):
        panel.calls.clear()
        _switch(overview, target)

        assert panel.calls == [selection]
        assert overview.get_selected_items() == selection


def test_list_view_selection_rebuilds_attributes(overview):
    """Selection change in the list view after a switch reaches the panel."""
    _switch(overview, "list")
    panel = overview._product_attributes_widget
    panel.calls.clear()

    selection = InstancesSelection({"instance_1"})
    overview._product_list_view.set_selected_items(selection)

    assert panel.calls == [selection]
