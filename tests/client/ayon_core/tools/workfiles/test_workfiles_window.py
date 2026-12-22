"""Tests of the context path, files view switch and empty states."""
from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest import mock

import pytest
from qtpy import QtCore, QtTest, QtWidgets

from ayon_core.host import IWorkfileHost
from ayon_core.lib.events import emit_event
from ayon_core.style import get_default_entity_icon_color
from ayon_core.tools.common_models import TaskTypeItem, hierarchy
from ayon_core.tools.workfiles.abstract import PublishedWorkfileWrap
from ayon_core.tools.workfiles.control import BaseWorkfileController
from ayon_core.tools.workfiles.widgets.window import (
    WorkfileAreaType,
    WorkfilesToolWindow,
)
from ayon_core.ui.components.views import ServerViewManager

PROJECT_NAME = "test_project"
TASKS_BY_FOLDER_ID = {
    "sh010": ["comp", "layout"],
    "sh020": ["comp", "layout"],
}
TASK_TYPES = [
    {"name": "Comp", "shortName": "", "icon": "layers", "color": "#ff0000"},
    # Icon and color are not filled
    {"name": "Layout", "shortName": "", "icon": "", "color": None},
]


def _rest_folder(folder_id, parent_id, path):
    return {
        "id": folder_id,
        "parentId": parent_id,
        "path": path,
        "name": path.rsplit("/", 1)[-1],
        "label": None,
        "folderType": "Folder",
        "status": "open",
        "active": True,
    }


# There are enough assets to scroll shots out of the view
FOLDERS = [
    _rest_folder("assets", None, "assets"),
    *(
        _rest_folder(f"asset{idx:02d}", "assets", f"assets/asset{idx:02d}")
        for idx in range(60)
    ),
    _rest_folder("shots", None, "shots"),
    _rest_folder("sq01", "shots", "shots/sq01"),
    _rest_folder("sh010", "sq01", "shots/sq01/sh010"),
    _rest_folder("sh020", "sq01", "shots/sq01/sh020"),
]


def _task(folder_id, name):
    return {
        "id": f"{folder_id}_{name}",
        "name": name,
        "label": None,
        "type": name.capitalize(),
        "folderId": folder_id,
        "status": "open",
        "tags": [],
        "assignees": [],
        "active": True,
    }


class _Controller(BaseWorkfileController):
    """Controller with project data and workfiles that are in memory."""

    # Filenames by folder id and task name
    workarea_files = {("sh010", "comp"): ["sh010_comp_v001.ma"]}
    # Filenames by folder id
    published_files = {"sh010": ["sh010_workfileComp_v001.ma"]}

    def check_server_available(self):
        # Window does not refresh on its own when it is shown
        return False

    def process_server_events(self):
        pass

    def get_server_connection_state(self):
        return None

    def reset(self, force=False):
        self._emit_event("controller.reset.started")
        self._current_project_name = PROJECT_NAME
        # Current folder is found in cached folders
        self.get_folder_items(PROJECT_NAME)
        self._update_current_context()
        self._emit_event("controller.reset.finished")
        self.go_to_current_context()

    def get_folder_type_items(self, project_name, sender=None):
        return []

    def get_task_type_items(self, project_name, sender=None):
        return [
            TaskTypeItem.from_project_item(task_type)
            for task_type in TASK_TYPES
        ]

    def get_project_status_items(self, project_name, sender=None):
        return []

    def get_task_sorting_mode(self, project_name):
        return "type"

    def get_thumbnail_paths(self, project_name, entity_type, entity_ids, *_):
        return dict.fromkeys(entity_ids)

    def get_user_items_by_name(self):
        return {}

    def get_published_version_items(self, folder_id, rootless_paths):
        return {}

    def get_workfile_info(self, folder_id, task_id, rootless_path):
        return None

    def get_published_workfile_info(self, folder_id, representation_id):
        return PublishedWorkfileWrap()

    def get_workfile_action_items(self, *args, **kwargs):
        return []

    def get_workarea_file_items(self, folder_id, task_name):
        return [
            SimpleNamespace(
                filepath=f"/work/{name}",
                rootless_path=f"{{root}}/{name}",
                available=True,
                updated_by=None,
                workfile_entity_id=name,
                file_modified=1000.0,
            )
            for name in self.workarea_files.get((folder_id, task_name), [])
        ]

    def get_published_file_items(self, folder_id, task_id):
        return [
            SimpleNamespace(
                filepath=f"/publish/{name}",
                representation_id=name,
                available=True,
                author=None,
                file_modified=1000.0,
            )
            for name in self.published_files.get(folder_id, [])
        ]


class _FakeEventHub:
    def is_connected(self):
        return False

    def add_callbacks(self, callbacks, *, connect=True):
        pass


