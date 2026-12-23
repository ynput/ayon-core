import os

from qtpy import QtCore, QtGui

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon

from ayon_core.style import (
    get_default_entity_icon_color,
    get_disabled_entity_icon_color,
)
from ayon_core.ui.components import (
    AYContainer,
    AYLabel,
    AYHBoxLayout,
    AYMenu,
    AYTreeView
)
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.tools.utils import get_qt_icon
from ayon_core.tools.utils.view_preferences import ViewPreferences

from .utils import (
    USERNAME_ROLE,
    NaturalSortProxyModel,
    BaseOverlayFrame,
    WorkfilesDelegate,
    create_avatar_cache,
)
from .actions_widgets import add_actions_to_menu

REPRE_ID_ROLE = QtCore.Qt.UserRole + 1
FILEPATH_ROLE = QtCore.Qt.UserRole + 2
AUTHOR_ROLE = QtCore.Qt.UserRole + 3
DATE_MODIFIED_ROLE = QtCore.Qt.UserRole + 4


class PublishedFilesModel(QtGui.QStandardItemModel):
    """A model for displaying files.

    Args:
        controller (AbstractWorkfilesFrontend): The control object.
    """

    columns = [
        "Name",
        "Author",
        "Date modified",
    ]
    date_modified_col = columns.index("Date modified")

    def __init__(self, controller):
        super(PublishedFilesModel, self).__init__()

        self.setColumnCount(len(self.columns))
        for idx, label in enumerate(self.columns):
            self.setHeaderData(idx, QtCore.Qt.Horizontal, label)

        controller.register_event_callback(
            "selection.task.changed",
            self._on_task_changed
        )
        controller.register_event_callback(
            "selection.folder.changed",
            self._on_folder_changed
        )

        self._file_icon = get_qt_icon(MaterialSymbolsIcon(
            "home_repair_service",
            color=get_default_entity_icon_color(),
        ))
        self._controller = controller
        self._items_by_id = {}
        self._missing_context_item = None
        self._missing_context_used = False
        self._empty_root_item = None
        self._empty_item_used = False

        self._published_mode = False
        self._context_select_mode = False

        self._last_folder_id = None
        self._last_task_id = None

        self._add_empty_item()

    def set_published_mode(self, published_mode):
        if self._published_mode == published_mode:
            return
        self._published_mode = published_mode
        if published_mode:
            self._fill_items()
        elif self._context_select_mode:
            self.set_select_context_mode(False)

    def set_select_context_mode(self, select_mode):
        if self._context_select_mode is select_mode:
            return
        self._context_select_mode = select_mode
        if not select_mode and self._published_mode:
            self._fill_items()

    def get_index_by_representation_id(self, representation_id):
        item = self._items_by_id.get(representation_id)
        if item is None:
            return QtCore.QModelIndex()
        return self.indexFromItem(item)

    def refresh(self):
        if self._published_mode:
            self._fill_items()

    def _clear_items(self):
        self._remove_missing_context_item()
        self._remove_empty_item()
        if self._items_by_id:
            root = self.invisibleRootItem()
            root.removeRows(0, root.rowCount())
            self._items_by_id = {}

    def _get_missing_context_item(self):
        if self._missing_context_item is None:
            message = "Select folder"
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
            message = "Didn't find any published workfiles."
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
        self._last_folder_id = event["folder_id"]
        if self._context_select_mode:
            return

        if self._published_mode:
            self._fill_items()

    def _on_task_changed(self, event):
        self._last_folder_id = event["folder_id"]
        self._last_task_id = event["task_id"]
        if self._context_select_mode:
            return

        if self._published_mode:
            self._fill_items()

    def _fill_items(self):
        folder_id = self._last_folder_id
        task_id = self._last_task_id
        if not folder_id:
            self._add_missing_context_item()
            return

        file_items = self._controller.get_published_file_items(
            folder_id, task_id
        )
        root_item = self.invisibleRootItem()
        if not file_items:
            self._add_empty_item()
            return
        self._remove_empty_item()
        self._remove_missing_context_item()

        user_items_by_name = self._controller.get_user_items_by_name()

        items_to_remove = set(self._items_by_id.keys())
        new_items = []
        for file_item in file_items:
            repre_id = file_item.representation_id
            if repre_id in self._items_by_id:
                items_to_remove.discard(repre_id)
                item = self._items_by_id[repre_id]
            else:
                item = QtGui.QStandardItem()
                new_items.append(item)
                item.setColumnCount(self.columnCount())
                item.setData(self._file_icon, QtCore.Qt.DecorationRole)
                item.setData(repre_id, REPRE_ID_ROLE)

            if file_item.available:
                flags = QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
            else:
                flags = QtCore.Qt.NoItemFlags

            username = file_item.author
            user_label = username
            user_item = user_items_by_name.get(username)
            if user_item is not None and user_item.full_name:
                user_label = user_item.full_name

            filename = os.path.basename(file_item.filepath)

            item.setFlags(flags)
            item.setData(filename, QtCore.Qt.DisplayRole)
            item.setData(file_item.filepath, FILEPATH_ROLE)
            item.setData(user_label, AUTHOR_ROLE)
            item.setData(username, USERNAME_ROLE)
            item.setData(file_item.file_modified, DATE_MODIFIED_ROLE)

            self._items_by_id[repre_id] = item

        if new_items:
            root_item.appendRows(new_items)

        for repre_id in items_to_remove:
            item = self._items_by_id.pop(repre_id)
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


