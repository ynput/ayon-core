"""Tests for the popup with versions published from a workfile."""

from __future__ import annotations

import threading

import pytest
from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.common_models import PublishedVersionItem
from ayon_core.tools.utils import published_versions_popup
from ayon_core.tools.utils.published_versions_popup import (
    THUMBNAIL_PATH_ROLE,
    VERSION_ITEM_ROLE,
    PublishedVersionsPopup,
)
from ayon_core.ui.components import user_avatars
from ayon_core.ui.components.task_queue import shutdown_task_queue

ICON_RECT = QtCore.QRect(100, 10, 16, 16)


def _version_item(
    version_id: str,
    product_name: str,
    folder_path: str,
    version: int = 1,
    status: str = "Pending review",
) -> PublishedVersionItem:
    return PublishedVersionItem(
        version_id=version_id,
        version=version,
        product_name=product_name,
        folder_path=folder_path,
        product_icon={"name": "photo_library", "color": "#cccccc"},
        status=status,
        status_color="#ffcd19",
        status_icon="visibility",
        author="roy",
        author_full_name="Roy Nieterau",
        created_at="2026-12-04T11:37:06.218232+00:00",
    )


VERSIONS = [
    _version_item("1", "rigMain", "/assets/hero", 4),
    _version_item("2", "modelMain", "/shots/sh010", status="Approved"),
    _version_item("3", "workfileLayout", "/shots/sh010", 12),
]


@pytest.fixture(autouse=True)
def task_queue(qapp):
    yield
    shutdown_task_queue()


@pytest.fixture(autouse=True)
def avatar_tasks(monkeypatch):
    """Avatars are requested, but never downloaded."""
    tasks = []

    class _Queue:
        def enqueue(self, task) -> None:
            tasks.append(task)

    monkeypatch.setattr(user_avatars, "get_task_queue", _Queue)
    return tasks


@pytest.fixture
def view(qtbot):
    view = QtWidgets.QTreeView()
    qtbot.addWidget(view)
    view.resize(400, 300)
    view.show()
    qtbot.waitExposed(view)
    return view


def _popup(view, get_thumbnail_paths=None) -> PublishedVersionsPopup:
    return PublishedVersionsPopup(
        user_avatars.UserAvatarCache(view),
        get_thumbnail_paths or (lambda version_ids: {}),
        view,
    )


def _visible_rows(popup: PublishedVersionsPopup) -> list[str]:
    """Folder paths and product names of rows that are not filtered."""
    model = popup._model
    rows = []
    for row in range(model.rowCount()):
        if popup._view.isRowHidden(row):
            continue
        version_item = model.index(row, 0).data(VERSION_ITEM_ROLE)
        if version_item is None:
            rows.append(model.index(row, 0).data(QtCore.Qt.DisplayRole))
        else:
            rows.append(version_item.product_name)
    return rows


def test_hovered_popup_lists_versions_by_folder(view):
    popup = _popup(view)
    popup.show_versions(VERSIONS, ICON_RECT)

    assert popup.isVisible()
    assert popup.windowType() == QtCore.Qt.ToolTip
    # Filter is only in the pinned popup
    assert not popup._filter_input.isVisible()
    assert not popup._more_label.isVisible()
    # Right of the icon, the header is next to it
    icon_rect = QtCore.QRect(
        view.viewport().mapToGlobal(ICON_RECT.topLeft()), ICON_RECT.size()
    )
    assert popup.geometry().left() > icon_rect.right()
    header_center = popup._header.mapToGlobal(
        popup._header.rect().center()
    )
    assert abs(header_center.y() - icon_rect.center().y()) <= 1
    assert popup._count_label._text == "3 versions"
    assert _visible_rows(popup) == [
        "/assets/hero",
        "rigMain",
        "/shots/sh010",
        "modelMain",
        "workfileLayout",
    ]


def test_popup_is_left_of_icon_without_space_on_the_right(view):
    screen_rect = view.screen().availableGeometry()
    icon_pos = view.viewport().mapFromGlobal(
        QtCore.QPoint(screen_rect.right() - 100, screen_rect.top() + 100)
    )
    icon_rect = QtCore.QRect(icon_pos, ICON_RECT.size())
    popup = _popup(view)
    popup.show_versions(VERSIONS, icon_rect)

    icon_global_rect = QtCore.QRect(
        view.viewport().mapToGlobal(icon_pos), icon_rect.size()
    )
    assert popup.geometry().right() < icon_global_rect.left()


