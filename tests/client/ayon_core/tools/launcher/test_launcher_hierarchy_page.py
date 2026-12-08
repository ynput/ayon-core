"""My Tasks filter of the folders and tasks in the launcher."""

from __future__ import annotations

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.lib.events import QueuedEventSystem
from ayon_core.tools.launcher.ui import hierarchy_page

ENTITY_IDS_BY_PROJECT = {
    "project_a": {"folder_ids": {"folder_a"}, "task_ids": {"task_a"}},
    "project_b": {"folder_ids": {"folder_b"}, "task_ids": {"task_b"}},
}


class _Controller:
    def __init__(self) -> None:
        self._event_system = QueuedEventSystem()
        self._project_name = None
        self.my_tasks_project_names: list[str] = []

    def register_event_callback(self, topic, callback) -> None:
        self._event_system.add_callback(topic, callback)

    def get_selected_project_name(self) -> str | None:
        return self._project_name

    def set_selected_project(self, project_name: str | None) -> None:
        self._project_name = project_name
        self._event_system.emit(
            "selection.project.changed",
            {"project_name": project_name},
            "test",
        )

    def get_my_tasks_entity_ids(self, project_name: str):
        self.my_tasks_project_names.append(project_name)
        return ENTITY_IDS_BY_PROJECT[project_name]


class _Widget(QtWidgets.QWidget):
    """Stands in for the projects, folders, tasks and workfiles widgets."""
    focused_in = QtCore.Signal()
    refreshed = QtCore.Signal()

    def __init__(self, controller, parent) -> None:
        super().__init__(parent)
        self.folder_ids_filter = None
        self.task_ids_filter = None

    def set_folder_ids_filter(self, folder_ids) -> None:
        self.folder_ids_filter = folder_ids

    def set_task_ids_filter(self, task_ids) -> None:
        self.task_ids_filter = task_ids

    def set_header_visible(self, visible: bool) -> None:
        pass

    def set_status_column_visible(self, visible: bool) -> None:
        pass

    def set_listen_to_selection_change(self, listen: bool) -> None:
        pass

    def set_selection(self, project_name: str) -> None:
        pass

    def refresh(self) -> None:
        pass


@pytest.fixture
def page(qtbot, monkeypatch):
    for name in (
        "ProjectsCombobox",
        "LauncherFoldersWidget",
        "LauncherTasksWidget",
        "WorkfilesPage",
    ):
        monkeypatch.setattr(hierarchy_page, name, _Widget)
    controller = _Controller()
    widget = hierarchy_page.HierarchyPage(controller, None)
    qtbot.addWidget(widget)
    return widget


def _open_project(page, project_name: str) -> None:
    """Open a project from the projects page, as the window does."""
    page._controller.set_selected_project(project_name)
    page.set_page_visible(True, project_name)


def _assert_filtered_by(page, project_name: str) -> None:
    entity_ids = ENTITY_IDS_BY_PROJECT[project_name]
    assert page._folders_widget.folder_ids_filter == entity_ids["folder_ids"]
    assert page._tasks_widget.task_ids_filter == entity_ids["task_ids"]


def test_my_tasks_follow_project_switch_in_combobox(page):
    _open_project(page, "project_a")
    page._filters_widget.set_my_tasks_checked(True)
    _assert_filtered_by(page, "project_a")

    page._controller.set_selected_project("project_b")
    _assert_filtered_by(page, "project_b")

    # Refresh keeps the filter of the selected project
    page.refresh()
    _assert_filtered_by(page, "project_b")


def test_my_tasks_follow_project_opened_from_projects_page(page):
    _open_project(page, "project_a")
    page._filters_widget.set_my_tasks_checked(True)

    # Back to the projects page
    page._controller.set_selected_project(None)
    page.set_page_visible(False)
    assert page._folders_widget.folder_ids_filter is None
    assert None not in page._controller.my_tasks_project_names

    _open_project(page, "project_b")
    _assert_filtered_by(page, "project_b")
