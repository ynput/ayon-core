"""Filter of products in the publisher instance views."""

from __future__ import annotations

from qtpy import QtCore

from ayon_core.pipeline.create import InstanceContextInfo
from ayon_core.pipeline.publish.report import CONTEXT_ID
from ayon_core.tools.publisher.constants import INSTANCE_ID_ROLE
from ayon_core.tools.publisher.models.create import InstanceItem
from ayon_core.tools.publisher.widgets.card_view_widgets import (
    InstanceCardView,
)
from ayon_core.tools.publisher.widgets.list_view_widgets import (
    InstanceListView,
)
from ayon_core.tools.publisher.widgets.widgets import matches_filter_text


def _instance(product_type: str, variant: str, folder_path: str):
    return InstanceItem(
        instance_id=f"{folder_path}/{product_type}{variant}",
        creator_identifier=f"demo.{product_type}",
        label=f"{product_type}{variant}",
        group_label=product_type.capitalize(),
        product_base_type=product_type,
        product_type=product_type,
        product_name=f"{product_type}{variant}",
        variant=variant,
        folder_path=folder_path,
        task_name="animation",
        is_active=True,
        is_mandatory=False,
        has_promised_context=False,
        parent_instance_id=None,
        parent_flags=0,
    )


class FakeController:
    """Controller with the data the instance views ask for."""

    def __init__(self):
        self.instances = [
            _instance("review", "Main", "/shots/sh040"),
            _instance("review", "Main", "/shots/sh050"),
            _instance("review", "Background", "/shots/sh050"),
            _instance("render", "Main", "/shots/sh050"),
        ]
        self.active_changes = []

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

    def set_instances_active_state(self, active_by_id):
        self.active_changes.append(dict(active_by_id))


def test_all_filter_words_must_match():
    values = ("reviewBackground", "/shots/sh050", "animation")

    assert matches_filter_text("sh050", *values)
    assert matches_filter_text("Review background", *values)
    assert matches_filter_text("  ", *values)
    assert not matches_filter_text("sh050 render", *values)


def test_card_view_shows_only_matching_products(qtbot):
    controller = FakeController()
    view = InstanceCardView(controller, None)
    qtbot.addWidget(view)
    view.refresh()
    hidden_id = "/shots/sh040/reviewMain"
    view._on_widget_selection(hidden_id, "Review", "clear")

    with qtbot.waitSignal(view.selection_changed):
        view.set_filter_text("sh050 review")

    visible_ids = {
        instance_id
        for instance_id, widget in view._widgets_by_id.items()
        if not widget.isHidden()
    }
    assert visible_ids == {
        "/shots/sh050/reviewMain", "/shots/sh050/reviewBackground"
    }
    assert view._context_widget.isHidden()
    assert view._widgets_by_group["Render"].isHidden()
    assert view.get_selected_items().instance_ids == set()

    view.set_filter_text("")

    assert not any(
        widget.isHidden() for widget in view._widgets_by_id.values()
    )
    assert not view._context_widget.isHidden()


def test_list_view_group_toggle_changes_only_matching(qtbot):
    controller = FakeController()
    view = InstanceListView(controller, None)
    qtbot.addWidget(view)
    view.set_parent_grouping(False)
    view.refresh()

    view.set_filter_text("sh050")
    tree_view = view._instance_view
    model = tree_view.model()
    hidden_ids = set()
    for row in range(model.rowCount()):
        index = model.index(row, 0)
        if model.rowCount(index):
            assert tree_view.isExpanded(index)
        for child_row in range(model.rowCount(index)):
            if tree_view.isRowHidden(child_row, index):
                child = model.index(child_row, 0, index)
                hidden_ids.add(child.data(INSTANCE_ID_ROLE))
        if tree_view.isRowHidden(row, QtCore.QModelIndex()):
            hidden_ids.add(index.data(INSTANCE_ID_ROLE))
    assert hidden_ids == {"/shots/sh040/reviewMain", CONTEXT_ID}

    view._on_group_toggle_request("Review", QtCore.Qt.Unchecked)

    assert controller.active_changes == [{
        "/shots/sh050/reviewMain": False,
        "/shots/sh050/reviewBackground": False,
    }]


def test_list_view_group_shows_active_of_visible_count(qtbot):
    controller = FakeController()
    controller.instances[1].is_active = False
    view = InstanceListView(controller, None)
    qtbot.addWidget(view)
    view.set_parent_grouping(False)
    view.refresh()
    group_widget = view._group_widgets["Review"]

    assert group_widget.count_label.text() == "2/3"
    assert group_widget.checkstate() == QtCore.Qt.PartiallyChecked

    view.set_filter_text("sh050")

    assert group_widget.count_label.text() == "1/2"
