"""Tasks widget tells whether the folder has any task."""

from __future__ import annotations

from qtpy import QtWidgets

from ayon_core.tools.common_models import TaskItem
from ayon_core.tools.utils.tasks_widget import TasksWidget


class _Controller:
    def __init__(self, task_items_by_folder_id) -> None:
        self._task_items_by_folder_id = task_items_by_folder_id

    def register_event_callback(self, topic, callback) -> None:
        pass

    def get_task_items(self, project_name, folder_id, sender=None):
        return self._task_items_by_folder_id[folder_id]

    def get_task_sorting_mode(self, project_name):
        return "name"

    def set_selected_task(self, task_id, task_name) -> None:
        pass


def _task_item(name: str, folder_id: str) -> TaskItem:
    return TaskItem(
        task_id=f"{folder_id}-{name}",
        name=name,
        label=name,
        task_type="Compositing",
        task_type_order=0,
        parent_id=folder_id,
        tags=[],
        status="",
    )


def test_has_content_only_with_tasks(qtbot):
    controller = _Controller({
        "with_tasks": [_task_item("comp", "with_tasks")],
        "without_tasks": [],
    })
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    widget = TasksWidget(controller, parent)

    for folder_id, has_content in (
        ("with_tasks", True),
        # Only the 'No task' placeholder is shown
        ("without_tasks", False),
    ):
        with qtbot.waitSignal(widget.refreshed, timeout=5000):
            widget._folder_selection_changed(
                {"project_name": "demo", "folder_id": folder_id}
            )
        assert widget.has_content is has_content