class SelectContextOverlay(BaseOverlayFrame):
    """Overlay for files view when user should select context.

    Todos:
        The look of this overlay should be improved, it is "not nice" now.
    """

    def __init__(self, parent):
        super(SelectContextOverlay, self).__init__(parent)

        label_widget = AYLabel(
            "Please choose context on the left.",
            self
        )
        label_widget.setAlignment(QtCore.Qt.AlignCenter)
        label_widget.setObjectName("OverlayFrameLabel")

        layout = AYHBoxLayout(self)
        layout.addWidget(label_widget, 1, QtCore.Qt.AlignCenter)

        label_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)


class PublishedFilesWidget(AYContainer):
    """Published workfiles widget.

    Args:
        controller (AbstractWorkfilesFrontend): The control object.
        parent (QtWidgets.QWidget): The parent widget.
    """

    selection_changed = QtCore.Signal()
    save_as_requested = QtCore.Signal()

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

        model = PublishedFilesModel(controller)
        proxy_model = NaturalSortProxyModel()
        proxy_model.setSourceModel(model)
        proxy_model.setDynamicSortFilter(True)

        view.setModel(proxy_model)

        work_files_delegate = WorkfilesDelegate(
            create_avatar_cache(view),
            parent=view,
            style_model=get_ayon_style().model
        )
        view.setItemDelegate(work_files_delegate)

        # Default to a wider first filename column it is what we mostly care
        # about and the date modified is relatively small anyway.
        view.setColumnWidth(0, 330)
        view_preferences = ViewPreferences(
            view,
            controller,
            "published_files",
            columns={"author": 1, "date_modified": 2},
            # Right click on files shows their actions
            header_only=True,
        )

        select_overlay = SelectContextOverlay(view)
        select_overlay.setVisible(False)

        self.add_widget(view, stretch=1)

        selection_model = view.selectionModel()
        selection_model.selectionChanged.connect(self._on_selection_change)
        view.double_clicked.connect(self._on_mouse_double_click)
        view.customContextMenuRequested.connect(self._on_context_menu)

        controller.register_event_callback(
            "expected_selection_changed",
            self._on_expected_selection_change
        )

        self._view = view
        self._select_overlay = select_overlay
        self._model = model
        self._proxy_model = proxy_model
        self._work_files_delegate = work_files_delegate
        self._view_preferences = view_preferences
        self._controller = controller

    def set_published_mode(self, published_mode):
        self._model.set_published_mode(published_mode)

    def set_select_context_mode(self, select_mode):
        self._model.set_select_context_mode(select_mode)
        self._select_overlay.setVisible(select_mode)

    def set_text_filter(self, text_filter):
        self._proxy_model.setFilterFixedString(text_filter)

    def get_selected_repre_info(self):
        selection_model = self._view.selectionModel()
        representation_id = None
        filepath = None
        for index in selection_model.selectedIndexes():
            representation_id = index.data(REPRE_ID_ROLE)
            filepath = index.data(FILEPATH_ROLE)

        return {
            "representation_id": representation_id,
            "filepath": filepath,
        }

    def get_selected_repre_id(self):
        return self.get_selected_repre_info()["representation_id"]

    def _on_selection_change(self):
        repre_id = self.get_selected_repre_id()
        self._controller.set_selected_representation_id(repre_id)

    def _on_mouse_double_click(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.save_as_requested.emit()

    def _on_context_menu(self, point):
        index = self._view.indexAt(point)
        # Context menu is related only to the area if is not triggered
        #   on a published workfile
        on_workfile = (
            index.isValid()
            and bool(index.flags() & QtCore.Qt.ItemIsEnabled)
        )
        selection = self._controller.get_workfile_action_selection(
            True, with_workfile=on_workfile
        )
        action_items = self._controller.get_workfile_action_items(selection)
        if not action_items:
            return

        menu = AYMenu(self)
        items_by_action = add_actions_to_menu(menu, action_items)
        action = menu.exec_(self._view.mapToGlobal(point))
        action_item = items_by_action.get(action)
        if action_item is not None:
            self._controller.trigger_workfile_action(
                action_item.identifier,
                selection,
                action_item.data,
                {},
            )

    def _on_expected_selection_change(self, event):
        repre_info = event["representation"]
        if not repre_info["current"]:
            return

        self._model.refresh()

        representation_id = repre_info["id"]
        selected_repre_id = self.get_selected_repre_id()
        if (
            representation_id is not None
            and representation_id != selected_repre_id
        ):
            index = self._model.get_index_by_representation_id(
                representation_id)
            if index.isValid():
                proxy_index = self._proxy_model.mapFromSource(index)
                self._view.setCurrentIndex(proxy_index)

        self._controller.expected_representation_selected(
            event["folder"]["id"], event["task"]["name"], representation_id
        )
