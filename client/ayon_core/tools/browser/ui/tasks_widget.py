from __future__ import annotations

import collections
import hashlib
from typing import Any

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.lib import Logger
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.style import get_default_entity_icon_color
from ayon_core.tools.utils import TASKS_MODEL_SENDER_NAME
from ayon_core.tools.utils.lib import RefreshThread, get_qt_icon
from ayon_core.ui.components.container import AYContainer
from ayon_core.ui.components.frame import AYFrame
from ayon_core.ui.components.label import AYLabel
from ayon_core.ui.components.table_filter import NO_VALUE
from ayon_core.ui.components.tree_view import AYTreeView, CenteredIconDelegate
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.ui.variants import QTreeViewVariants


TASK_DATA_ROLE = QtCore.Qt.ItemDataRole.UserRole
log = Logger.get_logger(__name__)
_ACTIVE_REFRESH_THREADS: set[RefreshThread] = set()
_THREAD_SHUTDOWN_CONNECTED = False


def _wait_for_refresh_threads() -> None:
    """Keep Qt from destroying task threads while they are running."""
    for thread in list(_ACTIVE_REFRESH_THREADS):
        if thread.isRunning():
            thread.wait()


def _track_refresh_thread(thread: RefreshThread) -> None:
    """Keep a process-level reference until a task refresh has finished."""
    global _THREAD_SHUTDOWN_CONNECTED

    _ACTIVE_REFRESH_THREADS.add(thread)
    thread.finished.connect(
        lambda: _ACTIVE_REFRESH_THREADS.discard(thread)
    )
    app = QtWidgets.QApplication.instance()
    if app is not None and not _THREAD_SHUTDOWN_CONNECTED:
        app.aboutToQuit.connect(_wait_for_refresh_threads)
        _THREAD_SHUTDOWN_CONNECTED = True


