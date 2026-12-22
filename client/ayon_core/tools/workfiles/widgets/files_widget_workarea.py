import os

from qtpy import QtCore, QtGui

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.style import (
    get_default_entity_icon_color,
    get_disabled_entity_icon_color,
)
from ayon_core.tools.utils.published_versions_popup import (
    PublishedVersionsPopup,
)
from ayon_core.tools.utils.task_in_use_indicator import TaskInUseIndicator
from ayon_core.ui.components import AYContainer, AYMenu, AYTreeView
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.tools.utils import get_qt_icon

from .utils import (
    USERNAME_ROLE,
    PUBLISHED_VERSIONS_ROLE,
    NaturalSortProxyModel,
    WorkfilesDelegate,
    create_avatar_cache,
)
from .actions_widgets import add_actions_to_menu

FILENAME_ROLE = QtCore.Qt.UserRole + 1
FILEPATH_ROLE = QtCore.Qt.UserRole + 2
ROOTLESS_PATH_ROLE = QtCore.Qt.UserRole + 3
AUTHOR_ROLE = QtCore.Qt.UserRole + 4
DATE_MODIFIED_ROLE = QtCore.Qt.UserRole + 5
WORKFILE_ENTITY_ID_ROLE = QtCore.Qt.UserRole + 6


