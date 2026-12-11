"""Tests for view preferences and window state of tools."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from qtpy import QtCore, QtWidgets
from qtpy.QtTest import QTest

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.tools.common_models import ProjectItem
from ayon_core.tools.utils import WindowStateKeeper
from ayon_core.tools.utils.folders_widget import (
    FoldersFiltersWidget,
    FoldersWidget,
)
from ayon_core.tools.utils.projects_widget import ProjectsWidget
from ayon_core.tools.utils.tasks_widget import TasksWidget
from ayon_core.tools.workfiles.widgets.files_widget_workarea import (
    WorkAreaFilesWidget,
)
from ayon_core.ui.components import AYMenu
from ayon_core.ui.components.task_queue import shutdown_task_queue


class _Controller:
    """Controller of a tool with thumbnails and view preferences."""

    def __init__(self, preferences=None):
        self.preferences = preferences or {}
        self.stored = []
        self.thumbnail_calls = []
        # Holds back preferences until set
        self.release = threading.Event()
        self.release.set()

    def register_event_callback(self, topic, callback) -> None:
        pass

    def get_thumbnail_paths(self, project_name, entity_type, entity_ids):
        self.thumbnail_calls.append(entity_ids)
        return {}

    def get_view_preferences(self, view_name):
        self.release.wait(10)
        return dict(self.preferences.get(view_name, {}))

    def set_view_preference(self, view_name, key, value) -> None:
        self.stored.append((view_name, key, value))


class _ProjectsController(_Controller):
    def __init__(self, preferences=None):
        super().__init__(preferences)
        self.selected_projects = []

    def get_project_items(self, sender=None):
        return [
            ProjectItem(name, True, False, MaterialSymbolsIcon("map"))
            for name in ("demo", "test")
        ]

    def set_selected_project(self, project_name):
        self.selected_projects.append(project_name)


class _ControllerWithoutPreferences:
    def register_event_callback(self, topic, callback) -> None:
        pass


@pytest.fixture
def task_queue(qapp):
    yield
    shutdown_task_queue()


@pytest.fixture
def menus(monkeypatch):
    """Context menus that would be shown, instead of showing them."""
    shown = []
    monkeypatch.setattr(
        AYMenu, "exec_", lambda menu, *args: shown.append(menu)
    )
    return shown


@pytest.fixture
def show_folders_widget(qtbot):
    parents = []

    def _show(controller):
        parent = QtWidgets.QWidget()
        qtbot.addWidget(parent)
        parents.append(parent)
        widget = FoldersWidget(controller, parent)
        # Default of the tool, as in launcher
        widget.set_status_column_visible(True)
        parent.resize(300, 200)
        parent.show()
        return widget

    return _show


def _open_menu(view, menus) -> AYMenu:
    view.customContextMenuRequested.emit(QtCore.QPoint(1, 1))
    return menus[-1]


def _get_action(menu: QtWidgets.QMenu, text: str) -> QtWidgets.QAction:
    for action in menu.actions():
        if action.text() == text:
            return action
        submenu = action.menu()
        if submenu is not None:
            for sub_action in submenu.actions():
                if sub_action.text() == text:
                    return sub_action
    raise AssertionError(f"Menu has no action '{text}'")


def test_preferences_are_applied(qtbot, task_queue, show_folders_widget):
    controller = _Controller({
        "folders": {"thumbnails": False, "status": False, "row_height": 48}
    })
    widget = show_folders_widget(controller)
    view = widget._folders_view
    label_delegate = view.itemDelegateForColumn(0)

    qtbot.waitUntil(lambda: label_delegate.get_row_height() == 48)
    assert view.itemDelegateForColumn(1).get_row_height() == 48
    assert view.isColumnHidden(1)
    assert not widget._thumbnails_painter.is_enabled()
    # Thumbnails are as high as rows allow
    assert widget._thumbnails_painter.get_thumbnail_height() == 44


def test_thumbnails_wait_for_preferences(
    qtbot, task_queue, show_folders_widget
):
    controller = _Controller()
    controller.release.clear()
    widget = show_folders_widget(controller)
    painter = widget._thumbnails_painter

    # Not known yet whether the user wants them
    qtbot.wait(50)
    assert not painter.is_enabled()

    controller.release.set()
    qtbot.waitUntil(painter.is_enabled)
    # Defaults of the tool are kept
    assert not widget._folders_view.isColumnHidden(1)


def test_menu_changes_are_applied_and_stored(
    qtbot, task_queue, menus, show_folders_widget
):
    controller = _Controller()
    widget = show_folders_widget(controller)
    view = widget._folders_view
    painter = widget._thumbnails_painter
    qtbot.waitUntil(painter.is_enabled)

    menu = _open_menu(view, menus)
    assert _get_action(menu, "Show thumbnails").isChecked()
    assert _get_action(menu, "Show status").isChecked()
    assert _get_action(menu, "Small").isChecked()

    _get_action(menu, "Show thumbnails").trigger()
    _get_action(menu, "Show status").trigger()
    _get_action(menu, "Large").trigger()

    assert not painter.is_enabled()
    assert view.isColumnHidden(1)
    assert view.itemDelegateForColumn(0).get_row_height() == 48
    assert controller.stored == [
        ("folders", "thumbnails", False),
        ("folders", "status", False),
        ("folders", "row_height", 48),
    ]

    menu = _open_menu(view, menus)
    assert not _get_action(menu, "Show thumbnails").isChecked()
    assert _get_action(menu, "Large").isChecked()
    _get_action(menu, "Small").trigger()
    assert controller.stored[-1] == ("folders", "row_height", None)
    # Height of the style
    assert view.itemDelegateForColumn(0).get_row_height() == 24
    assert painter.get_thumbnail_height() == 20


def test_change_before_preferences_received_is_kept(
    qtbot, task_queue, menus, show_folders_widget
):
    controller = _Controller({"folders": {"status": True}})
    controller.release.clear()
    widget = show_folders_widget(controller)
    view = widget._folders_view

    _get_action(_open_menu(view, menus), "Show status").trigger()
    controller.release.set()
    qtbot.waitUntil(widget._thumbnails_painter.is_enabled)

    assert view.isColumnHidden(1)


def test_tasks_widget_uses_own_preferences(qtbot, task_queue):
    controller = _Controller({
        "folders": {"row_height": 48},
        "tasks": {"row_height": 32},
    })
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    widget = TasksWidget(controller, parent)
    parent.show()

    delegate = widget._tasks_view.itemDelegateForColumn(0)
    qtbot.waitUntil(lambda: delegate.get_row_height() == 32)


def test_no_menu_without_controller_support(show_folders_widget):
    widget = show_folders_widget(_ControllerWithoutPreferences())

    view = widget._folders_view
    assert view.contextMenuPolicy() != QtCore.Qt.CustomContextMenu


@pytest.fixture
def received_filters_preferences(monkeypatch):
    """Preferences the folders filters widgets received."""
    received = []
    original = FoldersFiltersWidget._on_preferences_received

    def _on_preferences_received(widget, preferences):
        original(widget, preferences)
        received.append(preferences)

    monkeypatch.setattr(
        FoldersFiltersWidget,
        "_on_preferences_received",
        _on_preferences_received,
    )
    return received


def _show_filters_widget(qtbot, controller) -> FoldersFiltersWidget:
    widget = FoldersFiltersWidget(None, controller)
    qtbot.addWidget(widget)
    widget.show()
    return widget


def test_my_tasks_is_remembered(qtbot, task_queue):
    controller = _Controller({"folders": {"my_tasks": True}})
    widget = FoldersFiltersWidget(None, controller)
    qtbot.addWidget(widget)
    changes = []
    widget.my_tasks_changed.connect(changes.append)
    widget.show()

    qtbot.waitUntil(widget.is_my_tasks_checked)
    # Tools filter folders on the change, the value is not stored again
    assert changes == [True]
    assert controller.stored == []

    qtbot.mouseClick(widget._my_tasks_checkbox, QtCore.Qt.LeftButton)
    assert changes == [True, False]
    assert controller.stored == [("folders", "my_tasks", False)]


def test_my_tasks_click_before_preferences_received_is_kept(
    qtbot, task_queue, received_filters_preferences
):
    controller = _Controller({"folders": {"my_tasks": False}})
    controller.release.clear()
    widget = _show_filters_widget(qtbot, controller)

    qtbot.mouseClick(widget._my_tasks_checkbox, QtCore.Qt.LeftButton)
    controller.release.set()
    qtbot.waitUntil(lambda: bool(received_filters_preferences))

    assert widget.is_my_tasks_checked()
    assert controller.stored == [("folders", "my_tasks", True)]


def test_my_tasks_without_controller_support(qtbot):
    widget = _show_filters_widget(qtbot, _ControllerWithoutPreferences())

    qtbot.mouseClick(widget._my_tasks_checkbox, QtCore.Qt.LeftButton)
    assert widget.is_my_tasks_checked()


class _StateController:
    def __init__(self):
        self.state = {}

    def get_window_state(self):
        return self.state

    def set_window_state(self, state):
        self.state = state


def _create_window(qtbot):
    window = QtWidgets.QWidget()
    qtbot.addWidget(window)
    splitter = QtWidgets.QSplitter(window)
    splitter.addWidget(QtWidgets.QWidget(splitter))
    splitter.addWidget(QtWidgets.QWidget(splitter))
    other_splitter = QtWidgets.QSplitter(window)
    other_splitter.addWidget(QtWidgets.QWidget(other_splitter))
    other_splitter.addWidget(QtWidgets.QWidget(other_splitter))
    layout = QtWidgets.QVBoxLayout(window)
    layout.addWidget(splitter)
    layout.addWidget(other_splitter)
    return window, splitter, other_splitter


def test_window_state_is_restored(qtbot):
    controller = _StateController()
    window, splitter, other_splitter = _create_window(qtbot)
    keeper = WindowStateKeeper(
        window, controller, {"main": splitter, "other": other_splitter}
    )
    assert not keeper.restore()
    window.setGeometry(40, 50, 400, 300)
    window.show()
    qtbot.waitExposed(window)

    splitter.setSizes([100, 300])
    splitter.splitterMoved.emit(100, 1)
    sizes = splitter.sizes()
    other_sizes = other_splitter.sizes()
    window.close()

    # Only splitters the user moved are stored
    assert controller.state["splitters"] == {"main": sizes}

    window, splitter, other_splitter = _create_window(qtbot)
    other_splitter.setSizes([300, 100])
    keeper = WindowStateKeeper(
        window, controller, {"main": splitter, "other": other_splitter}
    )
    assert keeper.restore()
    window.show()
    qtbot.waitExposed(window)

    assert window.geometry() == QtCore.QRect(40, 50, 400, 300)
    assert splitter.sizes() == sizes
    assert other_splitter.sizes() != other_sizes


def _show_projects_widget(qtbot, controller):
    widget = ProjectsWidget(controller)
    qtbot.addWidget(widget)
    widget.resize(300, 200)
    widget.show()
    widget.refresh()
    view = widget._projects_view
    qtbot.waitUntil(lambda: view.model().rowCount() == 2)
    return widget, view


def test_projects_widget_preferences(qtbot, task_queue):
    controller = _ProjectsController({
        "projects": {"thumbnails": False, "row_height": 48}
    })
    widget, view = _show_projects_widget(qtbot, controller)

    delegate = view.itemDelegate()
    qtbot.waitUntil(lambda: delegate.get_row_height() == 48)
    assert not widget._thumbnails_painter.is_enabled()
    assert view.visualRect(view.model().index(0, 0)).height() == 48


def test_right_click_does_not_change_selection(qtbot, task_queue, menus):
    controller = _ProjectsController()
    widget, view = _show_projects_widget(qtbot, controller)
    viewport = view.viewport()
    point = view.visualRect(view.model().index(0, 0)).center()

    # Would open the project in launcher
    QTest.mouseClick(viewport, QtCore.Qt.RightButton, pos=point)
    QTest.mouseDClick(viewport, QtCore.Qt.RightButton, pos=point)
    assert widget.get_selected_project() is None
    assert controller.selected_projects == []

    QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=point)
    assert widget.get_selected_project() == "demo"

    # Right click on empty space does not deselect
    empty_point = QtCore.QPoint(point.x(), viewport.height() - 2)
    QTest.mouseClick(viewport, QtCore.Qt.RightButton, pos=empty_point)
    assert widget.get_selected_project() == "demo"


class _WorkfilesController(_Controller):
    def __init__(self, preferences=None):
        super().__init__(preferences)
        self.callbacks = {}
        self.selected_paths = []

    def register_event_callback(self, topic, callback) -> None:
        self.callbacks.setdefault(topic, []).append(callback)

    def emit_event(self, topic, data) -> None:
        for callback in self.callbacks.get(topic, []):
            callback(data)

    def get_workarea_file_items(self, folder_id, task_name):
        return [
            SimpleNamespace(
                filepath=f"/work/{name}",
                rootless_path=f"{{root}}/work/{name}",
                available=True,
                updated_by="artist",
                workfile_entity_id=None,
                file_modified=modified,
            )
            for name, modified in (("a.ma", 2), ("b.ma", 1))
        ]

    def get_user_items_by_name(self):
        return {}

    def set_selected_workfile_path(self, rootless_path, path, entity_id):
        self.selected_paths.append(path)


def test_workfiles_columns(qtbot, task_queue, menus):
    controller = _WorkfilesController({
        "files": {"author": False},
    })
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    widget = WorkAreaFilesWidget(controller, parent)
    parent.resize(500, 200)
    parent.show()
    view = widget._view
    qtbot.waitUntil(lambda: view.isColumnHidden(1))
    assert not view.isColumnHidden(2)

    view.header().customContextMenuRequested.emit(QtCore.QPoint(1, 1))
    menu = menus[-1]
    assert [action.text() for action in menu.actions()] == ["Columns"]
    assert not _get_action(menu, "Author").isChecked()
    _get_action(menu, "Date Modified").trigger()
    assert view.isColumnHidden(2)
    assert controller.stored == [("files", "date_modified", False)]

    # Right click on a file still selects it for its actions
    controller.emit_event(
        "selection.task.changed", {"folder_id": "f", "task_name": "t"}
    )
    assert controller.selected_paths[-1] == "/work/a.ma"
    model = view.model()
    index = next(
        model.index(row, 0)
        for row in range(model.rowCount())
        if model.index(row, 0).data() == "b.ma"
    )
    QTest.mouseClick(
        view.viewport(), QtCore.Qt.RightButton,
        pos=view.visualRect(index).center(),
    )
    assert controller.selected_paths[-1] == "/work/b.ma"
