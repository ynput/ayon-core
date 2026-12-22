from __future__ import annotations

import collections

from typing import Optional

import ayon_api
from qtpy import QtCore, QtWidgets, QtGui

from ayon_core.lib import MaterialSymbolsIcon
from ayon_core.lib.icon_definitions import (
    AYONUrlIcon,
    UrlIcon,
    TransparentIcon,
)
from ayon_core.tools.utils import get_qt_icon, prefetch_qt_icons
from ayon_core.tools.utils.delegates import (
    pretty_timestamp,
    file_size_to_string,
)
from ayon_core.tools.utils.published_versions_popup import (
    PublishedVersionsPopup,
)
from ayon_core.tools.utils.task_in_use_indicator import TaskInUseIndicator
from ayon_core.tools.launcher.abstract import AbstractLauncherFrontEnd
from ayon_core.ui.components import (
    AYContainer,
    AYLabel,
    AYMenu,
    AYTreeView,
)
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.components.tree_view import TreeViewItemDelegate
from ayon_core.ui.components.user_avatars import (
    ITEM_AVATAR_SIZE,
    UserAvatarCache,
    set_avatar_decoration,
)
from ayon_core.ui.style_types import get_ayon_style


ITEM_TYPE_ROLE = QtCore.Qt.UserRole + 1
WORKFILE_ID_ROLE = QtCore.Qt.UserRole + 2
UPDATED_AT_ROLE = QtCore.Qt.UserRole + 3
HOST_NAME_ROLE = QtCore.Qt.UserRole + 4
FILE_SIZE_ROLE = QtCore.Qt.UserRole + 5
UPDATED_BY_ROLE = QtCore.Qt.UserRole + 6
UPDATED_BY_LABEL_ROLE = QtCore.Qt.UserRole + 7
DESCRIPTION_ROLE = QtCore.Qt.UserRole + 8
ROOTLESS_PATH_ROLE = QtCore.Qt.UserRole + 9
# Versions published from the workfile, list of 'PublishedVersionItem'
PUBLISHED_VERSIONS_ROLE = QtCore.Qt.UserRole + 10

DESCRIPTION_ICON_SIZE = 16
PUBLISHED_ICON_SIZE = 16


