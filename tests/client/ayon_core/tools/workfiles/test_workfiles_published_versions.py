"""Tests for the publish icon of workfiles with published versions."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.common_models import PublishedVersionItem
from ayon_core.tools.utils.published_versions_popup import (
    PublishedVersionsPopup,
)
from ayon_core.tools.workfiles.widgets import files_widget_workarea
from ayon_core.tools.workfiles.widgets.utils import (
    PUBLISHED_VERSIONS_ROLE,
    WorkfilesDelegate,
)
from ayon_core.ui.components import user_avatars

WORKFILE_V001 = "{root}/sh010_comp_v001.nk"
WORKFILE_V002 = "{root}/sh010_comp_v002.nk"


def _version_item(
    version_id: str, version: int, product_name: str
) -> PublishedVersionItem:
    return PublishedVersionItem(
        version_id=version_id,
        version=version,
        product_name=product_name,
        folder_path="/shots/sh010",
        product_icon={"name": "photo_library", "color": "#cccccc"},
        status="Pending review",
        status_color="#ffcd19",
        status_icon="visibility",
        author="roy",
        author_full_name="Roy Nieterau",
        created_at="2026-12-04T11:37:06.218232+00:00",
    )


VERSIONS = [
    _version_item("1", 1, "renderMain"),
    _version_item("2", 3, "workfileComp"),
]


class _Controller:
    def __init__(self, published_versions) -> None:
        self.published_versions = published_versions
        self.rootless_paths = [WORKFILE_V001, WORKFILE_V002]
        self.queries: list[tuple[int, str, list[str]]] = []

    def register_event_callback(self, topic, callback) -> None:
        pass

    def get_user_items_by_name(self):
        return {}

    def get_workarea_file_items(self, folder_id, task_name):
        return [
            SimpleNamespace(
                filepath=f"/work/sh010_comp_v{idx:03d}.nk",
                rootless_path=rootless_path,
                available=True,
                updated_by=None,
                workfile_entity_id=str(idx),
                file_modified=1000.0 * idx,
            )
            for idx, rootless_path in enumerate(self.rootless_paths, 1)
        ]

    def get_published_version_items(self, folder_id, rootless_paths):
        self.queries.append(
            (threading.get_ident(), folder_id, sorted(rootless_paths))
        )
        return {
            path: items
            for path, items in self.published_versions.items()
            if path in rootless_paths
        }


def _published_versions(model, row: int):
    return model.index(row, 0).data(PUBLISHED_VERSIONS_ROLE)


def test_published_versions_are_fetched_in_background(qtbot):
    controller = _Controller({WORKFILE_V001: VERSIONS})
    model = files_widget_workarea.WorkAreaFilesModel(controller)
    model._on_task_changed({"folder_id": "f", "task_name": "comp"})

    # Workfiles are shown without waiting for the published versions
    assert model.rowCount() == 2
    assert _published_versions(model, 0) is None

    qtbot.waitUntil(
        lambda: _published_versions(model, 0) is not None, timeout=5000
    )
    assert _published_versions(model, 0) == VERSIONS
    assert _published_versions(model, 1) is None

    # One query for all workfiles, outside of the main thread
    [(thread_id, folder_id, rootless_paths)] = controller.queries
    assert thread_id != threading.get_ident()
    assert folder_id == "f"
    assert rootless_paths == [WORKFILE_V001, WORKFILE_V002]


def test_published_versions_of_previous_refresh_are_ignored(qtbot):
    model = files_widget_workarea.WorkAreaFilesModel(_Controller({}))
    model._on_task_changed({"folder_id": "f", "task_name": "comp"})
    previous_refresh_id = model._published_versions_refresh_id
    model.refresh()

    model._on_published_versions_fetched(
        previous_refresh_id, {WORKFILE_V001: VERSIONS}
    )
    assert _published_versions(model, 0) is None

    refresh_id = model._published_versions_refresh_id
    model._on_published_versions_fetched(
        refresh_id, {WORKFILE_V001: VERSIONS}
    )
    assert _published_versions(model, 0) == VERSIONS

    # Failed fetch keeps what is shown
    model._on_published_versions_fetched(refresh_id, None)
    assert _published_versions(model, 0) == VERSIONS

    # Versions were removed meanwhile
    model._on_published_versions_fetched(refresh_id, {})
    assert _published_versions(model, 0) is None


def test_published_versions_of_previous_task_are_not_shown(qtbot):
    controller = _Controller({WORKFILE_V001: VERSIONS})
    model = files_widget_workarea.WorkAreaFilesModel(controller)
    model._on_task_changed({"folder_id": "f", "task_name": "comp"})
    qtbot.waitUntil(
        lambda: _published_versions(model, 0) is not None, timeout=5000
    )

    # Workfile with the same name in other task
    controller.rootless_paths = [
        "{root}/sh010/lighting/sh010_comp_v001.nk"
    ]
    model._on_task_changed({"folder_id": "f", "task_name": "lighting"})
    assert model.rowCount() == 1
    assert _published_versions(model, 0) is None


def test_delegate_shows_published_versions_on_icon_hover_and_click(
    qtbot, monkeypatch
):
    # Avatars are not downloaded
    monkeypatch.setattr(
        user_avatars.UserAvatarCache, "_schedule_fetch", lambda *args: None
    )
    model = QtGui.QStandardItemModel()
    published_item = QtGui.QStandardItem("sh010_comp_v001.nk")
    published_item.setData(VERSIONS, PUBLISHED_VERSIONS_ROLE)
    model.appendRow([published_item, QtGui.QStandardItem("Roy")])
    model.appendRow([
        QtGui.QStandardItem("sh010_comp_v002.nk"),
        QtGui.QStandardItem("Roy"),
    ])
    view = QtWidgets.QTreeView()
    qtbot.addWidget(view)
    view.setModel(model)
    view.show()
    qtbot.waitExposed(view)
    avatar_cache = user_avatars.UserAvatarCache(view)
    popup = PublishedVersionsPopup(
        avatar_cache, lambda version_ids: {}, view
    )
    delegate = WorkfilesDelegate(
        avatar_cache, published_versions_popup=popup
    )

    option = QtWidgets.QStyleOptionViewItem()
    option.rect = QtCore.QRect(0, 0, 200, 28)
    published_index = model.index(0, 0)
    icon_rect = delegate._get_published_icon_rect(option, published_index)
    # Icon is on the right, the name is elided before it
    assert icon_rect.right() < option.rect.right()
    assert icon_rect.left() > option.rect.center().x()
    reserved = delegate._get_reserved_right_width(option, published_index)
    assert option.rect.right() - reserved < icon_rect.left()

    # No icon for workfile without versions or in other columns
    for index in (model.index(1, 0), model.index(0, 1)):
        assert delegate._get_published_icon_rect(option, index) is None
        assert delegate._get_reserved_right_width(option, index) == 0

    def _help_event_at(pos: QtCore.QPoint) -> bool:
        event = QtGui.QHelpEvent(
            QtCore.QEvent.ToolTip, pos, view.viewport().mapToGlobal(pos)
        )
        return delegate.helpEvent(event, view, option, published_index)

    # Hovering the name does not show the versions
    assert not _help_event_at(QtCore.QPoint(10, 14))
    assert not popup.isVisible()

    assert _help_event_at(icon_rect.center())
    assert popup.isVisible()
    assert popup.windowType() == QtCore.Qt.ToolTip
    assert popup._version_items == VERSIONS
    popup.hide()

    def _click_at(pos: QtCore.QPoint) -> bool:
        event = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress,
            QtCore.QPointF(pos),
            QtCore.QPointF(view.viewport().mapToGlobal(pos)),
            QtCore.Qt.LeftButton,
            QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier,
        )
        return delegate.editorEvent(event, model, option, published_index)

    # Click on the name selects the row as usual
    assert not _click_at(QtCore.QPoint(10, 14))
    assert not popup.isVisible()

    # Click on the icon pins the popup
    assert _click_at(icon_rect.center())
    assert popup.isVisible()
    assert popup.windowType() == QtCore.Qt.Popup
    popup.close()