class BrowserTasksWidget(QtWidgets.QWidget):
    """Tasks section of the Browser slicer panel."""

    refreshed = QtCore.Signal()
    task_selection_changed = QtCore.Signal(list, list)

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._project_name = ""
        self._folder_ids: list[str] = []
        self._task_id_scope: set[str] | None = None
        self._last_task_items: list[Any] = []
        self._last_task_type_items: list[Any] = []
        self._last_status_items: list[Any] = []
        self._selected_names: set[str] = set()
        self._selected_ids: set[str] = set()
        self._refresh_threads: dict[str, RefreshThread] = {}
        self._current_thread_id: str | None = None
        self._suppress_selection_changed = False

        self._model = QtGui.QStandardItemModel(self)
        self._model.setHorizontalHeaderLabels(["Tasks", ""])

        header = AYContainer(
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Low,
        )
        header.layout().setContentsMargins(6, 5, 6, 5)
        header.add_widget(AYLabel("Tasks", icon="check_circle"))
        header.addStretch(1)

        self._view = AYTreeView(self, variant=AYTreeView.Variants.Low)
        self._view.setModel(self._model)
        self._view.setHeaderHidden(True)
        self._view.setUniformRowHeights(True)
        view_header = self._view.header()
        view_header.setStretchLastSection(False)
        view_header.setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        view_header.setSectionResizeMode(
            1, QtWidgets.QHeaderView.ResizeMode.Fixed
        )
        view_header.setMinimumSectionSize(28)
        view_header.resizeSection(1, 28)
        self._view.setItemDelegateForColumn(
            1,
            CenteredIconDelegate(
                parent=self._view,
                style_model=get_ayon_style().model,
                variant=QTreeViewVariants.Default.value,
            )
        )
        self._view.selectionModel().selectionChanged.connect(
            self._on_selection_changed
        )

        top_separator = AYFrame(variant=AYFrame.Variants.Separator)
        top_separator.setFixedHeight(1)
        header_separator = AYFrame(variant=AYFrame.Variants.Separator)
        header_separator.setFixedHeight(1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(top_separator)
        layout.addWidget(header)
        layout.addWidget(header_separator)
        layout.addWidget(self._view)

    def set_context(
        self,
        project_name: str,
        folder_ids: list[str],
        task_id_scope: set[str] | None = None,
    ) -> None:
        """Load tasks for the selected project and folders.

        Args:
            project_name: Project to fetch tasks from.
            folder_ids: Folder ids whose tasks should be listed.
            task_id_scope: When given, restrict the listed tasks to
                this set of ids (used by the "My Tasks" slicer
                filter). ``None`` shows every task under the folders.
        """
        self._project_name = project_name
        self._folder_ids = list(folder_ids)
        self._task_id_scope = (
            set(task_id_scope) if task_id_scope is not None else None
        )
        if not project_name or not folder_ids:
            self._current_thread_id = None
            self._last_task_items = []
            self._last_task_type_items = []
            self._last_status_items = []
            self._replace_rows([])
            self.refreshed.emit()
            return

        thread_id = hashlib.sha256(
            f"{project_name}|{'|'.join(sorted(folder_ids))}".encode()
        ).hexdigest()
        self._current_thread_id = thread_id
        if thread_id in self._refresh_threads:
            return
        thread = RefreshThread(
            thread_id,
            self._fetch_tasks,
            project_name,
            list(folder_ids),
        )
        self._refresh_threads[thread_id] = thread
        _track_refresh_thread(thread)
        thread.refresh_finished.connect(self._on_refresh_finished)
        thread.start()

    def refresh(self) -> None:
        """Reload tasks for the current context."""
        self.set_context(
            self._project_name, self._folder_ids, self._task_id_scope
        )

    def set_task_id_scope(self, task_id_scope: set[str] | None) -> None:
        """Restrict the listed tasks to *task_id_scope* in place.

        Rebuilds rows from the last fetched result without a new
        server round trip, so toggling the "My Tasks" filter is
        instant rather than re-querying tasks that are already cached
        client-side.

        Args:
            task_id_scope: Task ids to restrict the list to, or
                ``None`` to show every task under the current folders.
        """
        scope = set(task_id_scope) if task_id_scope is not None else None
        if scope == self._task_id_scope:
            return
        self._task_id_scope = scope
        self._replace_rows(
            self._build_rows(
                self._last_task_items,
                self._last_task_type_items,
                self._last_status_items,
            )
        )

    def set_selected_task_names(self, names: list[str]) -> None:
        """Select all rows whose task name is in *names*.

        Deliberately does not report the selection back out.  This is the
        programmatic path - the active filter being re-applied to a
        refreshed list - and which rows exist depends on the folder in
        context, so a task the filter names may simply not be present.
        Emitting from here would narrow the filter to whatever happens to
        be visible and silently drop the rest of it.

        Args:
            names: Task names the filter is currently asking for.
        """
        self._selected_names = set(names)
        self._apply_selection()
        self._selected_ids = self._visible_selected_ids()

    def selected_task_ids(self) -> set[str]:
        """Return the task ids behind the rows currently selected."""
        return set(self._selected_ids)

    def _visible_selected_ids(self) -> set[str]:
        """Collect task ids from every currently selected row."""
        task_ids: set[str] = set()
        for index in self._view.selectionModel().selectedRows(0):
            data = index.data(TASK_DATA_ROLE) or {}
            task_ids.update(data.get("ids") or [])
        return task_ids

    def _apply_selection(self) -> None:
        """Apply the stored task names to the table selection."""
        selection_model = self._view.selectionModel()
        self._suppress_selection_changed = True
        try:
            selection_model.clearSelection()
            first_index = None
            for row in range(self._model.rowCount()):
                index = self._model.index(row, 0)
                data = index.data(TASK_DATA_ROLE) or {}
                if data.get("name") not in self._selected_names:
                    continue
                selection_model.select(
                    QtCore.QItemSelection(
                        index,
                        self._model.index(
                            row, self._model.columnCount() - 1
                        ),
                    ),
                    QtCore.QItemSelectionModel.SelectionFlag.Select,
                )
                if first_index is None:
                    first_index = index
            if first_index is not None:
                # Move the keyboard focus without touching the
                # selection: the view's own setCurrentIndex() selects
                # with ClearAndSelect, which would throw away every row
                # matched above and leave only this one highlighted.
                selection_model.setCurrentIndex(
                    first_index,
                    QtCore.QItemSelectionModel.SelectionFlag.NoUpdate,
                )
        finally:
            self._suppress_selection_changed = False
        self._view.viewport().update()

    def _sync_selected_rows(self) -> None:
        """Emit selected display names and all IDs stored on their rows.

        Only reached from a real selection change in the view; see
        :meth:`set_selected_task_names` for why the programmatic path
        stays quiet.
        """
        names: set[str] = set()
        task_ids: set[str] = set()
        for index in self._view.selectionModel().selectedRows(0):
            data = index.data(TASK_DATA_ROLE) or {}
            name = data.get("name")
            if name:
                names.add(name)
            task_ids.update(data.get("ids") or [])

        if names == self._selected_names and task_ids == self._selected_ids:
            return

        self._selected_names = names
        self._selected_ids = task_ids
        self.task_selection_changed.emit(
            sorted(names),
            sorted(task_ids),
        )

    def _fetch_tasks(
        self,
        project_name: str,
        folder_ids: list[str],
    ) -> tuple[list[Any], list[Any], list[Any]]:
        task_items = self._controller.get_task_items(
            project_name,
            folder_ids,
            sender=TASKS_MODEL_SENDER_NAME,
        )
        task_type_items = self._controller.get_task_type_items(
            project_name,
            sender=TASKS_MODEL_SENDER_NAME,
        )
        status_items = self._controller.get_project_status_items(
            project_name,
            sender=TASKS_MODEL_SENDER_NAME,
        )
        return task_items, task_type_items, status_items

    def _on_refresh_finished(self, thread_id: str) -> None:
        thread = self._refresh_threads.pop(thread_id, None)
        if thread is None:
            return
        if thread_id != self._current_thread_id:
            return

        result = thread.get_result()
        if thread.failed or result is None:
            log.error(
                "Failed to refresh Browser tasks: %s",
                thread.get_exception(),
            )
            self._last_task_items = []
            self._last_task_type_items = []
            self._last_status_items = []
            self._replace_rows([])
            self.refreshed.emit()
            return

        task_items, task_type_items, status_items = result
        self._last_task_items = task_items
        self._last_task_type_items = task_type_items
        self._last_status_items = status_items
        self._replace_rows(
            self._build_rows(task_items, task_type_items, status_items)
        )
        self.refreshed.emit()

    def _build_rows(
        self,
        task_items: list[Any],
        task_type_items: list[Any],
        status_items: list[Any],
    ) -> list[list[QtGui.QStandardItem]]:
        """Build table rows for *task_items*, grouped and sorted.

        Args:
            task_items: Raw task items as returned by the controller.
            task_type_items: Task type items used to resolve icons and
                (when sorting by type) group ordering.
            status_items: Project status items used to resolve the
                status icons.

        Returns:
            Row data ready for :meth:`_replace_rows`. When the "My
            Tasks" scope is active, only matching tasks are included
            and the "No task" placeholder row is omitted, since "no
            task" cannot be a task assigned to anyone.
        """
        if self._task_id_scope is not None:
            task_items = [
                item
                for item in task_items
                if item.task_id in self._task_id_scope
            ]
        type_items_by_name = {
            item.name: item for item in task_type_items
        }
        status_items_by_name = {
            item.name: item for item in status_items
        }
        sort_by_type = (
            self._controller.get_task_sorting_mode(self._project_name)
            == "type"
        )
        items_by_name: dict[str, list[Any]] = collections.defaultdict(list)
        for task_item in task_items:
            items_by_name[task_item.name].append(task_item)
        grouped_items = sorted(
            items_by_name.values(),
            key=lambda items: (
                min(item.task_type_order for item in items)
                if sort_by_type
                else items[0].name.lower(),
                items[0].name.lower(),
            ),
        )
        rows = [
            self._create_task_row(
                items,
                type_items_by_name,
                status_items_by_name,
            )
            for items in grouped_items
        ]
        if self._task_id_scope is None:
            rows.append(self._create_no_task_row())
        return rows

    def _create_task_row(
        self,
        task_items: list[Any],
        type_items_by_name: dict[str, Any],
        status_items_by_name: dict[str, Any],
    ) -> list[QtGui.QStandardItem]:
        task_item = task_items[0]
        task_type_item = type_items_by_name.get(task_item.task_type)
        icon_name = "task_alt"
        icon_color = get_default_entity_icon_color()
        if task_type_item is not None:
            icon_name = task_type_item.icon or icon_name
            icon_color = task_type_item.color or icon_color
        icon = get_qt_icon(
            MaterialSymbolsIcon(icon_name, color=icon_color)
        )
        data = {
            "ids": [item.task_id for item in task_items],
            "name": task_item.name,
        }
        task_types = sorted({
            item.task_type for item in task_items if item.task_type
        })
        label = task_item.name
        if task_types:
            label = f"{label} ({', '.join(task_types)})"
        name_item = QtGui.QStandardItem(icon, label)
        name_item.setData(data, TASK_DATA_ROLE)
        status_item = QtGui.QStandardItem()
        statuses = {item.status for item in task_items}
        status = None
        if len(statuses) == 1:
            status = status_items_by_name.get(statuses.pop())
        if status is not None and status.icon:
            status_item.setIcon(get_qt_icon(
                MaterialSymbolsIcon(status.icon, color=status.color)
            ))
            status_item.setToolTip(status.name)
        for item in (name_item, status_item):
            item.setEditable(False)
        return [name_item, status_item]

    def _create_no_task_row(self) -> list[QtGui.QStandardItem]:
        dim_color = get_ayon_style().model.palette()[
            "--md-sys-color-outline-dark"
        ]
        icon = get_qt_icon(
            MaterialSymbolsIcon("indeterminate_check_box", color=dim_color)
        )
        name_item = QtGui.QStandardItem(icon, "No Task")
        name_item.setData(
            {"ids": [], "name": NO_VALUE},
            TASK_DATA_ROLE,
        )
        font = self._view.font()
        font.setItalic(True)
        name_item.setFont(font)
        name_item.setForeground(QtGui.QColor(dim_color))
        empty_status = QtGui.QStandardItem()
        for item in (name_item, empty_status):
            item.setEditable(False)
        return [name_item, empty_status]

    def _replace_rows(
        self,
        rows: list[list[QtGui.QStandardItem]],
    ) -> None:
        self._suppress_selection_changed = True
        try:
            self._model.removeRows(0, self._model.rowCount())
            for row in rows:
                self._model.appendRow(row)
        finally:
            self._suppress_selection_changed = False
        # The requested names are kept whole rather than trimmed to the
        # rows that happen to exist now: this list follows the folder in
        # context, while the names come from the Task filter, which is
        # the one that decides what is being asked for. A task it names
        # simply has no row here until a folder that owns one is picked.
        self._apply_selection()
        self._selected_ids = self._visible_selected_ids()

    def _on_selection_changed(self) -> None:
        if self._suppress_selection_changed:
            return
        self._sync_selected_rows()
