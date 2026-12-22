"""Tests for the user avatars of workfiles in the launcher."""

from __future__ import annotations

import threading

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.tools.common_models import PublishedVersionItem, UserItem
from ayon_core.tools.launcher.abstract import WorkfileItem
from ayon_core.tools.launcher.models import workfiles as backend_workfiles
from ayon_core.tools.launcher.ui import workfiles_page
from ayon_core.ui.components import user_avatars
from ayon_core.ui.components.task_queue import shutdown_task_queue


def _workfile_item(
    idx: int,
    updated_by: str | None,
    description: str = "",
) -> WorkfileItem:
    return WorkfileItem(
        workfile_id=str(idx),
        filename=f"sh010_comp_v{idx:03d}.nk",
        rootless_path=f"{{root}}/sh010_comp_v{idx:03d}.nk",
        exists=True,
        host_name="nuke",
        icon=None,
        version=idx,
        updated_at_time=1000.0 * idx,
        file_size=1024,
        updated_by=updated_by,
        description=description,
    )


class _Controller:
    def __init__(
        self,
        workfile_items: list[WorkfileItem],
        grouped_host_names: list[str] | None = None,
    ) -> None:
        self.workfile_items = workfile_items
        self.grouped_host_names = grouped_host_names or []
        self.users_thread_ids: list[int] = []
        self.published_versions: dict[str, list] = {}
        # Cleared to hold the query until the test sets it
        self.published_versions_ready = threading.Event()
        self.published_versions_ready.set()
        self.published_queries: list[
            tuple[int, str, str, list[str]]
        ] = []

    def register_event_callback(self, topic, callback) -> None:
        pass

    def get_grouped_host_names(self) -> list[str]:
        return list(self.grouped_host_names)

    def set_grouped_host_names(self, host_names: list[str]) -> None:
        self.grouped_host_names = list(host_names)

    def get_workfile_items(self, project_name, task_id):
        return self.workfile_items

    def get_user_items_by_name(self, project_name):
        self.users_thread_ids.append(threading.get_ident())
        return {"roy": UserItem("roy", "Roy Nieterau", None, None, True)}

    def get_published_version_items(
        self, project_name, folder_id, rootless_paths
    ):
        self.published_versions_ready.wait(5)
        self.published_queries.append((
            threading.get_ident(),
            project_name,
            folder_id,
            sorted(rootless_paths),
        ))
        return {
            path: items
            for path, items in self.published_versions.items()
            if path in rootless_paths
        }


@pytest.fixture
def task_queue(qapp):
    yield
    shutdown_task_queue()


@pytest.fixture
def avatar_tasks(monkeypatch):
    """Avatars are requested, but never downloaded."""
    tasks = []

    class _Queue:
        def enqueue(self, task) -> None:
            tasks.append(task)

    monkeypatch.setattr(user_avatars, "get_task_queue", _Queue)
    return tasks


def _refresh(qtbot, model: workfiles_page.WorkfilesModel) -> None:
    with qtbot.waitSignal(model.refreshed, timeout=5000):
        model._on_selection_task_changed(
            {"project_name": "demo", "folder_id": "f", "task_id": "t"}
        )


def _index_by_filename(model, filename: str, column: int):
    for row in range(model.rowCount()):
        if model.index(row, 0).data(QtCore.Qt.DisplayRole) == filename:
            return model.index(row, column)
    raise AssertionError(f"Missing row of {filename}")


