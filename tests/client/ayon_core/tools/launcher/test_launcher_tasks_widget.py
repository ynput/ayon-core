"""Tests for the task selection of the launcher tasks widget."""

from __future__ import annotations

from collections import defaultdict

import pytest

from ayon_core.tools.common_models import TaskItem
from ayon_core.tools.launcher.ui.hierarchy_page import LauncherTasksWidget


def _task_item(folder_id: str, name: str) -> TaskItem:
    return TaskItem(
        task_id=f"{folder_id}_{name}",
        name=name,
        label=name,
        task_type=name,
        task_type_order=0,
        parent_id=folder_id,
        tags=[],
        status="",
    )


TASK_NAMES_BY_FOLDER_ID = {
    "a": ["compositing", "lighting"],
    "b": ["lighting"],
    "c": ["animation", "compositing"],
    "d": [],
}


class _Controller:
    def __init__(self) -> None:
        self.callbacks = defaultdict(list)
        self.selected_task_id = None

    def register_event_callback(self, topic, callback) -> None:
        self.callbacks[topic].append(callback)

    def get_task_items(self, project_name, folder_id, sender=None):
        return [
            _task_item(folder_id, name)
            for name in TASK_NAMES_BY_FOLDER_ID[folder_id]
        ]

    def get_task_sorting_mode(self, project_name):
        return "name"

    def set_selected_task(self, task_id, task_name) -> None:
        self.selected_task_id = task_id


@pytest.fixture
def widget(qtbot):
    controller = _Controller()
    widget = LauncherTasksWidget(controller, None)
    qtbot.addWidget(widget)
    return widget


def _select_folder(qtbot, widget, folder_id: str) -> None:
    controller = widget._controller
    with qtbot.waitSignal(widget.refreshed, timeout=5000):
        for callback in controller.callbacks["selection.folder.changed"]:
            callback({"project_name": "demo", "folder_id": folder_id})


def test_last_task_name_is_selected_again(qtbot, widget):
    controller = widget._controller
    _select_folder(qtbot, widget, "a")
    assert widget.get_selected_task_name() is None

    widget.set_selected_task("compositing")
    assert controller.selected_task_id == "a_compositing"

    # Folder without the task has no selection
    _select_folder(qtbot, widget, "b")
    assert widget.get_selected_task_name() is None
    assert controller.selected_task_id is None

    # Next folder with the task selects it again
    _select_folder(qtbot, widget, "c")
    assert widget.get_selected_task_name() == "compositing"
    assert controller.selected_task_id == "c_compositing"

    # Also after a folder without any tasks
    _select_folder(qtbot, widget, "d")
    assert widget.get_selected_task_name() is None
    _select_folder(qtbot, widget, "a")
    assert controller.selected_task_id == "a_compositing"


def test_last_task_name_follows_user_selection(qtbot, widget):
    controller = widget._controller
    _select_folder(qtbot, widget, "a")
    widget.set_selected_task("compositing")
    widget.set_selected_task("lighting")

    _select_folder(qtbot, widget, "c")
    assert widget.get_selected_task_name() is None

    _select_folder(qtbot, widget, "b")
    assert controller.selected_task_id == "b_lighting"
