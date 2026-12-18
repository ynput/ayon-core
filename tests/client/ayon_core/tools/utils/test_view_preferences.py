"""Tests for view preferences and window state of tools."""

from __future__ import annotations

import copy
import threading
from types import SimpleNamespace

import pytest
from qtpy import QtCore, QtGui, QtWidgets, shiboken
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
from ayon_core.tools.utils.view_preferences import request_user_preference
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

    def get_user_preference(self, key):
        self.release.wait(10)
        return copy.deepcopy(self.preferences.get(key))

    def set_user_preference(self, key, value) -> None:
        self.stored.append((key, value))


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


def _thumbnail_height(painter) -> int:
    return painter._loader.get_thumbnail_size().height()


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
    assert _thumbnail_height(widget._thumbnails_painter) == 44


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
    # Only what the user chose is stored
    assert controller.stored == [
        ("folders", {"thumbnails": False}),
        ("folders", {"thumbnails": False, "status": False}),
        (
            "folders",
            {"thumbnails": False, "status": False, "row_height": 48},
        ),
    ]

    menu = _open_menu(view, menus)
    assert not _get_action(menu, "Show thumbnails").isChecked()
    assert _get_action(menu, "Large").isChecked()
    _get_action(menu, "Small").trigger()
    assert controller.stored[-1][1]["row_height"] is None
    # Height of the style
    assert view.itemDelegateForColumn(0).get_row_height() == 24
    assert _thumbnail_height(painter) == 20


def test_menu_waits_for_preferences(
    qtbot, task_queue, menus, show_folders_widget
):
    controller = _Controller({"folders": {"status": False, "other": 1}})
    controller.release.clear()
    widget = show_folders_widget(controller)
    view = widget._folders_view

    view.customContextMenuRequested.emit(QtCore.QPoint(1, 1))
    assert menus == []

    controller.release.set()
    qtbot.waitUntil(widget._thumbnails_painter.is_enabled)
    _get_action(_open_menu(view, menus), "Show thumbnails").trigger()
    # Values of other versions of the tool are kept
    assert controller.stored == [
        ("folders", {"status": False, "other": 1, "thumbnails": False})
    ]


def test_invalid_preferences_are_ignored(
    qtbot, task_queue, show_folders_widget
):
    controller = _Controller({
        "folders": {"thumbnails": "no", "status": 0, "row_height": 1000}
    })
    widget = show_folders_widget(controller)
    view = widget._folders_view

    qtbot.waitUntil(widget._thumbnails_painter.is_enabled)
    assert not view.isColumnHidden(1)
    assert view.itemDelegateForColumn(0).get_row_height() == 24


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


def test_my_tasks_clicked_only_by_user(qtbot):
    widget = FoldersFiltersWidget(None)
    qtbot.addWidget(widget)
    widget.show()
    changes = []
    clicks = []
    widget.my_tasks_changed.connect(changes.append)
    widget.my_tasks_clicked.connect(clicks.append)

    # Tools set the stored value
    widget.set_my_tasks_checked(True)
    qtbot.mouseClick(widget._my_tasks_checkbox, QtCore.Qt.LeftButton)

    assert changes == [True, False]
    assert clicks == [False]


class _Receiver(QtCore.QObject):
    def __init__(self):
        super().__init__()
        self.received = []

    def receive(self, value) -> None:
        self.received.append(value)


def test_request_user_preference(qtbot, task_queue):
    controller = _Controller({"my_tasks": True})
    receiver = _Receiver()
    request_user_preference(controller, "my_tasks", receiver.receive)
    qtbot.waitUntil(lambda: receiver.received == [True])

    # Not called when the receiver was deleted meanwhile
    controller.release.clear()
    deleted = _Receiver()
    request_user_preference(controller, "my_tasks", deleted.receive)
    received = deleted.received
    deleted.deleteLater()
    qtbot.waitUntil(lambda: not shiboken.isValid(deleted))
    other = _Receiver()
    request_user_preference(controller, "my_tasks", other.receive)
    controller.release.set()
    qtbot.waitUntil(lambda: other.received == [True])
    assert received == []


class _StateController:
    def __init__(self, state=None):
        self.state = state or {}

    def get_window_state(self):
        return self.state

    def set_window_state(self, state):
        self.state = state