def test_modified_column_has_user_of_last_change(qtbot, task_queue):
    controller = _Controller([
        _workfile_item(1, "roy"),
        _workfile_item(2, "unknown.user"),
        _workfile_item(3, None),
    ])
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)

    index = _index_by_filename(model, "sh010_comp_v001.nk", 1)
    # Timestamp is still what the column displays and sorts by
    assert index.data(QtCore.Qt.DisplayRole) == 1000.0
    assert index.data(workfiles_page.UPDATED_BY_ROLE) == "roy"
    assert index.data(QtCore.Qt.ToolTipRole) == "Roy Nieterau"

    # Username is used for a user that is not on the project anymore
    index = _index_by_filename(model, "sh010_comp_v002.nk", 1)
    assert index.data(QtCore.Qt.ToolTipRole) == "unknown.user"

    index = _index_by_filename(model, "sh010_comp_v003.nk", 1)
    assert index.data(workfiles_page.UPDATED_BY_ROLE) is None
    assert index.data(QtCore.Qt.ToolTipRole) is None
    # Other columns have no tooltip
    index = _index_by_filename(model, "sh010_comp_v001.nk", 0)
    assert index.data(QtCore.Qt.ToolTipRole) is None

    # Users were queried outside of the main thread
    assert controller.users_thread_ids
    assert threading.get_ident() not in controller.users_thread_ids


def _sorting_item(
    filename: str,
    host_name: str,
    updated_at: float,
    file_size: int | None,
) -> WorkfileItem:
    return WorkfileItem(
        workfile_id=filename,
        filename=filename,
        rootless_path=f"{{root}}/{filename}",
        exists=True,
        host_name=host_name,
        icon=None,
        version=None,
        updated_at_time=updated_at,
        file_size=file_size,
        updated_by=None,
    )


# Sorting by displayed text would give different order for each column
SORTING_ITEMS = [
    # Displayed as '9.00 KB'
    _sorting_item("sh010_comp_v001.comp", "fusion", 3000.0, 9 * 1024),
    # Displayed as '526.00 KB'
    _sorting_item("sh010_comp_v002.nk", "nuke", 1000.0, 526 * 1024),
    # Displayed as '2.00 MB'
    _sorting_item("sh010_comp_v003.comp", "fusion", 2000.0, 2 * 1024 ** 2),
    _sorting_item("sh010_comp_v004.nk", "nuke", 4000.0, None),
]


def _sorted_names(qtbot, grouped_host_names, column, order) -> list[str]:
    controller = _Controller(SORTING_ITEMS, grouped_host_names)
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)
    proxy = workfiles_page.WorkfileSortFilterProxy()
    proxy.setSourceModel(model)
    proxy.sort(column, order)
    return [
        proxy.index(row, 0).data(QtCore.Qt.DisplayRole)
        for row in range(proxy.rowCount())
    ]


@pytest.mark.parametrize(
    "column, ascending, descending",
    [
        # Name, workfiles of the same host are together
        (0, [0, 2, 1, 3], [2, 0, 3, 1]),
        # Modified time, workfiles of different hosts are not separated
        (1, [1, 2, 0, 3], [3, 0, 2, 1]),
        # Size in bytes, unknown size is lowest
        (2, [3, 0, 1, 2], [2, 1, 0, 3]),
    ],
)
def test_workfiles_are_sorted_by_raw_values(
    qtbot, task_queue, column, ascending, descending
):
    for order, expected_order in (
        (QtCore.Qt.AscendingOrder, ascending),
        (QtCore.Qt.DescendingOrder, descending),
    ):
        expected = [SORTING_ITEMS[idx].filename for idx in expected_order]
        assert _sorted_names(qtbot, [], column, order) == expected


@pytest.mark.parametrize(
    "order", [QtCore.Qt.AscendingOrder, QtCore.Qt.DescendingOrder]
)
def test_grouped_hosts_are_on_top(qtbot, task_queue, order):
    names = _sorted_names(qtbot, ["nuke", "fusion"], 2, order)
    assert names == ["fusion", "nuke"]

    names = _sorted_names(qtbot, ["nuke"], 2, order)
    assert names[0] == "nuke"
    assert sorted(names[1:]) == [
        "sh010_comp_v001.comp",
        "sh010_comp_v003.comp",
    ]

    # Sorting by name keeps the order of hosts
    names = _sorted_names(qtbot, ["nuke"], 0, order)
    assert names[-1] == "nuke"


