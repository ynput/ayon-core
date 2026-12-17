from __future__ import annotations

from typing import Optional

from qtpy import QtWidgets, QtGui, QtCore

from ayon_core.lib import Logger
from ayon_core.lib.icon_definitions import (
    MaterialSymbolsIcon,
)
from ayon_core.style import (
    get_disabled_entity_icon_color,
    get_default_entity_icon_color,
)
from ayon_core.ui.components import AYTreeView

from ayon_core.ui.style_types import get_ayon_style
from ayon_core.ui.variants import QTreeViewVariants
from ayon_core.ui.components.tree_view import CenteredIconDelegate

from .lib import RefreshThread, get_qt_icon
from .entity_thumbnails import (
    EntityThumbnailsPainter,
    EntityThumbnailDelegate,
)
from .task_in_use_indicator import TasksInUseIndicator

TASKS_MODEL_SENDER_NAME = "qt_tasks_model"
ITEM_ID_ROLE = QtCore.Qt.UserRole + 1
PARENT_ID_ROLE = QtCore.Qt.UserRole + 2
ITEM_NAME_ROLE = QtCore.Qt.UserRole + 3
TASK_TYPE_ROLE = QtCore.Qt.UserRole + 4
TASK_TYPE_ORDER_ROLE = QtCore.Qt.UserRole + 5
TASK_STATUS_ROLE = QtCore.Qt.UserRole + 6
TASK_STATUS_ICON_ROLE = QtCore.Qt.UserRole + 7