def _create_window(qtbot, controller):
    window = QtWidgets.QWidget()
    qtbot.addWidget(window)
    splitter = QtWidgets.QSplitter(window)
    splitter.addWidget(QtWidgets.QWidget(splitter))
    splitter.addWidget(QtWidgets.QWidget(splitter))
    other_splitter = QtWidgets.QSplitter(window)
    other_splitter.addWidget(QtWidgets.QWidget(other_splitter))
    other_splitter.addWidget(QtWidgets.QWidget(other_splitter))
    view = QtWidgets.QTreeView(window)
    model = QtGui.QStandardItemModel(0, 3, view)
    view.setModel(model)
    layout = QtWidgets.QVBoxLayout(window)
    layout.addWidget(splitter)
    layout.addWidget(other_splitter)
    layout.addWidget(view)
    keeper = WindowStateKeeper(
        window,
        controller,
        {"main": splitter, "other": other_splitter},
        {"view": view.header()},
    )
    return keeper, window, splitter, other_splitter


def test_window_state_is_restored(qtbot):
    controller = _StateController()
    keeper, window, splitter, other_splitter = _create_window(
        qtbot, controller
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
    assert controller.state == {
        "geometry": [40, 50, 400, 300],
        "maximized": False,
        "splitters": {"main": sizes},
        "columns": {},
    }

    keeper, window, splitter, other_splitter = _create_window(
        qtbot, controller
    )
    other_splitter.setSizes([300, 100])
    assert keeper.restore()
    window.show()
    qtbot.waitExposed(window)

    assert window.geometry() == QtCore.QRect(40, 50, 400, 300)
    assert splitter.sizes() == sizes
    assert other_splitter.sizes() != other_sizes

    # Sizes restored before are stored again
    window.close()
    assert controller.state["splitters"] == {"main": sizes}


@pytest.mark.parametrize(
    "geometry",
    [
        # Screen that was disconnected
        [5000, 50, 400, 300],
        # Title bar above the screen
        [40, -200, 400, 300],
        # Bigger than the screen
        [0, 30, 4000, 3000],
        # Not geometry of this version
        "AdnQywADAAAAAAAA",
    ],
)
def test_window_state_off_screen_is_not_restored(qtbot, geometry):
    screen = QtGui.QGuiApplication.primaryScreen().availableGeometry()
    assert screen.width() < 4000 and screen.height() < 3000
    controller = _StateController({
        "geometry": geometry,
        "maximized": False,
        "splitters": {"main": [5, 395]},
    })
    keeper, window, splitter, _ = _create_window(qtbot, controller)
    window.resize(300, 200)

    assert not keeper.restore()
    window.show()
    qtbot.waitExposed(window)
    assert window.size() == QtCore.QSize(300, 200)
    # Sizes of splitters belong to the size of the window
    first, second = splitter.sizes()
    assert abs(first - second) <= 1


def _resize_column(header, column, size):
    """Resize column while mouse is pressed on header, like a user."""
    viewport = header.viewport()
    for event_type, buttons in (
        (QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton),
        (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton),
    ):
        if event_type == QtCore.QEvent.MouseButtonRelease:
            header.resizeSection(column, size)
        event = QtGui.QMouseEvent(
            event_type,
            QtCore.QPointF(1, 1),
            QtCore.QPointF(viewport.mapToGlobal(QtCore.QPoint(1, 1))),
            QtCore.Qt.LeftButton,
            buttons,
            QtCore.Qt.NoModifier,
        )
        QtWidgets.QApplication.sendEvent(viewport, event)


def test_window_state_columns(qtbot):
    controller = _StateController()
    keeper, window, _, _ = _create_window(qtbot, controller)
    window.setGeometry(40, 50, 400, 300)
    window.show()
    qtbot.waitExposed(window)
    header = window.findChild(QtWidgets.QTreeView).header()

    # Widths set by the tool are not stored
    header.resizeSection(1, 60)
    window.close()
    assert controller.state["columns"] == {}

    window.show()
    _resize_column(header, 0, 150)
    widths = [header.sectionSize(column) for column in range(3)]
    window.close()
    assert controller.state["columns"] == {"view": widths}

    keeper, window, _, _ = _create_window(qtbot, controller)
    assert keeper.restore()
    header = window.findChild(QtWidgets.QTreeView).header()
    assert header.sectionSize(0) == 150
    assert header.sectionSize(1) == 60


def test_window_state_is_stored_on_quit(qtbot):
    controller = _StateController()
    keeper, window, splitter, _ = _create_window(qtbot, controller)
    window.setGeometry(40, 50, 400, 300)
    window.show()
    qtbot.waitExposed(window)
    splitter.setSizes([100, 300])
    splitter.splitterMoved.emit(100, 1)

    # E.g. tray restarts while the window is shown
    QtWidgets.QApplication.instance().aboutToQuit.emit()

    assert controller.state["geometry"] == [40, 50, 400, 300]
    assert controller.state["splitters"] == {"main": splitter.sizes()}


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

    def get_published_version_items(self, folder_id, rootless_paths):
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
    _get_action(menu, "Date modified").trigger()
    assert view.isColumnHidden(2)
    assert controller.stored == [
        ("files", {"author": False, "date_modified": False})
    ]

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