class WorkfilesModel(QtGui.QStandardItemModel):
    """Workfiles of selected task.

    Workfiles are fetched in the shared task queue so the UI stays
    responsive, 'AYTreeView' shows loading placeholder meanwhile.
    """
    refreshed = QtCore.Signal()
    loading_changed = QtCore.Signal(bool)

    def __init__(self, controller: AbstractLauncherFrontEnd) -> None:
        super().__init__()

        self.setColumnCount(3)
        self.setHeaderData(0, QtCore.Qt.Horizontal, "Workfiles")
        self.setHeaderData(1, QtCore.Qt.Horizontal, "Modified")
        self.setHeaderData(2, QtCore.Qt.Horizontal, "Size")

        controller.register_event_callback(
            "selection.project.changed",
            self._on_selection_project_changed,
        )
        controller.register_event_callback(
            "selection.folder.changed",
            self._on_selection_folder_changed,
        )
        controller.register_event_callback(
            "selection.task.changed",
            self._on_selection_task_changed,
        )

        self._group_host_names = set()

        self._controller = controller
        self._selected_project_name = None
        self._selected_folder_id = None
        self._selected_task_id = None
        # 'None' while tasks of the selected folder are loading
        self._folder_has_tasks: Optional[bool] = None
        self._empty_message: Optional[str] = None

        # Cache
        self._transparent_icon = None
        self._cached_icons = {}
        self._host_items_by_name = {}
        self._items_by_host_name = collections.defaultdict(list)

        self._is_loading = False
        self._refresh_id = 0
        self._context_id = f"launcher_workfiles_model_{id(self)}"

    def is_loading(self) -> bool:
        """Workfiles are being fetched.

        Returns:
            bool: True if workfiles are being fetched.
        """
        return self._is_loading

    def get_empty_message(self) -> Optional[str]:
        """Message to show when there are no workfiles to list.

        Returns:
            Optional[str]: What to select, or why there is nothing to list.
                'None' when workfiles are listed.
        """
        return self._empty_message

    def set_folder_has_tasks(self, has_tasks: bool) -> None:
        """Tasks of the selected folder were loaded.

        Without a selected task the model asks to select one, or tells
            that the folder has none.

        Args:
            has_tasks (bool): Selected folder has at least one task.
        """
        self._folder_has_tasks = has_tasks
        if not self._selected_task_id:
            self.refresh()

    def get_selected_context(self) -> tuple[Optional[str], Optional[str]]:
        """Project name and task id of shown workfiles."""
        return self._selected_project_name, self._selected_task_id

    def refresh(self, clear: bool = False) -> None:
        """Refresh workfiles of current selection.

        Args:
            clear (bool): Remove current items right away. Used when
                selection changed so workfiles of previous selection
                are not shown while new ones are loading.
        """
        self._refresh_id += 1
        refresh_id = self._refresh_id
        project_name = self._selected_project_name
        task_id = self._selected_task_id
        if not project_name or not task_id:
            self._fill([], {})
            self._set_loading(False)
            return

        if clear:
            self._clear()
        self._set_loading(True)
        task_queue = get_task_queue()
        # Drop pending fetches of previous selection
        task_queue.clear_context_tasks(self._context_id)
        task_queue.enqueue(AsyncTask(
            name="fetch_launcher_workfiles",
            function=lambda: self._fetch_workfile_items(
                project_name, task_id
            ),
            callback=lambda result: self._on_workfiles_fetched(
                refresh_id, result
            ),
            priority=2,
            context_id=self._context_id,
            cancellable=True,
        ))

    def _fetch_workfile_items(
        self, project_name: str, task_id: str
    ) -> tuple[list, dict]:
        """Called in a worker thread, must not touch the model."""
        workfile_items = self._controller.get_workfile_items(
            project_name, task_id
        )
        # Users are queried here so filling the model does not wait
        user_items_by_name = {}
        if any(item.updated_by for item in workfile_items):
            user_items_by_name = self._controller.get_user_items_by_name(
                project_name
            )
        # Download url icons here so filling the model does not wait
        prefetch_qt_icons([
            self._get_icon_def(icon_url)
            for icon_url in {item.icon for item in workfile_items}
        ])
        return workfile_items, user_items_by_name

    def _set_loading(self, loading: bool) -> None:
        if self._is_loading == loading:
            return
        self._is_loading = loading
        self.loading_changed.emit(loading)

    def _on_workfiles_fetched(
        self, refresh_id: int, result: Optional[tuple[list, dict]]
    ) -> None:
        # Selection changed meanwhile, newer refresh is running
        if refresh_id != self._refresh_id:
            return
        # 'None' means fetching failed
        workfile_items = []
        if result is None:
            self._fill([], {}, "Failed to load workfiles")
        else:
            workfile_items, user_items_by_name = result
            self._fill(workfile_items, user_items_by_name)
        self._set_loading(False)
        self._refresh_published_versions(refresh_id, workfile_items)

    def _refresh_published_versions(
        self, refresh_id: int, workfile_items: list
    ) -> None:
        project_name = self._selected_project_name
        folder_id = self._selected_folder_id
        rootless_paths = [item.rootless_path for item in workfile_items]
        if not rootless_paths:
            return
        get_task_queue().enqueue(AsyncTask(
            name="fetch_launcher_workfiles_published_versions",
            function=lambda: self._controller.get_published_version_items(
                project_name, folder_id, rootless_paths
            ),
            callback=lambda result: self._on_published_versions_fetched(
                refresh_id, result
            ),
            context_id=self._context_id,
            cancellable=True,
        ))

    def _on_published_versions_fetched(
        self, refresh_id: int, result: Optional[dict]
    ) -> None:
        # Selection changed meanwhile, or fetching failed
        if refresh_id != self._refresh_id or not result:
            return
        for items in self._items_by_host_name.values():
            for item in items:
                version_items = result.get(item.data(ROOTLESS_PATH_ROLE))
                if version_items:
                    item.setData(version_items, PUBLISHED_VERSIONS_ROLE)

    def _clear(self) -> None:
        root_item = self.invisibleRootItem()
        root_item.removeRows(0, root_item.rowCount())
        self._host_items_by_name = {}
        self._items_by_host_name = collections.defaultdict(list)

    def _fill(
        self,
        workfile_items: list,
        user_items_by_name: dict,
        empty_message: Optional[str] = None,
    ) -> None:
        self._group_host_names = set(
            self._controller.get_grouped_host_names()
        )

        self._clear()
        root_item = self.invisibleRootItem()

        items_by_host_name = collections.defaultdict(list)
        for workfile_item in workfile_items:
            icon = self._get_icon(workfile_item.icon)
            host_name = workfile_item.host_name
            updated_by = workfile_item.updated_by
            updated_by_label = updated_by
            description = workfile_item.description
            user_item = user_items_by_name.get(updated_by)
            if user_item is not None and user_item.full_name:
                updated_by_label = user_item.full_name
            item = QtGui.QStandardItem(workfile_item.filename)
            item.setData(icon, QtCore.Qt.DecorationRole)
            item.setData(workfile_item.workfile_id, WORKFILE_ID_ROLE)
            item.setData(workfile_item.updated_at_time, UPDATED_AT_ROLE)
            item.setData(host_name, HOST_NAME_ROLE)
            item.setData(workfile_item.file_size, FILE_SIZE_ROLE)
            item.setData(updated_by, UPDATED_BY_ROLE)
            item.setData(updated_by_label, UPDATED_BY_LABEL_ROLE)
            item.setData(description, DESCRIPTION_ROLE)
            item.setData(workfile_item.rootless_path, ROOTLESS_PATH_ROLE)
            if description:
                item.setData(description, QtCore.Qt.ToolTipRole)
            item.setData(0, ITEM_TYPE_ROLE)
            item.setColumnCount(self.columnCount())
            flags = QtCore.Qt.NoItemFlags
            if workfile_item.exists:
                flags = QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
            item.setFlags(flags)

            items_by_host_name[host_name].append(item)

        new_items = []
        host_items_by_name = {}
        for host_name, items in items_by_host_name.items():
            icon = next(
                (item.data(QtCore.Qt.DecorationRole) for item in items),
                None
            )

            host_item = QtGui.QStandardItem(
                host_name or "<Unknown Host>"
            )
            host_item.setData(icon, QtCore.Qt.DecorationRole)
            host_item.setData(host_name, HOST_NAME_ROLE)
            host_item.setData(1, ITEM_TYPE_ROLE)
            host_item.setFlags(QtCore.Qt.ItemIsEnabled)
            host_item.setColumnCount(self.columnCount())
            host_items_by_name[host_name] = host_item
            if host_name in self._group_host_names:
                host_item.appendRows(items)
                new_items.append(host_item)
            else:
                new_items.extend(items)

        if new_items:
            empty_message = None
        elif empty_message is None:
            empty_message = self._get_empty_message()
        self._empty_message = empty_message

        root_item.appendRows(new_items)

        self._host_items_by_name = host_items_by_name
        self._items_by_host_name = items_by_host_name

        self.refreshed.emit()

    def _get_empty_message(self) -> Optional[str]:
        if not self._selected_project_name:
            return "Select a project"
        if not self._selected_folder_id:
            return "Select a folder to see its tasks"
        if self._selected_task_id:
            return "No workfiles"
        if self._folder_has_tasks is None:
            return None
        if self._folder_has_tasks:
            return "Select a task to see its workfiles"
        return "This folder has no tasks"

    def set_group_by_host_name(
        self,
        host_name: str | None,
        group: bool | None = None,
    ) -> None:
        if group is None:
            group = host_name not in self._group_host_names

        if group and host_name in self._group_host_names:
            return

        if not group and host_name not in self._group_host_names:
            return

        host_item = self._host_items_by_name.get(host_name)
        items = self._items_by_host_name.get(host_name)
        if host_item is None or not items:
            return

        root_item = self.invisibleRootItem()
        if group:
            for item in items:
                root_item.takeRow(item.row())
            host_item.appendRows(items)
            root_item.appendRow(host_item)
            self._group_host_names.add(host_name)
        else:
            root_item.takeRow(host_item.row())
            for item in items:
                host_item.takeRow(item.row())
            root_item.appendRows(items)
            self._group_host_names.discard(host_name)

        self._controller.set_grouped_host_names(list(self._group_host_names))

    def is_host_grouped(self, host_name: str | None) -> bool:
        """Workfiles of the host are nested under the host item."""
        return host_name in self._group_host_names

    def has_grouped_hosts(self) -> bool:
        """Workfiles of any host are nested under the host item."""
        return bool(self._group_host_names & set(self._host_items_by_name))

    def get_index_by_workfile_id(
        self, workfile_id: str
    ) -> QtCore.QModelIndex:
        """Get index of a workfile item by its id.

        Workfiles of a grouped host are nested under the host item.

        Args:
            workfile_id (str): Workfile id.

        Returns:
            QtCore.QModelIndex: Index of the workfile item, invalid index
                if the workfile is not in the model.

        """
        for items in self._items_by_host_name.values():
            for item in items:
                if item.data(WORKFILE_ID_ROLE) == workfile_id:
                    return self.indexFromItem(item)
        return QtCore.QModelIndex()

    def flags(self, index):
        if index.column() != 0:
            index = self.index(index.row(), 0, index.parent())
        return super().flags(index)

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if role in {
            WORKFILE_ID_ROLE,
            HOST_NAME_ROLE,
            ITEM_TYPE_ROLE,
            FILE_SIZE_ROLE,
            UPDATED_BY_ROLE,
            UPDATED_BY_LABEL_ROLE,
            DESCRIPTION_ROLE,
        }:
            if index.column() != 0:
                index = index.sibling(index.row(), 0)
            return super().data(index, role)

        col = index.column()
        if col != 0:
            if role == QtCore.Qt.ToolTipRole and col == 1:
                # Name of the user whose avatar is shown in the column
                role = UPDATED_BY_LABEL_ROLE
            elif role != QtCore.Qt.DisplayRole:
                return None
            elif col == 1:
                role = UPDATED_AT_ROLE
            elif col == 2:
                role = FILE_SIZE_ROLE
            else:
                return None
            index = index.sibling(index.row(), 0)

        return super().data(index, role)

    def _on_selection_project_changed(self, event) -> None:
        self._selected_project_name = event["project_name"]
        self._selected_folder_id = None
        self._selected_task_id = None
        self._folder_has_tasks = None
        self.refresh(clear=True)

    def _on_selection_folder_changed(self, event) -> None:
        self._selected_project_name = event["project_name"]
        self._selected_folder_id = event["folder_id"]
        self._selected_task_id = None
        self._folder_has_tasks = None
        self.refresh(clear=True)

    def _on_selection_task_changed(self, event) -> None:
        self._selected_project_name = event["project_name"]
        self._selected_folder_id = event["folder_id"]
        self._selected_task_id = event["task_id"]
        self.refresh(clear=True)

    def _get_transparent_icon(self) -> QtGui.QIcon:
        if self._transparent_icon is None:
            self._transparent_icon = get_qt_icon(
                TransparentIcon(256)
            )
        return self._transparent_icon

    @staticmethod
    def _get_icon_def(icon_url: Optional[str]):
        if icon_url is None:
            return None
        base_url = ayon_api.get_base_url()
        if icon_url.startswith(base_url):
            return AYONUrlIcon(icon_url[len(base_url) + 1:])
        return UrlIcon(icon_url)

    def _get_icon(self, icon_url: Optional[str]) -> QtGui.QIcon:
        if icon_url is None:
            return self._get_transparent_icon()
        icon = self._cached_icons.get(icon_url)
        if icon is not None:
            return icon

        icon = get_qt_icon(self._get_icon_def(icon_url))
        if icon is None:
            icon = self._get_transparent_icon()
        self._cached_icons[icon_url] = icon
        return icon