def _child_names(model, parent=QtCore.QModelIndex()) -> list[str]:
    return sorted(
        model.index(row, 0, parent).data(QtCore.Qt.DisplayRole)
        for row in range(model.rowCount(parent))
    )


def test_grouped_workfiles_are_nested_under_host(qtbot, task_queue):
    controller = _Controller(SORTING_ITEMS, ["nuke"])
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)

    assert model.has_grouped_hosts()
    assert _child_names(model) == [
        "nuke", "sh010_comp_v001.comp", "sh010_comp_v003.comp"
    ]
    nuke_index = next(
        model.index(row, 0)
        for row in range(model.rowCount())
        if model.index(row, 0).data(workfiles_page.ITEM_TYPE_ROLE) == 1
    )
    assert _child_names(model, nuke_index) == [
        "sh010_comp_v002.nk", "sh010_comp_v004.nk"
    ]
    # Nested workfiles have values in all columns
    child_index = model.index(0, 2, nuke_index)
    assert child_index.data(workfiles_page.WORKFILE_ID_ROLE)

    # Ungroup moves workfiles to the root
    model.set_group_by_host_name("nuke", False)
    assert not model.has_grouped_hosts()
    assert _child_names(model) == [item.filename for item in SORTING_ITEMS]
    assert controller.grouped_host_names == []

    # Group nests workfiles under the host item
    model.set_group_by_host_name("fusion", True)
    assert model.is_host_grouped("fusion")
    assert _child_names(model) == [
        "fusion", "sh010_comp_v002.nk", "sh010_comp_v004.nk"
    ]
    assert controller.grouped_host_names == ["fusion"]


def test_delegate_formats_size_column(qtbot, task_queue, avatar_tasks):
    controller = _Controller(SORTING_ITEMS)
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)
    delegate = workfiles_page.WorkfilesDelegate(
        user_avatars.UserAvatarCache(model)
    )

    # Model holds size in bytes, delegate shows formatted size
    index = _index_by_filename(model, "sh010_comp_v002.nk", 2)
    assert index.data(QtCore.Qt.DisplayRole) == 526 * 1024
    option = QtWidgets.QStyleOptionViewItem()
    delegate.initStyleOption(option, index)
    assert option.text == "526.00 KB"

    index = _index_by_filename(model, "sh010_comp_v004.nk", 2)
    assert index.data(QtCore.Qt.DisplayRole) is None
    option = QtWidgets.QStyleOptionViewItem()
    delegate.initStyleOption(option, index)
    assert option.text == ""


def _empty_message(model) -> str | None:
    # Message is shown by the page, not as an item of the model
    assert model.rowCount() == 0
    return model.get_empty_message()


def test_empty_message_follows_selection(qtbot, task_queue):
    model = workfiles_page.WorkfilesModel(_Controller([]))

    model._on_selection_project_changed({"project_name": None})
    assert _empty_message(model) == "Select a project"

    model._on_selection_project_changed({"project_name": "demo"})
    assert _empty_message(model) == "Select a folder to see its tasks"

    # Nothing is asked for while tasks of the folder are loading
    model._on_selection_folder_changed(
        {"project_name": "demo", "folder_id": "f"}
    )
    assert _empty_message(model) is None

    model.set_folder_has_tasks(False)
    assert _empty_message(model) == "This folder has no tasks"

    model._on_selection_folder_changed(
        {"project_name": "demo", "folder_id": "f"}
    )
    model.set_folder_has_tasks(True)
    assert _empty_message(model) == "Select a task to see its workfiles"

    _refresh(qtbot, model)
    assert _empty_message(model) == "No workfiles"

    # Tasks of the folder were refreshed while a task is selected
    model.set_folder_has_tasks(True)
    assert _empty_message(model) == "No workfiles"

    model._on_selection_task_changed(
        {"project_name": "demo", "folder_id": "f", "task_id": None}
    )
    assert _empty_message(model) == "Select a task to see its workfiles"

    model._on_selection_folder_changed(
        {"project_name": "demo", "folder_id": None}
    )
    assert _empty_message(model) == "Select a folder to see its tasks"