@pytest.fixture
def host():
    host = mock.MagicMock(spec=IWorkfileHost)
    host.name = "testhost"
    host.get_current_workfile.return_value = None
    host.get_workfile_extensions.return_value = [".ma"]
    host.get_current_context.return_value = {
        "project_name": PROJECT_NAME,
        "folder_path": "/shots/sq01/sh010",
        "task_name": "comp",
    }
    return host


@pytest.fixture
def window(qtbot, monkeypatch, host):
    monkeypatch.setattr(
        hierarchy, "_SHARED_FOLDERS_CACHE", hierarchy._SharedFoldersCache()
    )
    monkeypatch.setattr(hierarchy, "get_event_hub", _FakeEventHub)
    monkeypatch.setattr(
        hierarchy.ayon_api,
        "get_rest_folders",
        lambda *args, **kwargs: FOLDERS,
    )
    monkeypatch.setattr(
        hierarchy.ayon_api,
        "get_tasks",
        lambda project_name, folder_ids, **kwargs: [
            _task(folder_id, task_name)
            for folder_id in folder_ids
            for task_name in TASKS_BY_FOLDER_ID.get(folder_id, [])
        ],
    )
    # Views are stored on server
    for name in (
        "get_working_view",
        "get_default_project_view",
        "get_default_studio_view",
        "set_working_view",
    ):
        monkeypatch.setattr(
            ServerViewManager, name, lambda self, *args, **kwargs: None
        )

    window = WorkfilesToolWindow(_Controller(host))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window.refresh()
    _wait_for_context(qtbot, window, "sh010", "comp")
    return window


def _wait_for_context(qtbot, window, folder_id, task_name):
    controller = window._controller
    qtbot.waitUntil(
        lambda: (
            controller.get_selected_folder_id(),
            controller.get_selected_task_name(),
        ) == (folder_id, task_name),
        timeout=5000,
    )


def _click(widget):
    QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton)


def _path_part(window, text):
    return next(
        label for label in window._context_path._labels
        if label.text() == text
    )


def _is_selected_folder_visible(window):
    view = window._folders_widget._folders_view
    [index] = view.selectionModel().selectedRows()
    return view.viewport().rect().intersects(view.visualRect(index))


def _message(files_widget):
    """Message shown in place of workfiles."""
    placeholder = files_widget._files_view._placeholder
    if not placeholder.isVisible():
        return None
    # User can see it only if it is on top of the view
    siblings = [
        child for child in placeholder.parentWidget().children()
        if isinstance(child, QtWidgets.QWidget)
    ]
    assert siblings[-1] is placeholder
    return placeholder.text()


def _header_top(window, view):
    return view.header().mapTo(window, QtCore.QPoint(0, 0)).y()


def test_path_shows_current_context(window):
    context_path = window._context_path
    assert context_path.text() == "test_project/shots/sq01/sh010/comp"
    # Selection in the window does not change it
    window._folders_widget.set_selected_folder_path("/assets")
    assert context_path.text() == "test_project/shots/sq01/sh010/comp"


def _path_icon(window):
    """Name and color of the task icon in the path."""
    return next(
        (
            (label._icon, label._icon_color)
            for label in window._context_path._labels
            if label._icon
        ),
        None
    )


def test_path_shows_task_type_icon(qtbot, window, host):
    qtbot.waitUntil(
        lambda: _path_icon(window) == ("layers", "#ff0000"), timeout=5000
    )

    # Folder of the new context is not selected in the window
    host.get_current_context.return_value = {
        "project_name": PROJECT_NAME,
        "folder_path": "/shots/sq01/sh020",
        "task_name": "layout",
    }
    emit_event("taskChanged")
    # Icon of the previous task is not shown until the type is fetched
    assert _path_icon(window) is None
    qtbot.waitUntil(
        lambda: _path_icon(window) == (
            "task_alt", get_default_entity_icon_color()
        ),
        timeout=5000,
    )
    assert window._controller.get_selected_folder_id() == "sh010"


def test_task_icon_fetch_does_not_refresh_tasks_in_thread(
    qtbot, window, monkeypatch
):
    refresh_threads = []
    monkeypatch.setattr(
        window._tasks_widget._tasks_model,
        "set_context",
        lambda *args: refresh_threads.append(threading.current_thread()),
    )
    fetched = []
    monkeypatch.setattr(
        window, "_on_task_type_fetched", lambda *args: fetched.append(args)
    )
    # Tasks of the selected folder are queried again
    window._controller._hierarchy_model.reset()
    emit_event("taskChanged")

    qtbot.waitUntil(lambda: bool(fetched), timeout=5000)
    assert fetched[0][-1].name == "Comp"
    assert refresh_threads == []


@pytest.mark.parametrize("folder_name", ["shots", "sq01", "sh010"])
def test_click_on_folder_in_path(qtbot, window, folder_name):
    window._folders_widget.set_selected_folder_path("/assets/asset00")
    _wait_for_context(qtbot, window, "asset00", None)
    window._folders_widget._folders_view.collapseAll()

    _click(_path_part(window, folder_name))

    _wait_for_context(qtbot, window, folder_name, None)
    assert _is_selected_folder_visible(window)