def _sort_key(value) -> tuple:
    """Key to compare raw values of a column, missing values are lowest."""
    if value is None:
        return (0, 0)
    if isinstance(value, str):
        return (1, value.casefold())
    return (1, value)


class WorkfileSortFilterProxy(QtCore.QSortFilterProxyModel):
    """Sort workfiles by name per host, or by date and size of all hosts.

    Sorting by name keeps workfiles of the same host together, hosts are
    sorted by name regardless of the sort order. Sorting by modified date
    or size sorts workfiles of all hosts together, grouped host items are
    on top. Workfiles without a value, e.g. unknown size, are lowest.
    """

    def lessThan(self, source_left, source_right):
        l_fixed = self._fixed_order_key(source_left)
        r_fixed = self._fixed_order_key(source_right)
        if l_fixed != r_fixed:
            # Descending order calls 'lessThan(right, left)'
            if self.sortOrder() == QtCore.Qt.DescendingOrder:
                return r_fixed < l_fixed
            return l_fixed < r_fixed

        l_key = _sort_key(source_left.data(self.sortRole()))
        r_key = _sort_key(source_right.data(self.sortRole()))
        if l_key == r_key:
            # Same value, e.g. unknown size, fall back to name
            l_key = _sort_key(
                source_left.sibling(source_left.row(), 0).data()
            )
            r_key = _sort_key(
                source_right.sibling(source_right.row(), 0).data()
            )
        return l_key < r_key

    @staticmethod
    def _fixed_order_key(index) -> tuple:
        """Key of the order that does not change with the sort order."""
        host_key = _sort_key(index.data(HOST_NAME_ROLE))
        if index.column() == 0:
            # Workfiles of the same host are together
            return host_key
        if index.data(ITEM_TYPE_ROLE) == 1:
            # Grouped host items are on top
            return (0, host_key)
        return (1,)