class _FailingController(_Controller):
    def get_workfile_items(self, project_name, task_id):
        raise RuntimeError("Server is not reachable")


def test_empty_message_when_fetching_failed(qtbot, task_queue):
    model = workfiles_page.WorkfilesModel(_FailingController([]))
    _refresh(qtbot, model)

    assert _empty_message(model) == "Failed to load workfiles"


def test_users_are_not_queried_without_a_user(qtbot, task_queue):
    controller = _Controller([_workfile_item(1, None)])
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)

    assert model.rowCount() == 1
    assert controller.users_thread_ids == []


def test_delegate_paints_avatar_in_modified_column(
    qtbot, task_queue, avatar_tasks
):
    controller = _Controller([
        _workfile_item(1, "roy"),
        _workfile_item(2, None),
    ])
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)
    delegate = workfiles_page.WorkfilesDelegate(
        user_avatars.UserAvatarCache(model)
    )

    option = QtWidgets.QStyleOptionViewItem()
    delegate.initStyleOption(
        option, _index_by_filename(model, "sh010_comp_v001.nk", 1)
    )
    assert not option.icon.isNull()
    assert option.text
    # The avatar itself is downloaded in the background
    assert [task.name for task in avatar_tasks] == ["fetch_avatar:roy"]

    option = QtWidgets.QStyleOptionViewItem()
    delegate.initStyleOption(
        option, _index_by_filename(model, "sh010_comp_v002.nk", 1)
    )
    assert option.icon.isNull()


def test_filename_description_tooltip_and_icon(
    qtbot, task_queue, avatar_tasks
):
    controller = _Controller([
        _workfile_item(1, "roy", description="Looks good"),
        _workfile_item(2, "roy"),
    ])
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)
    delegate = workfiles_page.WorkfilesDelegate(
        user_avatars.UserAvatarCache(model)
    )

    with_desc = _index_by_filename(model, "sh010_comp_v001.nk", 0)
    assert with_desc.data(workfiles_page.DESCRIPTION_ROLE) == "Looks good"
    assert with_desc.data(QtCore.Qt.ToolTipRole) == "Looks good"
    option = QtWidgets.QStyleOptionViewItem()
    option.rect = QtCore.QRect(0, 0, 200, 28)
    assert delegate._get_reserved_right_width(option, with_desc) > 0

    without_desc = _index_by_filename(model, "sh010_comp_v002.nk", 0)
    assert without_desc.data(workfiles_page.DESCRIPTION_ROLE) == ""
    assert without_desc.data(QtCore.Qt.ToolTipRole) is None
    assert delegate._get_reserved_right_width(option, without_desc) == 0