def test_click_on_task_in_path(qtbot, window):
    window._folders_widget.set_selected_folder_path("/assets/asset00")
    _wait_for_context(qtbot, window, "asset00", None)
    window._folders_widget._folders_view.collapseAll()

    _click(_path_part(window, "comp"))

    _wait_for_context(qtbot, window, "sh010", "comp")
    assert _is_selected_folder_visible(window)


def test_click_on_task_after_click_on_its_folder(qtbot, window):
    _click(_path_part(window, "sq01"))
    _wait_for_context(qtbot, window, "sq01", None)

    _click(_path_part(window, "comp"))
    _wait_for_context(qtbot, window, "sh010", "comp")


def test_click_on_project_in_path(window):
    _click(_path_part(window, PROJECT_NAME))
    controller = window._controller
    assert controller.get_selected_folder_id() == "sh010"
    assert controller.get_selected_task_name() == "comp"


def test_path_follows_host_context(qtbot, window, host):
    host.get_current_context.return_value = {
        "project_name": PROJECT_NAME,
        "folder_path": "/shots/sq01/sh020",
        "task_name": "comp",
    }
    emit_event("taskChanged")
    assert window._context_path.text() == "test_project/shots/sq01/sh020/comp"

    _click(_path_part(window, "comp"))
    _wait_for_context(qtbot, window, "sh020", "comp")


def test_files_view_switch(window):
    files_widget = window._files_widget
    switch = window._files_view_switch
    assert files_widget._workarea_widget.isVisible()

    _click(switch._buttons[WorkfileAreaType.published])
    assert files_widget._published_widget.isVisible()
    assert not files_widget._workarea_widget.isVisible()
    # Click on the selected view does not deselect it
    _click(switch._buttons[WorkfileAreaType.published])
    assert files_widget._published_widget.isVisible()

    _click(switch._buttons[WorkfileAreaType.workarea])
    assert files_widget._workarea_widget.isVisible()


def test_redirect_changes_files_view(window):
    def _redirect(area):
        window._redirect(SimpleNamespace(
            area=area,
            folder_id=None,
            task_name=None,
            workfile_name=None,
            representation_id=None,
        ))

    _redirect(WorkfileAreaType.published)
    assert window._files_widget._published_widget.isVisible()
    _redirect(WorkfileAreaType.workarea)
    assert window._files_widget._workarea_widget.isVisible()


def test_column_headers_are_aligned(window):
    files_widget = window._files_widget
    tops = {
        _header_top(window, window._folders_widget._folders_view),
        _header_top(window, window._tasks_widget._tasks_view),
        _header_top(window, files_widget._workarea_widget._view),
    }
    window._files_view_switch.set_value(WorkfileAreaType.published)
    tops.add(_header_top(window, files_widget._published_widget._view))
    assert len(tops) == 1


def test_filters_row_has_one_height(window):
    widgets = (
        window._files_filter_input,
        window._files_view_switch,
        window._filters_widget,
    )
    assert len({
        widget.mapTo(window, QtCore.QPoint(0, 0)).y() for widget in widgets
    }) == 1
    assert len({widget.height() for widget in widgets}) == 1


def test_workarea_empty_state(qtbot, window):
    widget = window._files_widget._workarea_widget
    assert widget._proxy_model.rowCount() == 1
    assert _message(widget) is None

    window._files_filter_input.setText("missing")
    assert _message(widget) == "No workfiles match the filter"
    window._files_filter_input.setText("")
    assert _message(widget) is None

    window._controller.set_expected_selection("sh010", "layout")
    _wait_for_context(qtbot, window, "sh010", "layout")
    assert _message(widget) == "Work area is empty"
    # There are no rows used to show the message
    assert widget._model.rowCount() == 0

    window._folders_widget.set_selected_folder_path("/shots")
    _wait_for_context(qtbot, window, "shots", None)
    assert _message(widget) == "Select a folder and task to show workfiles"

    window._controller.go_to_current_context()
    _wait_for_context(qtbot, window, "sh010", "comp")
    assert _message(widget) is None
    assert widget._proxy_model.rowCount() == 1


def test_published_empty_state(qtbot, window):
    window._files_view_switch.set_value(WorkfileAreaType.published)
    widget = window._files_widget._published_widget
    assert widget._proxy_model.rowCount() == 1
    assert _message(widget) is None

    window._files_filter_input.setText("missing")
    assert _message(widget) == "No workfiles match the filter"
    window._files_filter_input.setText("")
    assert _message(widget) is None

    window._folders_widget.set_selected_folder_path("/shots")
    _wait_for_context(qtbot, window, "shots", None)
    assert _message(widget) == "No published workfiles found"
    assert widget._model.rowCount() == 0

    window._folders_widget._folders_view.clearSelection()
    _wait_for_context(qtbot, window, None, None)
    assert _message(widget) == "Select a folder to show published workfiles"
