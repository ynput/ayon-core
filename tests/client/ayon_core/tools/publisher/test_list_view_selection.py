"""Selection set from code in the publisher list view."""

from __future__ import annotations

from ayon_core.pipeline.create import InstanceContextInfo
from ayon_core.tools.publisher.models.create import InstanceItem
from ayon_core.tools.publisher.widgets.list_view_widgets import (
    InstanceListView,
)
from ayon_core.tools.publisher.widgets.widgets import InstancesSelection


def _instance(index: int) -> InstanceItem:
    variant = f"V{index:03d}"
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
    """Controller with the data the list view asks for."""

    def __init__(self, count):
        self.instances = [_instance(index) for index in range(count)]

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
        return {}

    def get_creator_icon(self, identifier):
        return None


def test_select_many_items_emits_selection_change_once(qtbot):
    controller = FakeController(20)
    view = InstanceListView(controller, None)
    qtbot.addWidget(view)
    view.refresh()

    emitted = []
    view.selection_changed.connect(lambda: emitted.append(True))
    instance_ids = {item.id for item in controller.instances}
    view.set_selected_items(InstancesSelection(instance_ids))

    assert view.get_selected_items().instance_ids == instance_ids
    assert len(emitted) == 1