def test_hovered_popup_shows_first_versions_of_many(view):
    version_items = [
        _version_item(str(idx), f"renderMain{idx}", "/shots/sh010", idx)
        for idx in range(20)
    ]
    popup = _popup(view)
    popup.show_versions(version_items, ICON_RECT)

    # Folder row and 5 versions
    first_rows_height = (
        published_versions_popup.FOLDER_ROW_HEIGHT
        + 5 * published_versions_popup.VERSION_ROW_HEIGHT
    )
    assert popup._view.height() == first_rows_height
    assert popup._more_label.isVisible()
    assert popup._more_label._text == (
        "Click the icon to search all 20 versions"
    )

    # Pinned popup shows all of them
    popup.show_versions(version_items, ICON_RECT, pinned=True)
    assert popup._view.height() > first_rows_height
    assert not popup._more_label.isVisible()

    # Hovered again after scrolling the pinned popup shows first versions
    scroll_bar = popup._view.verticalScrollBar()
    popup._view.scrollToBottom()
    assert scroll_bar.value() > 0
    popup.hide()
    popup.show_versions(version_items, ICON_RECT)
    assert scroll_bar.value() == 0


def test_pinned_popup_filters_versions(view):
    popup = _popup(view)
    popup.show_versions(VERSIONS, ICON_RECT, pinned=True)

    assert popup.windowType() == QtCore.Qt.Popup
    assert popup._filter_input.isVisible()
    top = popup.geometry().top()

    # Every word has to match product, version, folder, status or author
    popup._filter_input.setText("sh010 v012")
    assert _visible_rows(popup) == ["/shots/sh010", "workfileLayout"]
    assert popup._count_label._text == "1 of 3 versions"
    # Popup shrinks to the filtered versions, the filter stays in place
    assert popup._view.height() == (
        published_versions_popup.FOLDER_ROW_HEIGHT
        + published_versions_popup.VERSION_ROW_HEIGHT
    )
    assert popup.geometry().top() == top

    popup._filter_input.setText("APPROVED")
    assert _visible_rows(popup) == ["/shots/sh010", "modelMain"]

    popup._filter_input.setText("roy hero")
    assert _visible_rows(popup) == ["/assets/hero", "rigMain"]

    popup._filter_input.setText("lighting")
    assert _visible_rows(popup) == []
    assert popup._count_label._text == "0 of 3 versions"

    # Filter is cleared when the popup is shown again
    popup.hide()
    popup.show_versions(VERSIONS, ICON_RECT, pinned=True)
    assert popup._filter_input.text() == ""
    assert len(_visible_rows(popup)) == 5
    assert popup._count_label._text == "3 versions"


def test_click_on_icon_closes_pinned_popup(view):
    popup = _popup(view)

    def _click(global_pos: QtCore.QPoint) -> None:
        local_pos = QtCore.QPointF(popup.mapFromGlobal(global_pos))
        popup.mousePressEvent(QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress,
            local_pos,
            QtCore.QPointF(global_pos),
            QtCore.Qt.LeftButton,
            QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier,
        ))

    popup.show_versions(VERSIONS, ICON_RECT, pinned=True)
    # Click inside keeps it open
    _click(popup.geometry().center())
    assert popup.isVisible()

    # Click on the icon closes it and does not get to the view
    _click(view.viewport().mapToGlobal(ICON_RECT.center()))
    assert not popup.isVisible()
    assert popup.testAttribute(QtCore.Qt.WA_NoMouseReplay)

    # Click elsewhere closes it and gets to the view, e.g. to select a row
    popup.show_versions(VERSIONS, ICON_RECT, pinned=True)
    assert not popup.testAttribute(QtCore.Qt.WA_NoMouseReplay)
    _click(view.viewport().mapToGlobal(QtCore.QPoint(10, 200)))
    assert not popup.isVisible()
    assert not popup.testAttribute(QtCore.Qt.WA_NoMouseReplay)


