"""Test indicator of workfiles that are in use."""
from __future__ import annotations

import pytest

pytest.importorskip("pytestqt")

from qtpy import QtCore, QtGui, QtWidgets  # noqa: E402

from ayon_core.pipeline.workfile.task_usage import (  # noqa: E402
    TaskUsageItem,
)
from ayon_core.tools.utils import task_in_use_indicator  # noqa: E402
from ayon_core.tools.utils.task_in_use_indicator import (  # noqa: E402
    IN_USE_COLOR,
    TaskInUseIndicator,
    TasksInUseIndicator,
    group_items_by_workfile,
    is_in_use_by_user,
)

USERNAME_ROLE = QtCore.Qt.UserRole + 1


def _item(
    session_id: str, username: str, workfile: str | None
) -> TaskUsageItem:
    return TaskUsageItem(
        session_id=session_id,
        username=username,
        machine="machine",
        host_name="maya",
        workfile=workfile,
        opened_at="2026-01-01T12:00:00+00:00",
        updated_at="2026-01-01T12:00:00+00:00",
    )


def test_group_items_by_workfile():
    first = _item("a", "artist1", "sh010_anim_v001.ma")
    same_file = _item("b", "artist2", "SH010_anim_v001.ma")
    other_file = _item("c", "artist3", "sh010_anim_v002.ma")
    no_file = _item("d", "artist4", None)

    assert group_items_by_workfile(
        [first, same_file, other_file, no_file]
    ) == {
        "sh010_anim_v001.ma": [first, same_file],
        "sh010_anim_v002.ma": [other_file],
    }
    assert group_items_by_workfile([]) == {}


def test_is_in_use_by_user():
    items = [_item("a", "artist1", "a.ma"), _item("b", "artist2", "a.ma")]
    assert is_in_use_by_user(items, "artist2")
    assert not is_in_use_by_user(items, "artist3")
    assert not is_in_use_by_user(items, None)


@pytest.fixture
def indicator(qtbot, monkeypatch):
    """Indicator on a view with 2 workfiles, without server requests."""
    requests = []

    class _TaskQueue:
        def clear_context_tasks(self, context_id):
            pass

        def enqueue(self, task):
            requests.append(task)

    monkeypatch.setattr(
        task_in_use_indicator, "get_task_queue", lambda: _TaskQueue()
    )

    view = QtWidgets.QTreeView()
    qtbot.addWidget(view)
    model = QtGui.QStandardItemModel()
    for filename, username in (
        ("sh010_anim_v001.ma", "artist1"),
        ("sh010_anim_v002.ma", "artist1"),
    ):
        name_item = QtGui.QStandardItem(filename)
        name_item.setData(username, USERNAME_ROLE)
        model.appendRow([name_item, QtGui.QStandardItem(username)])
    view.setModel(model)
    indicator = TaskInUseIndicator(view, USERNAME_ROLE)
    # Avatars are not downloaded in tests
    monkeypatch.setattr(
        indicator._avatar_cache, "pixmap", lambda *args: None
    )
    return indicator, model, requests


def test_indicator_requests_in_background(indicator, qtbot):
    indicator, model, requests = indicator

    session = _item("a", "artist2", "SH010_anim_v002.ma")
    fetched = []

    def _fetch():
        fetched.append(1)
        return [session]

    indicator.set_context("task-1", _fetch)
    # Nothing is requested in the call that changes the context
    assert requests == [] and fetched == []
    qtbot.waitUntil(lambda: len(requests) == 1, timeout=2000)
    # The function is called by the task queue in a worker thread
    assert fetched == []
    result = requests[0].function()
    assert fetched == [1]

    with qtbot.waitSignal(indicator.sessions_changed, timeout=1000):
        requests[0].callback(result)
    assert indicator.get_sessions(model.index(0, 1)) == []
    assert indicator.get_sessions(model.index(1, 1)) == [session]
    assert indicator.get_sessions(model.index(1, 0)) == [session]


def test_indicator_ignores_outdated_and_failed_requests(indicator, qtbot):
    indicator, model, requests = indicator
    session = _item("a", "artist2", "sh010_anim_v001.ma")
    result = [session]

    def _fetch():
        return result

    indicator.set_context("task-1", _fetch)
    qtbot.waitUntil(lambda: len(requests) == 1, timeout=2000)
    # Task did change before the sessions were received
    indicator.set_context("task-2", _fetch)
    requests[0].callback(result)
    assert indicator.get_sessions(model.index(0, 1)) == []

    qtbot.waitUntil(lambda: len(requests) == 2, timeout=2000)
    requests[1].callback(result)
    assert indicator.get_sessions(model.index(0, 1)) == [session]
    # Failed request keeps known sessions
    indicator.refresh()
    qtbot.waitUntil(lambda: len(requests) == 3, timeout=2000)
    requests[2].callback(None)
    assert indicator.get_sessions(model.index(0, 1)) == [session]

    # Sessions are dropped when the task changes
    indicator.set_context(None)
    assert indicator.get_sessions(model.index(0, 1)) == []
    # Nothing is requested without a task
    qtbot.wait(150)
    assert len(requests) == 3


def test_indicator_failed_fetch_function(indicator, qtbot):
    indicator, model, requests = indicator

    def _failing():
        raise RuntimeError("Server is not available")

    indicator.set_context("task-1", _failing)
    qtbot.waitUntil(lambda: len(requests) == 1, timeout=2000)
    assert requests[0].function() is None


