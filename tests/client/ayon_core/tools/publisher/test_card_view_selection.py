"""Selection with Ctrl and Shift clicks in the publisher card view."""

from __future__ import annotations

from ayon_core.pipeline.create import ConvertorItem, InstanceContextInfo
from ayon_core.tools.publisher.constants import CONVERTOR_ITEM_GROUP
from ayon_core.tools.publisher.models.create import InstanceItem
from ayon_core.tools.publisher.widgets.card_view_widgets import (
    InstanceCardView,
    SelectionTypes,
)


def _instance(variant: str) -> InstanceItem:
    return InstanceItem(
        instance_id=variant,
        creator_identifier="demo.model",
        label=f"model{variant}",
        group_label="Model",
        product_base_type="model",
        product_type="model",
        product_name=f"model{variant}",
        variant=variant,
        folder_path="/shots/sh010",
        task_name="modeling",
        is_active=True,
        is_mandatory=False,
        has_promised_context=False,
        parent_instance_id=None,
        parent_flags=0,
    )


class FakeController:
    """Controller with the data the card view asks for."""

    def __init__(self):
        self.instances = [_instance(variant) for variant in "ABCD"]
        self.convertor_item = ConvertorItem("demo.legacy", "Legacy")

    def get_instance_items(self):
        return list(self.instances)

    def get_instance_items_by_id(self, instance_ids=None):
        return {
            item.id: item
            for item in self.instances
            if instance_ids is None or item.id in instance_ids
        }

    def get_instances_context_info(self, instance_ids=None):
        return {
            item.id: InstanceContextInfo(
                item.folder_path, item.task_name, True, True
            )
            for item in self.instances
        }

    def get_convertor_items(self):
        return {self.convertor_item.id: self.convertor_item}

    def get_creator_icon(self, identifier):
        return None


def _make_view(qtbot):
    controller = FakeController()
    view = InstanceCardView(controller, None)
    qtbot.addWidget(view)
    view.refresh()
    return view, controller


def test_ctrl_click_deselects_selected_convertor_item(qtbot):
    view, controller = _make_view(qtbot)
    conv_id = controller.convertor_item.id

    view._on_widget_selection(
        conv_id, CONVERTOR_ITEM_GROUP, SelectionTypes.clear
    )
    view._on_widget_selection(
        conv_id, CONVERTOR_ITEM_GROUP, SelectionTypes.extend
    )

    assert view.get_selected_items().convertor_identifiers == set()


def test_shift_click_extends_from_item_that_is_still_selected(qtbot):
    view, _ = _make_view(qtbot)

    view._on_widget_selection("D", "Model", SelectionTypes.clear)
    view._on_widget_selection("A", "Model", SelectionTypes.extend)
    view._on_widget_selection("A", "Model", SelectionTypes.extend)
    view._on_widget_selection("C", "Model", SelectionTypes.extend_to)

    assert view.get_selected_items().instance_ids == {"C", "D"}