class TasksQtModel(QtGui.QStandardItemModel):
    """Tasks model which cares about refresh of tasks by folder id.

    Args:
        controller (AbstractWorkfilesFrontend): The control object.

    """
    _default_task_icon = None
    refreshed = QtCore.Signal()
    project_changed = QtCore.Signal()
    column_labels = ["Tasks", ""]

    def __init__(self, controller):
        super().__init__()

        self.setColumnCount(len(self.column_labels))
        for idx, label in enumerate(self.column_labels):
            self.setHeaderData(idx, QtCore.Qt.Horizontal, label)

        self._controller = controller

        self._items_by_name = {}
        self._has_content = False
        self._is_refreshing = False

        self._invalid_selection_item_used = False
        self._invalid_selection_item = None
        self._empty_tasks_item_used = False
        self._empty_tasks_item = None

        self._last_project_name = None
        self._last_folder_id = None

        self._refresh_threads = {}
        self._current_refresh_thread = None

        # Initial state
        self._add_invalid_selection_item()

    def _clear_items(self):
        self._items_by_name = {}
        self._has_content = False
        self._remove_invalid_items()
        root_item = self.invisibleRootItem()
        while root_item.rowCount() != 0:
            root_item.takeRow(0)

    def refresh(self):
        """Refresh tasks for last project and folder."""

        self._refresh(self._last_project_name, self._last_folder_id)

    def set_context(self, project_name, folder_id):
        """Set context for which should be tasks showed.

        Args:
            project_name (Union[str]): Name of project.
            folder_id (Union[str, None]): Folder id.
        """

        self._refresh(project_name, folder_id)

    def get_index_by_name(self, task_name):
        """Find item by name and return its index.

        Returns:
            QtCore.QModelIndex: Index of item. Is invalid if task is not
                found by name.
        """

        item = self._items_by_name.get(task_name)
        if item is None:
            return QtCore.QModelIndex()
        return self.indexFromItem(item)

    def get_last_project_name(self):
        """Get last refreshed project name.

        Returns:
            Union[str, None]: Project name.
        """

        return self._last_project_name

    def get_last_folder_id(self):
        """Get last refreshed folder id.

        Returns:
            Union[str, None]: Folder id.
        """

        return self._last_folder_id

    def _get_invalid_selection_item(self):
        if self._invalid_selection_item is None:
            item = QtGui.QStandardItem("Select a folder")
            item.setFlags(QtCore.Qt.NoItemFlags)
            icon = get_qt_icon(MaterialSymbolsIcon(
                "folder_open",
                color=get_disabled_entity_icon_color(),
            ))
            item.setData(icon, QtCore.Qt.DecorationRole)
            self._invalid_selection_item = item
        return self._invalid_selection_item

    def _get_empty_task_item(self):
        if self._empty_tasks_item is None:
            item = QtGui.QStandardItem("No task")
            icon = get_qt_icon(MaterialSymbolsIcon(
                "indeterminate_check_box",
                color=get_disabled_entity_icon_color(),
            ))
            item.setData(icon, QtCore.Qt.DecorationRole)
            item.setFlags(QtCore.Qt.NoItemFlags)
            self._empty_tasks_item = item
        return self._empty_tasks_item

    def _add_invalid_item(self, item):
        self._clear_items()
        root_item = self.invisibleRootItem()
        root_item.appendRow(item)

    def _remove_invalid_item(self, item):
        root_item = self.invisibleRootItem()
        root_item.takeRow(item.row())

    def _remove_invalid_items(self):
        self._remove_invalid_selection_item()
        self._remove_empty_task_item()

    def _add_invalid_selection_item(self):
        if not self._invalid_selection_item_used:
            self._add_invalid_item(self._get_invalid_selection_item())
            self._invalid_selection_item_used = True

    def _remove_invalid_selection_item(self):
        if self._invalid_selection_item:
            self._remove_invalid_item(self._get_invalid_selection_item())
            self._invalid_selection_item_used = False

    def _add_empty_task_item(self):
        if not self._empty_tasks_item_used:
            self._add_invalid_item(self._get_empty_task_item())
            self._empty_tasks_item_used = True

    def _remove_empty_task_item(self):
        if self._empty_tasks_item_used:
            self._remove_invalid_item(self._get_empty_task_item())
            self._empty_tasks_item_used = False

    def _refresh(self, project_name, folder_id):
        project_changed = self._last_project_name != project_name
        self._is_refreshing = True
        self._last_project_name = project_name
        self._last_folder_id = folder_id
        if project_changed:
            self.project_changed.emit()

        if not folder_id:
            self._add_invalid_selection_item()
            self._current_refresh_thread = None
            self._is_refreshing = False
            self.refreshed.emit()
            return

        thread = self._refresh_threads.get(folder_id)
        if thread is not None:
            self._current_refresh_thread = thread
            return
        thread = RefreshThread(
            folder_id,
            self._thread_getter,
            project_name,
            folder_id
        )
        self._current_refresh_thread = thread
        self._refresh_threads[thread.id] = thread
        thread.refresh_finished.connect(self._on_refresh_thread)
        thread.start()

    def _thread_getter(self, project_name, folder_id):
        task_items = self._controller.get_task_items(
            project_name, folder_id, sender=TASKS_MODEL_SENDER_NAME
        )
        task_type_items = {}
        if hasattr(self._controller, "get_task_type_items"):
            task_type_items = self._controller.get_task_type_items(
                project_name, sender=TASKS_MODEL_SENDER_NAME
            )

        status_items = []
        if hasattr(self._controller, "get_project_status_items"):
            status_items = self._controller.get_project_status_items(
                project_name, sender=TASKS_MODEL_SENDER_NAME
            )
        return task_items, task_type_items, status_items

    @classmethod
    def _get_default_task_icon(cls):
        if cls._default_task_icon is None:
            cls._default_task_icon = get_qt_icon(MaterialSymbolsIcon(
                "check_circle",
                color=get_default_entity_icon_color()
            ))
        return cls._default_task_icon

    def _get_task_item_icon(
        self,
        task_item,
        task_type_item_by_name,
        task_type_icon_cache
    ):
        icon = task_type_icon_cache.get(task_item.task_type)
        if icon is not None:
            return icon

        task_type_item = task_type_item_by_name.get(
            task_item.task_type
        )
        icon = None
        if task_type_item is not None:
            color = task_type_item.color or get_default_entity_icon_color()
            icon = get_qt_icon(MaterialSymbolsIcon(
                task_type_item.icon,
                color=color,
            ))

        if icon is None:
            icon = self._get_default_task_icon()
        task_type_icon_cache[task_item.task_type] = icon
        return icon

    def _fill_data_from_thread(self, thread):
        task_items, task_type_items, status_items = thread.get_result()
        # Task items are refreshed
        if task_items is None:
            return

        # No tasks are available on folder
        if not task_items:
            self._add_empty_task_item()
            return
        self._remove_invalid_items()

        status_icon_by_name = {}
        for status in status_items:
            icon = None
            if status.icon:
                icon = get_qt_icon(
                    MaterialSymbolsIcon(status.icon, color=status.color)
                )
            status_icon_by_name[status.name] = icon

        task_type_item_by_name = {
            task_type_item.name: task_type_item
            for task_type_item in task_type_items
        }
        task_type_icon_cache = {}
        new_items = []
        new_names = set()
        for task_item in task_items:
            name = task_item.name
            new_names.add(name)
            item = self._items_by_name.get(name)
            if item is None:
                item = QtGui.QStandardItem()
                item.setEditable(False)
                item.setColumnCount(self.columnCount())
                new_items.append(item)
                self._items_by_name[name] = item

            icon = self._get_task_item_icon(
                task_item,
                task_type_item_by_name,
                task_type_icon_cache
            )
            item.setData(task_item.label, QtCore.Qt.DisplayRole)
            item.setData(task_item.full_label, QtCore.Qt.ToolTipRole)
            item.setData(name, ITEM_NAME_ROLE)
            item.setData(task_item.id, ITEM_ID_ROLE)
            item.setData(task_item.task_type, TASK_TYPE_ROLE)
            item.setData(task_item.parent_id, PARENT_ID_ROLE)
            item.setData(task_item.task_type_order, TASK_TYPE_ORDER_ROLE)
            item.setData(task_item.status, TASK_STATUS_ROLE)
            item.setData(icon, QtCore.Qt.DecorationRole)
            status_icon = status_icon_by_name.get(task_item.status)
            item.setData(status_icon, TASK_STATUS_ICON_ROLE)

        root_item = self.invisibleRootItem()

        for name in set(self._items_by_name) - new_names:
            item = self._items_by_name.pop(name)
            root_item.removeRow(item.row())

        if new_items:
            root_item.appendRows(new_items)

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None

        if index.column() != 0:
            return self._get_index_data(index, role)
        return super().data(index, role)

    def _get_index_data(self, index, role):
        """Get data for index with column 1 or higher.

        Allow classes inheriting from this class to change the 'data' method
            behavior. Without this they can't use 'super' call.

        """
        index = index.sibling(index.row(), 0)
        if role == QtCore.Qt.DecorationRole:
            role = TASK_STATUS_ICON_ROLE
        elif role == QtCore.Qt.ToolTipRole:
            role = TASK_STATUS_ROLE
        elif role < QtCore.Qt.UserRole:
            return None
        return super().data(index, role)

    def flags(self, index):
        if not index.isValid():
            return QtCore.Qt.NoItemFlags

        if index.column() != 0:
            return self._get_index_flags(index)
        return super().flags(index)

    def _get_index_flags(self, index):
        index = index.sibling(index.row(), 0)
        return super().flags(index)

    def _on_refresh_thread(self, thread_id):
        """Callback when refresh thread is finished.

        Technically can be running multiple refresh threads at the same time,
        to avoid using values from wrong thread, we check if thread id is
        current refresh thread id.

        Tasks are stored by name, so if a folder has same task name as
        previously selected folder it keeps the selection.

        Args:
            thread_id (str): Thread id.
        """
        # Make sure to remove thread from '_refresh_threads' dict
        thread = self._refresh_threads.pop(thread_id)
        if (
            self._current_refresh_thread is None
            or thread_id != self._current_refresh_thread.id
        ):
            return

        self._fill_data_from_thread(thread)

        self._has_content = bool(self._items_by_name)
        self._current_refresh_thread = None
        self._is_refreshing = False
        self.refreshed.emit()

    @property
    def is_refreshing(self):
        """Model is refreshing.

        Returns:
            bool: Model is refreshing
        """

        return self._is_refreshing

    @property
    def has_content(self):
        """Model has content.

        Returns:
            bools: Have at least one task.
        """

        return self._has_content