class WorkfilesDelegate(TreeViewItemDelegate):
    """Unified delegate for the workfiles tree view.

    Column 0: workfile name with middle-elide, and a chat icon on the
        right when the workfile has a description. A publish icon left of
        it when versions were published from the workfile, hovering the
        icon shows the versions in a popup, a click pins it.
    Column 1: pretty-printed timestamp with the avatar of the user who
        made the last change.
    Column 2: file size in human-readable format.

    Model stores raw timestamp and size in bytes, so the columns are
    sorted by their values.

    Args:
        avatar_cache: Cache of the user avatars. The view should be
            repainted when an avatar is updated.
        parent: The parent widget.
        style_model: Style data of the tree view.
        published_versions_popup: Popup showing versions published from
            a workfile.
    """

    def __init__(
        self,
        avatar_cache: UserAvatarCache,
        parent: Optional[QtWidgets.QWidget] = None,
        style_model=None,
        published_versions_popup: Optional[PublishedVersionsPopup] = None,
    ) -> None:
        super().__init__(parent=parent, style_model=style_model)
        self._avatar_cache = avatar_cache
        self._published_versions_popup = published_versions_popup
        self._description_icon = get_qt_icon(
            MaterialSymbolsIcon(name="chat")
        )
        self._published_icon = get_qt_icon(
            MaterialSymbolsIcon(name="chip_extraction")
        )
        self._in_use_indicator: Optional[TaskInUseIndicator] = None

    def set_in_use_indicator(
        self, in_use_indicator: TaskInUseIndicator
    ) -> None:
        """Show which workfiles are in use next to the filename."""
        self._in_use_indicator = in_use_indicator

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() == 0:
            option.textElideMode = QtCore.Qt.ElideMiddle

        elif index.column() == 1:
            # Column 1 exposes timestamp through DisplayRole in WorkfilesModel.
            raw = index.data(QtCore.Qt.DisplayRole)
            text = ""
            if raw is not None:
                pretty = pretty_timestamp(raw)
                if pretty is not None:
                    text = pretty
            option.text = text
            # Never blocks, the avatar is downloaded in the background.
            set_avatar_decoration(
                option,
                self._avatar_cache,
                index.data(UPDATED_BY_ROLE),
                index.data(UPDATED_BY_LABEL_ROLE),
            )

        elif index.column() == 2:
            # Column 2 exposes size in bytes through DisplayRole.
            file_size = index.data(QtCore.Qt.DisplayRole)
            text = ""
            if file_size is not None:
                text = file_size_to_string(file_size)
            option.text = text

    @staticmethod
    def _show_description_icon(index) -> bool:
        description = index.data(DESCRIPTION_ROLE)
        return index.column() == 0 and bool(description)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if self._show_description_icon(index):
            self._paint_description_icon(painter, option)
        published_rect = self._get_published_icon_rect(option, index)
        if published_rect is not None:
            self._published_icon.paint(painter, published_rect)
        if (
            self._in_use_indicator is not None
            and self._in_use_indicator.get_sessions(index)
        ):
            opt = QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            self._in_use_indicator.paint(
                painter, opt, index, self._get_icons_width(opt, index)
            )

    def helpEvent(self, event, view, option, index):
        published_rect = self._get_published_icon_rect(option, index)
        if (
            event.type() == QtCore.QEvent.ToolTip
            and published_rect is not None
            and published_rect.contains(event.pos())
            and self._published_versions_popup is not None
        ):
            self._published_versions_popup.show_versions(
                index.data(PUBLISHED_VERSIONS_ROLE),
                self._get_published_popup_anchor(option, published_rect),
            )
            return True
        return super().helpEvent(event, view, option, index)

    def editorEvent(self, event, model, option, index):
        # Click on the icon pins the popup with the versions
        if (
            event.type() == QtCore.QEvent.MouseButtonPress
            and event.button() == QtCore.Qt.LeftButton
            and self._published_versions_popup is not None
        ):
            icon_rect = self._get_published_icon_rect(option, index)
            if icon_rect is not None and icon_rect.contains(event.pos()):
                self._published_versions_popup.show_versions(
                    index.data(PUBLISHED_VERSIONS_ROLE),
                    self._get_published_popup_anchor(option, icon_rect),
                    pinned=True,
                )
                return True
        return super().editorEvent(event, model, option, index)

    def _get_reserved_right_width(self, option, index) -> int:
        width = self._get_icons_width(option, index)
        if self._in_use_indicator is not None:
            width += self._in_use_indicator.get_reserved_width(
                option, index, width
            )
        return width

    def _get_icons_width(self, option, index) -> int:
        width = 0
        if self._show_description_icon(index):
            width += DESCRIPTION_ICON_SIZE + 6  # padding
        if self._get_published_icon_rect(option, index) is not None:
            width += PUBLISHED_ICON_SIZE + 6
        return width

    def _get_published_icon_rect(self, option, index):
        if index.column() != 0 or not index.data(PUBLISHED_VERSIONS_ROLE):
            return None
        right = option.rect.right() - 4
        if self._show_description_icon(index):
            right -= DESCRIPTION_ICON_SIZE + 6
        icon_rect = QtCore.QRect(
            0, 0, PUBLISHED_ICON_SIZE, PUBLISHED_ICON_SIZE
        )
        icon_rect.moveCenter(option.rect.center())
        icon_rect.moveRight(right)
        return icon_rect

    @staticmethod
    def _get_published_popup_anchor(option, icon_rect):
        # Popup does not cover the chat icon right of the icon
        anchor_rect = QtCore.QRect(icon_rect)
        anchor_rect.setRight(option.rect.right() - 4)
        return anchor_rect

    def _paint_description_icon(self, painter, option) -> None:
        icon_rect = QtCore.QRect(
            0, 0, DESCRIPTION_ICON_SIZE, DESCRIPTION_ICON_SIZE
        )
        icon_rect.moveCenter(option.rect.center())
        icon_rect.moveRight(option.rect.right() - 4)
        self._description_icon.paint(painter, icon_rect)