def test_thumbnails_are_fetched_for_visible_versions(qtbot, view, tmp_path):
    thumbnail_path = str(tmp_path / "thumbnail.png")
    image = QtGui.QImage(64, 36, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor("red"))
    image.save(thumbnail_path)
    queries = []

    def get_thumbnail_paths(version_ids):
        queries.append((threading.get_ident(), version_ids))
        return {version_id: thumbnail_path for version_id in version_ids}

    version_items = [
        _version_item(str(idx), f"renderMain{idx}", "/shots/sh010", idx)
        for idx in range(100)
    ]
    popup = _popup(view, get_thumbnail_paths)
    popup.show_versions(version_items, ICON_RECT, pinned=True)

    items_by_id = popup._items_by_id
    qtbot.waitUntil(
        lambda: items_by_id["0"].data(THUMBNAIL_PATH_ROLE) is not None,
        timeout=5000,
    )
    # Outside of the main thread, only versions that are visible
    [(thread_id, version_ids)] = queries
    assert thread_id != threading.get_ident()
    assert "0" in version_ids
    assert "99" not in version_ids

    # Scrolled to the end
    popup._view.scrollToBottom()
    # Scroll position does not change the delay
    assert popup._thumbnails_timer.interval() == 50
    qtbot.waitUntil(
        lambda: items_by_id["99"].data(THUMBNAIL_PATH_ROLE) is not None,
        timeout=5000,
    )
    # Thumbnail of a version is fetched only once
    fetched_ids = [
        version_id
        for _, version_ids in queries
        for version_id in version_ids
    ]
    assert len(fetched_ids) == len(set(fetched_ids))
    assert len(fetched_ids) < 100


def test_thumbnails_are_fetched_again_after_fail(qtbot, view, tmp_path):
    thumbnail_path = str(tmp_path / "thumbnail.png")
    queries = []

    def get_thumbnail_paths(version_ids):
        queries.append(version_ids)
        if len(queries) == 1:
            raise RuntimeError("Server is not reachable")
        return {version_id: thumbnail_path for version_id in version_ids}

    popup = _popup(view, get_thumbnail_paths)
    popup.show_versions(VERSIONS, ICON_RECT)
    qtbot.waitUntil(
        lambda: bool(queries) and not popup._requested_thumbnail_ids,
        timeout=5000,
    )

    popup.hide()
    popup.show_versions(VERSIONS, ICON_RECT)
    items_by_id = popup._items_by_id
    qtbot.waitUntil(
        lambda: all(
            item.data(THUMBNAIL_PATH_ROLE) == thumbnail_path
            for item in items_by_id.values()
        ),
        timeout=5000,
    )
    assert queries == [{"1", "2", "3"}, {"1", "2", "3"}]


def test_hovered_popup_hides_when_cursor_leaves(qtbot, view, monkeypatch):
    cursor = {"pos": QtCore.QPoint()}

    class _Cursor:
        @staticmethod
        def pos():
            return cursor["pos"]

    monkeypatch.setattr(published_versions_popup.QtGui, "QCursor", _Cursor)
    popup = _popup(view)
    view.activateWindow()
    qtbot.waitUntil(view.isActiveWindow)
    popup.show_versions(VERSIONS, ICON_RECT)

    # Over the icon, then moved over the popup to scroll it
    cursor["pos"] = view.viewport().mapToGlobal(ICON_RECT.center())
    popup._on_hide_timer()
    assert popup.isVisible()
    cursor["pos"] = popup.geometry().center()
    popup._on_hide_timer()
    assert popup.isVisible()

    outside = popup.geometry().bottomRight() + QtCore.QPoint(50, 50)
    cursor["pos"] = outside
    popup._on_hide_timer()
    assert not popup.isVisible()

    # Moved down to icons of other workfiles
    popup.show_versions(VERSIONS, ICON_RECT)
    cursor["pos"] = view.viewport().mapToGlobal(
        ICON_RECT.center() + QtCore.QPoint(0, 40)
    )
    popup._on_hide_timer()
    assert not popup.isVisible()

    # Scrolling the view moves the icon away
    popup.show_versions(VERSIONS, ICON_RECT)
    view.verticalScrollBar().valueChanged.emit(1)
    assert not popup.isVisible()

    # Pinned popup stays open, it is closed by a click outside
    popup.show_versions(VERSIONS, ICON_RECT, pinned=True)
    popup._on_hide_timer()
    assert popup.isVisible()