class TasksProxyModel(QtCore.QSortFilterProxyModel):
    def __init__(self):
        super().__init__()

        self._task_ids_filter: Optional[set[str]] = None
        self._task_type_sorting_enabled = False

    def set_task_ids_filter(self, task_ids: Optional[set[str]]):
        if self._task_ids_filter == task_ids:
            return
        self._task_ids_filter = task_ids
        self.invalidateFilter()

    def set_task_type_sorting_enabled(self, enabled: bool):
        if self._task_type_sorting_enabled is not enabled:
            self._task_type_sorting_enabled = enabled

    def lessThan(self, source_left, source_right):
        if self._task_type_sorting_enabled:
            left_sort = source_left.data(TASK_TYPE_ORDER_ROLE)
            right_sort = source_right.data(TASK_TYPE_ORDER_ROLE)
            if (
                left_sort is not None
                and right_sort is not None
                and left_sort != right_sort
            ):
                return left_sort < right_sort
        return super().lessThan(source_left, source_right)

    def filterAcceptsRow(self, row, parent_index):
        if self._task_ids_filter is not None:
            if not self._task_ids_filter:
                return False
            source_index = self.sourceModel().index(row, 0, parent_index)
            task_id = source_index.data(ITEM_ID_ROLE)
            if task_id is not None and task_id not in self._task_ids_filter:
                return False
        return super().filterAcceptsRow(row, parent_index)