def test_published_icon_left_of_description_icon(
    qtbot, task_queue, avatar_tasks
):
    versions = [PublishedVersionItem(
        version_id="1",
        version=2,
        product_name="renderMain",
        folder_path="/shots/sh010",
        product_icon={"name": "photo_library", "color": "#cccccc"},
        status="Pending review",
        status_color="#ffcd19",
        status_icon="visibility",
        author="roy",
        author_full_name="Roy Nieterau",
        created_at="2026-12-04T11:37:06.218232+00:00",
    )]
    controller = _Controller([
        _workfile_item(1, "roy", description="Looks good"),
        _workfile_item(2, "roy"),
        _workfile_item(3, "roy", description="Looks good"),
        _workfile_item(4, "roy"),
    ])
    controller.published_versions = {
        "{root}/sh010_comp_v001.nk": versions,
        "{root}/sh010_comp_v002.nk": versions,
    }
    controller.published_versions_ready.clear()
    model = workfiles_page.WorkfilesModel(controller)
    _refresh(qtbot, model)
    published_index = _index_by_filename(model, "sh010_comp_v001.nk", 0)
    # Workfiles are shown without waiting for the published versions
    assert published_index.data(workfiles_page.PUBLISHED_VERSIONS_ROLE) is None
    controller.published_versions_ready.set()
    qtbot.waitUntil(
        lambda: bool(
            published_index.data(workfiles_page.PUBLISHED_VERSIONS_ROLE)
        ),
        timeout=5000,
    )

    # One query for all workfiles, outside of the main thread
    [(thread_id, project_name, folder_id, paths)] = (
        controller.published_queries
    )
    assert thread_id != threading.get_ident()
    assert project_name == "demo"
    assert folder_id == "f"
    assert paths == [
        f"{{root}}/sh010_comp_v{idx:03d}.nk" for idx in range(1, 5)
    ]

    delegate = workfiles_page.WorkfilesDelegate(
        user_avatars.UserAvatarCache(model)
    )
    option = QtWidgets.QStyleOptionViewItem()
    option.rect = QtCore.QRect(0, 0, 200, 28)

    def _reserved(filename):
        index = _index_by_filename(model, filename, 0)
        return delegate._get_reserved_right_width(option, index)

    def _icon_rect(filename):
        index = _index_by_filename(model, filename, 0)
        return delegate._get_published_icon_rect(option, index)

    # Description icon is on the far right, published icon left of it
    with_both = _icon_rect("sh010_comp_v001.nk")
    published_only = _icon_rect("sh010_comp_v002.nk")
    assert published_only.right() == option.rect.right() - 4
    assert with_both.right() < published_only.left()
    assert option.rect.right() - _reserved("sh010_comp_v001.nk") < (
        with_both.left()
    )
    assert option.rect.right() - _reserved("sh010_comp_v002.nk") < (
        published_only.left()
    )
    # Popup is right of the chat icon, it does not cover it
    anchor_rect = delegate._get_published_popup_anchor(option, with_both)
    assert anchor_rect.left() == with_both.left()
    assert anchor_rect.right() == option.rect.right() - 4
    # Workfiles without published versions
    assert _icon_rect("sh010_comp_v003.nk") is None
    assert _icon_rect("sh010_comp_v004.nk") is None
    assert _reserved("sh010_comp_v004.nk") == 0


def test_backend_fills_user_of_last_change(monkeypatch, tmp_path):
    queried_fields = []

    class _Anatomy:
        def __init__(self, project_name, project_entity=None) -> None:
            pass

        def fill_root(self, rootless_path: str) -> str:
            return rootless_path.replace("{root}", str(tmp_path))

    class _BackendController:
        def get_project_entity(self, project_name):
            return {"name": project_name}

        def get_addons_manager(self):
            return {}

    def get_workfiles_info(project_name, task_ids, fields):
        queried_fields.extend(fields)
        entities = (
            ("roy", {"description": "Artist note"}),
            (None, {"description": "Incremented by publishing v002"}),
            ("roy", None),
        )
        for idx, (updated_by, attrib) in enumerate(entities, 1):
            yield {
                "id": str(idx),
                "path": f"{{root}}/sh010_comp_v{idx:03d}.nk",
                "data": {"host_name": "nuke", "version": idx},
                "updatedAt": None,
                "updatedBy": updated_by,
                "attrib": attrib,
            }

    monkeypatch.setattr(backend_workfiles, "Anatomy", _Anatomy)
    monkeypatch.setattr(
        backend_workfiles.ayon_api, "get_workfiles_info", get_workfiles_info
    )
    model = backend_workfiles.WorkfilesModel(_BackendController())

    items = model.get_workfile_items("demo", "task-id")

    assert "updatedBy" in queried_fields
    assert "attrib" in queried_fields
    assert [item.updated_by for item in items] == ["roy", None, "roy"]
    assert [item.description for item in items] == ["Artist note", "", ""]
    assert [item.rootless_path for item in items] == [
        f"{{root}}/sh010_comp_v{idx:03d}.nk" for idx in range(1, 4)
    ]