class WorkAreaFilesModel(QtGui.QStandardItemModel):
    """A model for workare workfiles.

    Args:
        controller (AbstractWorkfilesFrontend): The control object.
    """

    refreshed = QtCore.Signal()
    columns = [
        "Name",
        "Author",
        "Date modified",
    ]
    date_modified_col = columns.index("Date modified")

    def __init__(self, controller):
        super(WorkAreaFilesModel, self).__init__()

        self.setColumnCount(len(self.columns))

        for idx, label in enumerate(self.columns):
            self.setHeaderData(idx, QtCore.Qt.Horizontal, label)

        controller.register_event_callback(
            "selection.folder.changed",
            self._on_folder_changed
        )
        controller.register_event_callback(
            "selection.task.changed",
            self._on_task_changed
        )
        controller.register_event_callback(
            "save_as.finished",
            self._on_save_as_finished
        )

        self._file_icon = get_qt_icon(MaterialSymbolsIcon(
            "home_repair_service",
            color=get_default_entity_icon_color(),
        ))
        self._controller = controller
        self._items_by_filename = {}
        self._missing_context_item = None
        self._missing_context_used = False
        self._empty_root_item = None
        self._empty_item_used = False
        self._published_mode = False
        self._selected_folder_id = None
        self._selected_task_name = None
        self._published_versions_refresh_id = 0
        self._context_id = f"workfiles_workarea_model_{id(self)}"

        self._add_missing_context_item()

    def get_index_by_filename(self, filename):
        item = self._items_by_filename.get(filename)
        if item is None:
            return QtCore.QModelIndex()
        return self.indexFromItem(item)

    def refresh(self):
        if not self._published_mode:
            self._fill_items()

    def _get_missing_context_item(self):
        if self._missing_context_item is None:
            message = "Select folder and task"
            item = QtGui.QStandardItem(message)
            icon = get_qt_icon(MaterialSymbolsIcon(
                "folder_open",
                color=get_disabled_entity_icon_color(),
            ))
            item.setData(icon, QtCore.Qt.DecorationRole)
            item.setFlags(QtCore.Qt.NoItemFlags)
            item.setColumnCount(self.columnCount())
            self._missing_context_item = item
        return self._missing_context_item

    def _clear_items(self):
        self._remove_missing_context_item()
        self._remove_empty_item()
        if self._items_by_filename:
            root = self.invisibleRootItem()
            root.removeRows(0, root.rowCount())
            self._items_by_filename = {}

    def _add_missing_context_item(self):
        if self._missing_context_used:
            return
        self._clear_items()
        root_item = self.invisibleRootItem()
        root_item.appendRow(self._get_missing_context_item())
        self._missing_context_used = True

    def _remove_missing_context_item(self):
        if not self._missing_context_used:
            return
        root_item = self.invisibleRootItem()
        root_item.takeRow(self._missing_context_item.row())
        self._missing_context_used = False

    def _get_empty_root_item(self):
        if self._empty_root_item is None:
            message = "Work area is empty"
            item = QtGui.QStandardItem(message)
            icon = get_qt_icon(MaterialSymbolsIcon(
                "home_repair_service",
                color=get_disabled_entity_icon_color(),
            ))
            item.setData(icon, QtCore.Qt.DecorationRole)
            item.setFlags(QtCore.Qt.NoItemFlags)
            item.setColumnCount(self.columnCount())
            self._empty_root_item = item
        return self._empty_root_item

    def _add_empty_item(self):
        if self._empty_item_used:
            return
        self._clear_items()
        root_item = self.invisibleRootItem()
        root_item.appendRow(self._get_empty_root_item())
        self._empty_item_used = True

    def _remove_empty_item(self):
        if not self._empty_item_used:
            return
        root_item = self.invisibleRootItem()
        root_item.takeRow(self._empty_root_item.row())
        self._empty_item_used = False

    def _on_folder_changed(self, event):
        self._selected_folder_id = event["folder_id"]
        if not self._published_mode:
            self._fill_items()

    def _on_task_changed(self, event):
        self._selected_folder_id = event["folder_id"]
        self._selected_task_name = event["task_name"]
        if not self._published_mode:
            self._fill_items()

    def _on_save_as_finished(self, event):
        if event["failed"]:
            return

        if not self._published_mode:
            self._fill_items()

    def _fill_items(self):
        try:
            self._fill_items_impl()
        finally:
            self.refreshed.emit()
        self._refresh_published_versions()

    def _refresh_published_versions(self):
        self._published_versions_refresh_id += 1
        refresh_id = self._published_versions_refresh_id
        task_queue = get_task_queue()
        # Drop pending fetch of previous items
        task_queue.clear_context_tasks(self._context_id)
        folder_id = self._selected_folder_id
        rootless_paths = [
            item.data(ROOTLESS_PATH_ROLE)
            for item in self._items_by_filename.values()
            if item.data(ROOTLESS_PATH_ROLE)
        ]
        if not rootless_paths:
            return
        task_queue.enqueue(AsyncTask(
            name="fetch_workfiles_published_versions",
            function=lambda: self._controller.get_published_version_items(
                folder_id, rootless_paths
            ),
            callback=lambda result: self._on_published_versions_fetched(
                refresh_id, result
            ),
            context_id=self._context_id,
            cancellable=True,
        ))

    def _on_published_versions_fetched(self, refresh_id, result):
        # Items changed meanwhile, or fetching failed
        if (
            refresh_id != self._published_versions_refresh_id
            or result is None
        ):
            return
        for item in self._items_by_filename.values():
            item.setData(
                result.get(item.data(ROOTLESS_PATH_ROLE)),
                PUBLISHED_VERSIONS_ROLE,
            )

    def _fill_items_impl(self):
        folder_id = self._selected_folder_id
        task_name = self._selected_task_name
        if not folder_id or not task_name:
            self._add_missing_context_item()
            return

        file_items = self._controller.get_workarea_file_items(
            folder_id, task_name
        )
        root_item = self.invisibleRootItem()
        if not file_items:
            self._add_empty_item()
            return
        self._remove_empty_item()
        self._remove_missing_context_item()
        user_items_by_name = self._controller.get_user_items_by_name()

        items_to_remove = set(self._items_by_filename.keys())
        new_items = []
        for file_item in file_items:
            filename = os.path.basename(file_item.filepath)
            if filename in self._items_by_filename:
                items_to_remove.discard(filename)
                item = self._items_by_filename[filename]
            else:
                item = QtGui.QStandardItem()
                new_items.append(item)
                item.setColumnCount(self.columnCount())
                item.setData(self._file_icon, QtCore.Qt.DecorationRole)
                item.setData(filename, QtCore.Qt.DisplayRole)
                item.setData(filename, FILENAME_ROLE)

            flags = QtCore.Qt.ItemIsSelectable
            if file_item.available:
                flags |= QtCore.Qt.ItemIsEnabled
            item.setFlags(flags)
            username = file_item.updated_by
            user_label = username
            user_item = user_items_by_name.get(username)
            if user_item is not None and user_item.full_name:
                user_label = user_item.full_name

            item.setData(
                file_item.workfile_entity_id, WORKFILE_ENTITY_ID_ROLE
            )
            item.setData(file_item.filepath, FILEPATH_ROLE)
            if item.data(ROOTLESS_PATH_ROLE) != file_item.rootless_path:
                item.setData(None, PUBLISHED_VERSIONS_ROLE)
            item.setData(file_item.rootless_path, ROOTLESS_PATH_ROLE)
            item.setData(file_item.file_modified, DATE_MODIFIED_ROLE)
            item.setData(user_label, AUTHOR_ROLE)
            item.setData(username, USERNAME_ROLE)

            self._items_by_filename[filename] = item

        if new_items:
            root_item.appendRows(new_items)

        for filename in items_to_remove:
            item = self._items_by_filename.pop(filename)
            root_item.removeRow(item.row())

        if root_item.rowCount() == 0:
            self._add_empty_item()

    def flags(self, index):
        # Use flags of first column for all columns
        if index.column() != 0:
            index = self.index(index.row(), 0, index.parent())
        return super().flags(index)

    def data(self, index, role=None):
        if role is None:
            role = QtCore.Qt.DisplayRole

        # Handle roles for first column
        col = index.column()
        if col == 0:
            return super().data(index, role)

        if role == QtCore.Qt.DecorationRole:
            return None

        if role in (QtCore.Qt.DisplayRole, QtCore.Qt.EditRole):
            if col == 1:
                role = AUTHOR_ROLE
            elif col == 2:
                role = DATE_MODIFIED_ROLE
            else:
                return None
        index = self.index(index.row(), 0, index.parent())

        return super().data(index, role)

    def set_published_mode(self, published_mode):
        if self._published_mode == published_mode:
            return
        self._published_mode = published_mode
        if not published_mode:
            self._fill_items()