def test_indicator_badge_in_first_column(indicator):
    indicator, model, _ = indicator
    indicator._items_by_key = {
        "sh010_anim_v001.ma": [_item("a", "artist2", "sh010_anim_v001.ma")],
    }
    view = indicator._view
    option = _option(view, "sh010_anim_v001.ma", 400)
    assert indicator.get_reserved_width(option, model.index(0, 0)) > 0
    assert indicator.get_reserved_width(option, model.index(0, 1)) == 0
    assert indicator.get_reserved_width(option, model.index(1, 0)) == 0


def test_indicator_popup_note(indicator):
    indicator, model, _ = indicator
    index = model.index(0, 1)
    author_session = _item("a", "artist1", "sh010_anim_v001.ma")
    other_session = _item("b", "artist2", "sh010_anim_v001.ma")
    assert indicator._get_popup_note(index, [author_session]) is None
    assert "artist1" in indicator._get_popup_note(index, [other_session])


@pytest.fixture
def tasks_indicator(qtbot, monkeypatch):
    """Tasks indicator on a view with 2 tasks, without server requests."""
    requests = []

    class _TaskQueue:
        def clear_context_tasks(self, context_id):
            pass

        def enqueue(self, task):
            requests.append(task)

    monkeypatch.setattr(
        task_in_use_indicator, "get_task_queue", lambda: _TaskQueue()
    )

    view = QtWidgets.QTreeView()
    qtbot.addWidget(view)
    model = QtGui.QStandardItemModel()
    for task_id in ("task-1", "task-2"):
        item = QtGui.QStandardItem(task_id)
        item.setData(task_id, TASK_ID_ROLE)
        model.appendRow(item)
    view.setModel(model)
    indicator = TasksInUseIndicator(view, TASK_ID_ROLE)
    # Avatars are not downloaded in tests
    monkeypatch.setattr(
        indicator._avatar_cache, "pixmap", lambda *args: None
    )
    return indicator, model, requests


TASK_ID_ROLE = QtCore.Qt.UserRole + 2


def _option(view, text, width):
    option = QtWidgets.QStyleOptionViewItem()
    option.rect = QtCore.QRect(0, 0, width, 24)
    option.text = text
    option.fontMetrics = view.fontMetrics()
    return option


def test_tasks_indicator_sessions_by_task(tasks_indicator, qtbot):
    indicator, model, requests = tasks_indicator
    first = _item("a", "artist1", None)
    second = _item("b", "artist2", "sh010_anim_v001.ma")
    # Second session of the same user
    third = _item("c", "artist1", "sh010_anim_v002.ma")

    indicator.set_context(
        "folder-1",
        lambda: {"task-2": [first, second, third]},
    )
    qtbot.waitUntil(lambda: len(requests) == 1, timeout=2000)
    requests[0].callback(requests[0].function())

    assert indicator.get_sessions(model.index(0, 0)) == []
    assert indicator.get_sessions(model.index(1, 0)) == [
        first, second, third
    ]
    # Each user only once
    assert indicator._get_users(model.index(1, 0)) == [
        ("artist1", "artist1"), ("artist2", "artist2")
    ]
    option = _option(indicator._view, "task", 400)
    assert indicator.get_reserved_width(option, model.index(0, 0)) == 0
    assert indicator.get_reserved_width(option, model.index(1, 0)) > 0


def test_tasks_indicator_badge_grows_with_space(tasks_indicator):
    indicator, model, _ = tasks_indicator
    users = [("artist1", "Jane Doe"), ("artist2", "artist2")]
    view = indicator._view
    compact = indicator.badge_height + 2 * indicator.margin

    wide_option = _option(view, "comp", 400)
    assert indicator._get_badge_text(wide_option, users, 0) == "Jane +1"
    assert indicator._get_badge_text(wide_option, users[:1], 0) == "Jane"

    # Long task name, the badge shows only the avatar
    narrow_option = _option(view, "compositing_and_cleanup", 160)
    assert indicator._get_badge_text(narrow_option, users, 0) is None
    # Width kept free for other content counts
    wide_width = indicator._get_badge_width("Jane +1") + 2 * indicator.margin
    assert indicator._get_badge_text(
        wide_option, users, 400 - wide_width
    ) is None

    indicator._items_by_key = {
        "task-1": [_item("a", "artist1", None), _item("b", "artist2", None)]
    }
    index = model.index(0, 0)
    assert indicator.get_reserved_width(wide_option, index) == (
        indicator._get_badge_width("artist1 +1") + 2 * indicator.margin
    )
    assert indicator.get_reserved_width(narrow_option, index) == compact


def test_tasks_indicator_paint(tasks_indicator):
    indicator, model, _ = tasks_indicator
    indicator._items_by_key = {
        "task-1": [_item("a", "artist1", None)],
    }
    index = model.index(0, 0)
    view = indicator._view

    image = QtGui.QImage(300, 24, QtGui.QImage.Format_ARGB32)
    image.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(image)
    # Long text, the badge is compact, left of 30 pixels of other content
    option = _option(view, "x" * 200, 300)
    indicator.paint(painter, option, index, 30)
    indicator.paint(painter, option, model.index(1, 0), 30)
    painter.end()

    # Popup is shown where the badge was painted
    popup_rect = indicator._painted_rects[indicator._get_key(index)]
    assert popup_rect.right() == 300 - 1 - 30 - indicator.margin
    assert popup_rect.width() == indicator.badge_height
    assert indicator._get_key(model.index(1, 0)) not in (
        indicator._painted_rects
    )
    # Dot on top right of the avatar, cut out of the badge
    dot_center = QtCore.QPoint(
        popup_rect.right() - indicator.dot_size // 2 + 1,
        popup_rect.top() + indicator.dot_size // 2,
    )
    assert image.pixelColor(dot_center).name() == IN_USE_COLOR
    assert image.pixelColor(popup_rect.center()).alpha() > 0
    assert image.pixelColor(5, 12).alpha() == 0