class WorkfilesPage(AYContainer):
    def __init__(
        self,
        controller: AbstractLauncherFrontEnd,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
            layout_spacing=0,
        )

        workfiles_view = AYTreeView(self)
        workfiles_view.setHeaderHidden(False)
        # Indentation is used only when workfiles are grouped by host
        indentation = workfiles_view.indentation()
        workfiles_view.setIndentation(0)
        workfiles_view.setSortingEnabled(True)
        workfiles_view.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        workfiles_view.setSelectionMode(
            QtWidgets.QAbstractItemView.SingleSelection
        )

        workfiles_model = WorkfilesModel(controller)
        workfiles_proxy = WorkfileSortFilterProxy()
        workfiles_proxy.setSourceModel(workfiles_model)

        workfiles_view.setModel(workfiles_proxy)

        avatar_cache = UserAvatarCache(workfiles_view)
        avatar_cache.avatar_updated.connect(self._on_avatar_updated)

        workfiles_delegate = WorkfilesDelegate(
            avatar_cache,
            parent=workfiles_view,
            style_model=get_ayon_style().model,
            published_versions_popup=PublishedVersionsPopup(
                avatar_cache,
                self._get_version_thumbnail_paths,
                workfiles_view,
            ),
        )
        workfiles_view.setItemDelegate(workfiles_delegate)

        # Empty state in the middle of the view, like in the web frontend
        viewport = workfiles_view.viewport()
        empty_icon = AYLabel(
            icon="home_repair_service",
            icon_size=32,
            icon_color=get_ayon_style().model.palette().get(
                "--md-sys-color-outline-dark", ""
            ),
            parent=viewport,
        )
        empty_icon.setAlignment(QtCore.Qt.AlignCenter)
        empty_label = AYLabel(dim=True, flexible=True, parent=viewport)
        empty_label.setAlignment(QtCore.Qt.AlignCenter)
        empty_label.setWordWrap(True)
        empty_layout = QtWidgets.QVBoxLayout(viewport)
        empty_layout.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        empty_layout.setContentsMargins(16, 16, 16, 16)
        empty_layout.setSpacing(12)
        empty_layout.addStretch(1)
        empty_layout.addWidget(empty_icon)
        empty_layout.addWidget(empty_label)
        empty_layout.addStretch(1)
        for widget in (empty_icon, empty_label):
            widget.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            widget.setVisible(False)

        in_use_indicator = TaskInUseIndicator(
            workfiles_view, UPDATED_BY_ROLE, UPDATED_BY_LABEL_ROLE
        )
        workfiles_delegate.set_in_use_indicator(in_use_indicator)

        self.add_widget(workfiles_view, stretch=1)

        resize_timer = QtCore.QTimer()

        workfiles_view.selectionModel().selectionChanged.connect(
            self._on_selection_changed
        )
        workfiles_model.refreshed.connect(self._update_indentation)
        workfiles_model.refreshed.connect(self._update_empty_state)
        workfiles_model.loading_changed.connect(self._update_empty_state)
        workfiles_view.customContextMenuRequested.connect(
            self._on_custom_menu_request
        )
        resize_timer.timeout.connect(self._on_resize_timer)
        workfiles_model.refreshed.connect(self._update_in_use_context)

        self._controller = controller
        self._in_use_indicator = in_use_indicator
        self._workfiles_view = workfiles_view
        self._workfiles_delegate = workfiles_delegate
        self._workfiles_model = workfiles_model
        self._workfiles_proxy = workfiles_proxy
        self._empty_icon = empty_icon
        self._empty_label = empty_label
        self._resize_timer = resize_timer
        self._resize_counter = 0
        self._indentation = indentation

        # Workfile the expected selection is waiting to select, in a tuple
        #   as 'None' is a valid expectation - there is no workfile.
        self._expected_workfile = None

        controller.register_event_callback(
            "expected_selection_changed",
            self._on_expected_selection_changed,
        )
        workfiles_model.loading_changed.connect(
            self._on_workfiles_loading_changed
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)

        self._resize_timer.start()

    def refresh(self) -> None:
        self._workfiles_model.refresh()

    def set_folder_has_tasks(self, has_tasks: bool) -> None:
        self._workfiles_model.set_folder_has_tasks(has_tasks)

    def _on_expected_selection_changed(self, event):
        workfile_data = event.data.get("workfile")
        if not workfile_data or not workfile_data["current"]:
            return
        self._expected_workfile = (workfile_data["id"],)
        self._select_expected_workfile()

    def _on_workfiles_loading_changed(self, loading: bool) -> None:
        if not loading:
            self._select_expected_workfile()

    def _select_expected_workfile(self) -> None:
        # Workfiles of the selected task are fetched in the background, the
        #   model tells when they arrived and are filled in.
        if (
            self._expected_workfile is None
            or self._workfiles_model.is_loading()
        ):
            return

        workfile_id = self._expected_workfile[0]
        self._expected_workfile = None
        proxy_index = QtCore.QModelIndex()
        if workfile_id is not None:
            index = self._workfiles_model.get_index_by_workfile_id(
                workfile_id
            )
            proxy_index = self._workfiles_proxy.mapFromSource(index)

        # Not in the model if the workfile is gone. Scrolling to it
        #   expands the host item of a grouped host.
        if proxy_index.isValid():
            self._workfiles_view.selectionModel().setCurrentIndex(
                proxy_index,
                QtCore.QItemSelectionModel.ClearAndSelect
                | QtCore.QItemSelectionModel.Rows,
            )
            self._workfiles_view.scrollTo(proxy_index)
        else:
            # Do not keep a workfile selected before
            self.deselect()
        self._controller.expected_workfile_selected(workfile_id)

    def deselect(self):
        sel_model = self._workfiles_view.selectionModel()
        sel_model.clearSelection()

    def _get_version_thumbnail_paths(
        self, version_ids: set[str]
    ) -> dict[str, Optional[str]]:
        return self._controller.get_thumbnail_paths(
            self._controller.get_selected_project_name(),
            "version",
            version_ids,
            use_server_fallback=False,
        )

    def _on_resize_timer(self):
        # --- NOTE ---
        # Because the date column does not store string value to display
        #   but float value then displayed using delegate we're not
        #   able to get the width of the column using standard methods.
        # For that a default width of date column is set to 160 but resizing
        #   second column is not allowed, instead we can resize the first
        #   column. For that we need size of the view which is known only
        #   after 2 Qt app loops.

        # Make sure the logic happens only once
        if self._resize_counter == 2:
            self._resize_timer.stop()
            return

        self._resize_counter += 1
        if self._resize_counter < 2:
            return

        # NOTE changing resize mode during initialization crashes application
        view_header = self._workfiles_view.header()
        view_header.setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Interactive
        )
        view_header.setSectionResizeMode(
            1, QtWidgets.QHeaderView.ResizeMode.Interactive
        )
        view_header.setSectionResizeMode(
            2, QtWidgets.QHeaderView.ResizeMode.Interactive
        )

        # Resize workfiles column
        # - modified column shows avatar of the user next to the date
        col_1_width = 140 + ITEM_AVATAR_SIZE + 6
        col_2_width = 80
        view_size = self._workfiles_view.size()
        col_0_width = view_size.width() - (col_1_width + col_2_width)
        if col_0_width < 120:
            col_0_width = 120
        view_header.resizeSection(0, col_0_width)
        view_header.resizeSection(1, col_1_width)
        view_header.resizeSection(2, col_2_width)

    def _update_in_use_context(self) -> None:
        """Request sessions of selected task.

        The request has the lowest priority in the task queue, so it does
        not delay workfiles that are being fetched.
        """
        project_name, task_id = self._workfiles_model.get_selected_context()
        if not project_name or not task_id:
            self._in_use_indicator.set_context(None)
            return
        self._in_use_indicator.set_context(
            (project_name, task_id),
            lambda: self._controller.get_tasks_in_use_sessions(
                project_name, [task_id]
            ).get(task_id, []),
        )

    def _on_avatar_updated(self, _username: str) -> None:
        self._workfiles_view.viewport().update()

    def _on_selection_changed(self, selected, _deselected) -> None:
        workfile_id = None
        for index in selected.indexes():
            workfile_id = index.data(WORKFILE_ID_ROLE)
        self._controller.set_selected_workfile(workfile_id)

    def _update_empty_state(self) -> None:
        message = None
        if not self._workfiles_model.is_loading():
            message = self._workfiles_model.get_empty_message()
        self._empty_icon.setVisible(bool(message))
        self._empty_label.setVisible(bool(message))
        self._empty_label.setText(message or "")

    def _update_indentation(self) -> None:
        indentation = 0
        if self._workfiles_model.has_grouped_hosts():
            indentation = self._indentation
        self._workfiles_view.setIndentation(indentation)

    def _on_custom_menu_request(self, point):
        index = self._workfiles_view.indexAt(point)
        if not index.isValid():
            return

        item_type = index.data(ITEM_TYPE_ROLE)
        if item_type is None:
            return

        action_title = None
        host_name = index.data(HOST_NAME_ROLE)
        if item_type == 1:
            action_title = "Ungroup"
        elif item_type == 0:
            action_title = "Group by host"
            if self._workfiles_model.is_host_grouped(host_name):
                action_title = "Ungroup by host"

        if action_title is None:
            return

        menu = AYMenu(self._workfiles_view)
        menu.addAction(action_title)

        global_pos = self._workfiles_view.viewport().mapToGlobal(point)
        action = menu.exec_(global_pos)
        if action is not None:
            self._workfiles_model.set_group_by_host_name(host_name)
            self._update_indentation()
