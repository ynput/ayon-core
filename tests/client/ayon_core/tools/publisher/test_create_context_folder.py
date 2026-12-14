"""Publisher selects context folder by path from loaded folders.

Create tab and folders dialog get folder path of the context, the folder
id is found in folders loaded by folders widget instead of a server query.
"""
from __future__ import annotations

import threading

from ayon_core.tools.common_models import FolderItem, TaskItem
from ayon_core.tools.publisher.widgets.create_context_widgets import (
    CreateContextWidget,
)
from ayon_core.tools.publisher.widgets.folders_dialog import FoldersDialog

PROJECT_NAME = "demo"


def _folder_item(
    folder_id: str, parent_id: str | None, path: str
) -> FolderItem:
    name = path.rsplit("/", 1)[-1]
    return FolderItem(
        entity_id=folder_id,
        parent_id=parent_id,
        name=name,
        path=path,
        folder_type="Folder",
        label=name,
        status="",
    )


FOLDER_ITEMS = {
    item.entity_id: item
    for item in (
        _folder_item("shots", None, "/shots"),
        _folder_item("sh010", "shots", "/shots/sh010"),
        _folder_item("sh020", "shots", "/shots/sh020"),
    )
}


class _Controller:
    """Publisher controller with folders loaded on 'release'.

    Server lookups of folder by path are recorded, they should not be
    needed.
    """

    def __init__(self) -> None:
        self.current_folder_path: str | None = "/shots/sh010"
        self.current_task_name: str | None = "comp"
        self.folder_path_lookups: list[str | None] = []
        self._folders_loaded = threading.Event()

    def release(self) -> None:
        """Let folders widget load folders."""
        self._folders_loaded.set()

    def register_event_callback(self, topic, callback) -> None:
        pass

    def get_current_project_name(self) -> str:
        return PROJECT_NAME

    def get_current_folder_path(self) -> str | None:
        return self.current_folder_path

    def get_current_task_name(self) -> str | None:
        return self.current_task_name

    def get_folder_id_from_path(self, folder_path):
        self.folder_path_lookups.append(folder_path)
        for folder_item in FOLDER_ITEMS.values():
            if folder_item.path == folder_path:
                return folder_item.entity_id
        return None

    def get_folder_items(self, project_name, sender=None):
        assert self._folders_loaded.wait(10), "Folders were not released"
        return dict(FOLDER_ITEMS)

    def get_folder_type_items(self, project_name, sender=None):
        return []

    def get_task_type_items(self, project_name, sender=None):
        return []

    def get_task_items(self, project_name, folder_id, sender=None):
        return [
            TaskItem(
                task_id=f"{folder_id}-{task_name}",
                name=task_name,
                label=task_name,
                task_type="Compositing",
                task_type_order=0,
                parent_id=folder_id,
                tags=[],
                status="",
            )
            for task_name in ("comp", "light")
        ]

    def get_task_sorting_mode(self, project_name):
        return "name"

    def get_thumbnail_paths(
        self,
        project_name,
        entity_type,
        entity_ids,
        use_server_fallback=True,
    ):
        return {}

    def get_my_tasks_entity_ids(self, project_name):
        return {"folder_ids": [], "task_ids": []}


def _create_context_widget(qtbot, controller):
    widget = CreateContextWidget(controller, None)
    qtbot.addWidget(widget)
    return widget


def _wait_for_context(qtbot, widget, folder_path, task_name):
    def _check():
        assert widget.get_selected_folder_path() == folder_path
        assert widget.get_selected_task_name() == task_name

    qtbot.waitUntil(_check, timeout=5000)


def test_refresh_selects_current_context_once_folders_load(qtbot):
    controller = _Controller()
    widget = _create_context_widget(qtbot, controller)

    widget.refresh()
    assert widget.get_selected_folder_path() is None

    with qtbot.waitSignal(widget._folders_widget.refreshed, timeout=5000):
        controller.release()

    _wait_for_context(qtbot, widget, "/shots/sh010", "comp")
    assert controller.folder_path_lookups == []


def test_last_requested_context_wins_while_loading(qtbot):
    controller = _Controller()
    widget = _create_context_widget(qtbot, controller)

    widget.refresh()
    widget.set_selected_context("/shots/sh020", "light")

    with qtbot.waitSignal(widget._folders_widget.refreshed, timeout=5000):
        controller.release()

    _wait_for_context(qtbot, widget, "/shots/sh020", "light")
    assert controller.folder_path_lookups == []


def test_context_is_selected_right_away_when_folders_are_loaded(qtbot):
    controller = _Controller()
    controller.release()
    widget = _create_context_widget(qtbot, controller)
    with qtbot.waitSignal(widget._folders_widget.refreshed, timeout=5000):
        widget.refresh()
    _wait_for_context(qtbot, widget, "/shots/sh010", "comp")

    widget.set_selected_context("/shots/sh020", "light")
    assert widget.get_selected_folder_path() == "/shots/sh020"
    _wait_for_context(qtbot, widget, "/shots/sh020", "light")

    # 'Go to current context' button
    widget._on_current_context_click()
    _wait_for_context(qtbot, widget, "/shots/sh010", "comp")
    assert controller.folder_path_lookups == []


def test_unknown_folder_path_clears_selection(qtbot):
    controller = _Controller()
    controller.current_folder_path = "/shots/missing"
    widget = _create_context_widget(qtbot, controller)

    widget.refresh()
    with qtbot.waitSignal(widget._folders_widget.refreshed, timeout=5000):
        controller.release()

    assert widget.get_selected_folder_path() is None
    assert controller.folder_path_lookups == []


def test_folders_dialog_selects_folder_once_folders_load(qtbot):
    controller = _Controller()
    dialog = FoldersDialog(controller)
    qtbot.addWidget(dialog)

    dialog.set_selected_folders({"/shots/missing", "/shots/sh020"})
    folders_widget = dialog._folders_widget
    assert folders_widget.get_selected_folder_path() is None

    with qtbot.waitSignal(folders_widget.refreshed, timeout=5000):
        controller.release()

    assert folders_widget.get_selected_folder_path() == "/shots/sh020"

    dialog._on_current_context_click()
    assert folders_widget.get_selected_folder_path() == "/shots/sh010"
    assert controller.folder_path_lookups == []