class WorkAreaFilesWidget(AYContainer):
    """Workarea files widget.

    Args:
        controller (AbstractWorkfilesFrontend): The control object.
        parent (QtWidgets.QWidget): The parent widget.
    """

    selection_changed = QtCore.Signal()
    open_current_requested = QtCore.Signal()

    def __init__(self, controller, parent):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low,
            layout_margin=0,
            layout_spacing=0,
        )

        view = AYTreeView(self)
        view.setHeaderHidden(False)
        view.setSortingEnabled(True)
        view.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        # Smaller indentation
        view.setIndentation(0)
        view.setSelectionMode(AYTreeView.SelectionMode.SingleSelection)

        model = WorkAreaFilesModel(controller)
        proxy_model = NaturalSortProxyModel()
        proxy_model.setSourceModel(model)
        proxy_model.setDynamicSortFilter(True)

        view.setModel(proxy_model)

        avatar_cache = create_avatar_cache(view)
        work_files_delegate = WorkfilesDelegate(
            avatar_cache,
            parent=view,
            style_model=get_ayon_style().model,
            published_versions_popup=PublishedVersionsPopup(
                avatar_cache, self._get_version_thumbnail_paths, view
            ),
        )
        view.setItemDelegate(work_files_delegate)

        in_use_indicator = TaskInUseIndicator(
            view, USERNAME_ROLE, AUTHOR_ROLE
        )
        work_files_delegate.set_in_use_indicator(in_use_indicator)

        # Default to a wider first filename column it is what we mostly care
        # about and the date modified is relatively small anyway.
        view.setColumnWidth(0, 330)

        self.add_widget(view, stretch=1)

        selection_model = view.selectionModel()
        selection_model.selectionChanged.connect(self._on_selection_change)
        view.double_clicked.connect(self._on_mouse_double_click)
        view.customContextMenuRequested.connect(self._on_context_menu)
        model.refreshed.connect(self._on_model_refresh)
        model.refreshed.connect(self._update_in_use_context)

        controller.register_event_callback(
            "expected_selection_changed",
            self._on_expected_selection_change
        )

        self._view = view
        self._model = model
        self._proxy_model = proxy_model
        self._work_files_delegate = work_files_delegate
        self._in_use_indicator = in_use_indicator
        self._controller = controller

        self._published_mode = False
        self._change_selection_on_refresh = True

    def set_published_mode(self, published_mode):
        """Set the published mode.

        Widget should ignore most of events when in published mode is enabled.

        Args:
            published_mode (bool): The published mode.
        """

        self._model.set_published_mode(published_mode)
        self._published_mode = published_mode

    def set_text_filter(self, text_filter):
        """Set the text filter.

        Args:
            text_filter (str): The text filter.
        """

        self._proxy_model.setFilterFixedString(text_filter)

    def _get_version_thumbnail_paths(self, version_ids):
        return self._controller.get_thumbnail_paths(
            self._controller.get_current_project_name(),
            "version",
            version_ids,
            use_server_fallback=False,
        )

    def _get_selected_info(self):
        selection_model = self._view.selectionModel()
        workfile_entity_id = filename = rootless_path = filepath = None
        for index in selection_model.selectedIndexes():
            filepath = index.data(FILEPATH_ROLE)
            rootless_path = index.data(ROOTLESS_PATH_ROLE)
            filename = index.data(FILENAME_ROLE)
            workfile_entity_id = index.data(WORKFILE_ENTITY_ID_ROLE)

        return {
            "filepath": filepath,
            "rootless_path": rootless_path,
            "filename": filename,
            "workfile_entity_id": workfile_entity_id,
        }

    def get_selected_path(self):
        """Selected filepath.

        Returns:
            Union[str, None]: The selected filepath or None if nothing is
                selected.
        """
        return self._get_selected_info()["filepath"]

    def _on_selection_change(self):
        info = self._get_selected_info()
        self._controller.set_selected_workfile_path(
            info["rootless_path"],
            info["filepath"],
            info["workfile_entity_id"],
        )

    def _on_mouse_double_click(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.open_current_requested.emit()

    def _on_context_menu(self, point):
        index = self._view.indexAt(point)
        # Context menu is related only to the work area if is not
        #   triggered on a workfile
        on_workfile = (
            index.isValid()
            and bool(index.flags() & QtCore.Qt.ItemIsEnabled)
        )

        selection = self._controller.get_workfile_action_selection(
            False, with_workfile=on_workfile
        )
        action_items = self._controller.get_workfile_action_items(selection)
        if not action_items:
            return

        menu = AYMenu(self)
        items_by_action = add_actions_to_menu(menu, action_items)

        # Show the context action menu
        global_point = self._view.mapToGlobal(point)
        action = menu.exec_(global_point)
        action_item = items_by_action.get(action)
        if action_item is not None:
            self._controller.trigger_workfile_action(
                action_item.identifier,
                selection,
                action_item.data,
                {},
            )

    def _on_expected_selection_change(self, event):
        workfile_info = event["workfile"]
        if not workfile_info["current"]:
            return

        self._change_selection_on_refresh = False
        self._model.refresh()
        self._change_selection_on_refresh = True

        workfile_name = workfile_info["name"]
        if (
            workfile_name is not None
            and workfile_name != self._get_selected_info()["filename"]
        ):
            index = self._model.get_index_by_filename(workfile_name)
            if index.isValid():
                proxy_index = self._proxy_model.mapFromSource(index)
                self._view.setCurrentIndex(proxy_index)

        self._controller.expected_workfile_selected(
            event["folder"]["id"], event["task"]["name"], workfile_name
        )

    def _update_in_use_context(self):
        """Request sessions of selected task after workfiles are shown."""
        task_id = None
        if not self._published_mode:
            task_id = self._controller.get_selected_task_id()
        if not task_id:
            self._in_use_indicator.set_context(None)
            return
        self._in_use_indicator.set_context(
            task_id,
            lambda: self._controller.get_tasks_in_use_sessions(
                self._controller.get_current_project_name(), [task_id]
            ).get(task_id, []),
        )

    def _on_model_refresh(self):
        if not self._change_selection_on_refresh:
            return

        # Find the row with latest date modified
        indexes = [
            self._proxy_model.index(idx, 0)
            for idx in range(self._proxy_model.rowCount())
        ]
        filtered_indexes = [
            index
            for index in indexes
            if self._proxy_model.flags(index) & QtCore.Qt.ItemIsEnabled
        ]
        if not filtered_indexes:
            return

        latest_index = max(
            filtered_indexes,
            key=lambda model_index: model_index.data(DATE_MODIFIED_ROLE) or 0
        )

        # Select row of latest modified
        selection_model = self._view.selectionModel()
        selection_model.select(
            latest_index,
            (
                QtCore.QItemSelectionModel.ClearAndSelect
                | QtCore.QItemSelectionModel.Current
                | QtCore.QItemSelectionModel.Rows
            )
        )