class _TasksDelegate(EntityThumbnailDelegate):
    """Paints badge of users working on a task left of the thumbnail."""

    def __init__(
        self,
        thumbnails_painter: EntityThumbnailsPainter,
        in_use_indicator: TasksInUseIndicator,
        **kwargs,
    ) -> None:
        super().__init__(thumbnails_painter, **kwargs)
        self._in_use_indicator = in_use_indicator

    def _get_reserved_right_width(self, option, index) -> int:
        width = super()._get_reserved_right_width(option, index)
        return width + self._in_use_indicator.get_reserved_width(
            option, index, width
        )

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if not self._in_use_indicator.get_sessions(index):
            return
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        self._in_use_indicator.paint(
            painter, opt, index, super()._get_reserved_right_width(opt, index)
        )


class TasksWidget(QtWidgets.QWidget):
    """Tasks widget.

    Widget that handles tasks view, model and selection.

    Args:
        controller (AbstractWorkfilesFrontend): Workfiles controller.
        parent (QtWidgets.QWidget): Parent widget.
        handle_expected_selection (Optional[bool]): Handle expected selection.
        view_variant (QTreeViewVariants): Style variant of tasks view.
    """
    log = Logger.get_logger("TasksWidget")

    refreshed = QtCore.Signal()
    selection_changed = QtCore.Signal()

    def __init__(
        self,
        controller,
        parent,
        handle_expected_selection=False,
        view_variant=QTreeViewVariants.Default,
    ):
        super().__init__(parent)

        tasks_view = AYTreeView(self, variant=view_variant)
        tasks_view.setIndentation(0)
        tasks_view.setHeaderHidden(False)
        tasks_view.setSelectionMode(
            AYTreeView.SelectionMode.SingleSelection
        )

        tasks_model = TasksQtModel(controller)
        tasks_proxy_model = TasksProxyModel()
        tasks_proxy_model.setSourceModel(tasks_model)
        tasks_proxy_model.setSortCaseSensitivity(QtCore.Qt.CaseInsensitive)

        tasks_view.setModel(tasks_proxy_model)

        header = tasks_view.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        header.setSectionResizeMode(
            1, QtWidgets.QHeaderView.ResizeMode.Fixed
        )
        header.setMinimumSectionSize(28)
        header.resizeSection(1, 28)
        tasks_view.setColumnHidden(1, True)
        tasks_view.setItemDelegateForColumn(
            1,
            CenteredIconDelegate(
                parent=tasks_view,
                style_model=get_ayon_style().model,
                variant=QTreeViewVariants.Default.value,
            )
        )
        # Thumbnails are painted on the right side of task label
        thumbnails_painter = EntityThumbnailsPainter(
            tasks_view, controller, "task", ITEM_ID_ROLE
        )
        delegate_kwargs = {
            "parent": tasks_view,
            "style_model": get_ayon_style().model,
            "variant": QTreeViewVariants.Default.value,
        }
        in_use_indicator = None
        if hasattr(controller, "get_tasks_in_use_sessions"):
            in_use_indicator = TasksInUseIndicator(tasks_view, ITEM_ID_ROLE)
            delegate = _TasksDelegate(
                thumbnails_painter, in_use_indicator, **delegate_kwargs
            )
        else:
            delegate = EntityThumbnailDelegate(
                thumbnails_painter, **delegate_kwargs
            )
        tasks_view.setItemDelegateForColumn(0, delegate)

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(tasks_view, 1)

        controller.register_event_callback(
            "tasks.refresh.finished",
            self._on_tasks_refresh_finished
        )
        controller.register_event_callback(
            "selection.folder.changed",
            self._folder_selection_changed
        )
        controller.register_event_callback(
            "expected_selection_changed",
            self._on_expected_selection_change
        )

        selection_model = tasks_view.selectionModel()
        selection_model.selectionChanged.connect(self._on_selection_change)

        tasks_model.refreshed.connect(self._on_tasks_model_refresh)
        tasks_model.project_changed.connect(self._on_tasks_project_change)

        self._controller = controller
        self._tasks_view = tasks_view
        self._tasks_model = tasks_model
        self._tasks_proxy_model = tasks_proxy_model
        self._thumbnails_painter = thumbnails_painter
        self._in_use_indicator = in_use_indicator

        self._selected_folder_id = None

        self._handle_expected_selection = handle_expected_selection
        self._expected_selection_data = None

    def refresh(self):
        """Refresh folders for last selected project.

        Force to update folders model from controller. This may or may not
        trigger query from server, that's based on controller's cache.
        """
        self._tasks_model.refresh()

    @property
    def has_content(self):
        """Has at least one task.

        Returns:
            bool: True if model has at least one task.
        """
        return self._tasks_model.has_content

    def get_selected_task_info(self):
        """Get selected task info.

        Example output::

            {
                "task_id": "5e7e3e3e3e3e3e3e3e3e3e3e",
                "task_name": "modeling",
                "task_type": "Modeling"
            }

        Returns:
            dict[str, Union[str, None]]: Task info.

        """
        _, task_id, task_name, task_type = self._get_selected_item_ids()
        return {
            "task_id": task_id,
            "task_name": task_name,
            "task_type": task_type,
        }

    def get_selected_task_id(self):
        """Get selected task id.

        Returns:
            Union[str, None]: Task id.

        """
        return self.get_selected_task_info()["task_id"]

    def get_selected_task_name(self):
        """Get selected task name.

        Returns:
            Union[str, None]: Task name.
        """

        return self.get_selected_task_info()["task_name"]

    def get_selected_task_type(self):
        """Get selected task type.

        Returns:
            Union[str, None]: Task type.

        """
        return self.get_selected_task_info()["task_type"]

    def set_selected_task(self, task_name):
        """Set selected task by name.

        Args:
            task_name (str): Task name.

        Returns:
            bool: Task was selected.

        """
        if task_name is None:
            self._tasks_view.clearSelection()
            return True

        if task_name == self.get_selected_task_name():
            return True
        index = self._tasks_model.get_index_by_name(task_name)
        if not index.isValid():
            return False

        proxy_index = self._tasks_proxy_model.mapFromSource(index)
        if not proxy_index.isValid():
            return False

        selection_model = self._tasks_view.selectionModel()
        selection_model.setCurrentIndex(
            proxy_index,
            QtCore.QItemSelectionModel.ClearAndSelect
            | QtCore.QItemSelectionModel.Rows
        )
        return True

    def set_task_ids_filter(self, task_ids: Optional[list[str]]):
        """Set filter of folder ids.

        Args:
            task_ids (list[str]): The list of folder ids.

        """
        self._tasks_proxy_model.set_task_ids_filter(task_ids)

    def set_status_column_visible(self, visible: bool):
        self._tasks_view.setColumnHidden(1, not visible)

    def set_thumbnails_visible(self, visible: bool):
        """Show or hide task thumbnails.

        Thumbnails are visible by default, if the controller implements
        'get_thumbnail_paths'.
        """
        self._thumbnails_painter.set_enabled(visible)

    def _on_tasks_refresh_finished(self, event):
        """Tasks were refreshed in controller.

        Ignore if refresh was triggered by tasks model, or refreshed folder is
        not the same as currently selected folder.

        Args:
            event (Event): Event object.
        """

        # Refresh only if current folder id is the same
        if (
            event["sender"] == TASKS_MODEL_SENDER_NAME
            or event["folder_id"] != self._selected_folder_id
        ):
            return

        self._tasks_model.set_context(
            event["project_name"], self._selected_folder_id
        )

    def _folder_selection_changed(self, event):
        self._selected_folder_id = event["folder_id"]
        self._tasks_model.set_context(
            event["project_name"], self._selected_folder_id
        )

    def _on_tasks_model_refresh(self):
        if not self._set_expected_selection():
            self._on_selection_change()

        self._update_task_type_sorting()
        self._thumbnails_painter.set_project_name(
            self._tasks_model.get_last_project_name()
        )
        if self._in_use_indicator is not None:
            self._update_in_use_context()
        self.refreshed.emit()

    def _update_in_use_context(self):
        """Request sessions of shown tasks after the tasks are shown."""
        project_name = self._tasks_model.get_last_project_name()
        task_ids = [
            self._tasks_model.index(row, 0).data(ITEM_ID_ROLE)
            for row in range(self._tasks_model.rowCount())
        ]
        task_ids = [task_id for task_id in task_ids if task_id]
        if not project_name or not task_ids:
            self._in_use_indicator.set_context(None)
            return
        controller = self._controller
        self._in_use_indicator.set_context(
            (project_name, self._tasks_model.get_last_folder_id()),
            lambda: controller.get_tasks_in_use_sessions(
                project_name, task_ids
            ),
        )

    def _on_tasks_project_change(self):
        self._update_task_type_sorting()

    def _get_selected_item_ids(self):
        selection_model = self._tasks_view.selectionModel()
        for index in selection_model.selectedRows():
            task_id = index.data(ITEM_ID_ROLE)
            task_name = index.data(ITEM_NAME_ROLE)
            task_type = index.data(TASK_TYPE_ROLE)
            parent_id = index.data(PARENT_ID_ROLE)
            if task_name is not None:
                return parent_id, task_id, task_name, task_type
        return self._selected_folder_id, None, None, None

    def _on_selection_change(self):
        # Don't trigger task change during refresh
        #   - a task was deselected if that happens
        #   - can cause crash triggered during tasks refreshing
        if self._tasks_model.is_refreshing:
            return

        _parent_id, task_id, task_name, _ = self._get_selected_item_ids()
        self._controller.set_selected_task(task_id, task_name)
        self.selection_changed.emit()

    # Expected selection handling
    def _on_expected_selection_change(self, event):
        self._update_expected_selection(event.data)

    def _set_expected_selection(self):
        if not self._handle_expected_selection:
            return False

        if self._expected_selection_data is None:
            return False
        folder_id = self._expected_selection_data["folder_id"]
        task_name = self._expected_selection_data["task_name"]
        self._expected_selection_data = None
        model_folder_id = self._tasks_model.get_last_folder_id()
        if folder_id != model_folder_id:
            return False
        if task_name is not None:
            index = self._tasks_model.get_index_by_name(task_name)
            if index.isValid():
                proxy_index = self._tasks_proxy_model.mapFromSource(index)
                self._tasks_view.setCurrentIndex(proxy_index)
        self._controller.expected_task_selected(folder_id, task_name)
        return True

    def _update_task_type_sorting(self):
        project_name = self._tasks_model.get_last_project_name()
        if project_name is None:
            return

        use_task_type_sorting = False
        if hasattr(self._controller, "get_task_sorting_mode"):
            mode = self._controller.get_task_sorting_mode(project_name)
            if mode == "type":
                use_task_type_sorting = True
            elif mode == "name":
                pass
            else:
                self.log.warning(
                    f"Unknown sort type '{mode}' falling to 'type'"
                )

        else:
            use_task_type_sorting = False
            self.log.warning(
                f"Controller '{self._controller}' doesn't have"
                " 'get_task_sorting_mode' method."
                f" The sorting will be disabled.."
            )

        self._tasks_proxy_model.set_task_type_sorting_enabled(
            use_task_type_sorting
        )
        self._tasks_proxy_model.sort(0)

    def _update_expected_selection(self, expected_data=None):
        if not self._handle_expected_selection:
            return
        if expected_data is None:
            expected_data = self._controller.get_expected_selection_data()

        folder_data = expected_data.get("folder")
        task_data = expected_data.get("task")
        if (
            not folder_data
            or not task_data
            or not task_data["current"]
        ):
            return
        folder_id = folder_data["id"]
        self._expected_selection_data = {
            "task_name": task_data["name"],
            "folder_id": folder_id,
        }
        model_folder_id = self._tasks_model.get_last_folder_id()
        if folder_id != model_folder_id or self._tasks_model.is_refreshing:
            return
        self._set_expected_selection()
