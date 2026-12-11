import os
import collections
import uuid
import json
import weakref

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.lib import FileDefItem, MaterialSymbolsIcon
from ayon_core.style import get_objected_colors
from ayon_core.tools.utils import (
    paint_image_with_color,
    get_qt_icon,
    ClickableLabel,
    IconButton,
)
# TODO change imports
from ayon_core.tools.resources import get_image
from ayon_core.tools.utils import PixmapLabel

from ._constants import REVERT_TO_DEFAULT_LABEL

DROP_VALID = "valid"
DROP_INVALID = "invalid"

ITEM_ID_ROLE = QtCore.Qt.UserRole + 1
ITEM_LABEL_ROLE = QtCore.Qt.UserRole + 2
ITEM_ICON_ROLE = QtCore.Qt.UserRole + 3
FILENAMES_ROLE = QtCore.Qt.UserRole + 4
DIRPATH_ROLE = QtCore.Qt.UserRole + 5
IS_DIR_ROLE = QtCore.Qt.UserRole + 6
IS_SEQUENCE_ROLE = QtCore.Qt.UserRole + 7
PREVIEW_ROLE = QtCore.Qt.UserRole + 9


def convert_bytes_to_json(bytes_value):
    if isinstance(bytes_value, QtCore.QByteArray):
        # Raw data are already QByteArray and we don't have to load them
        encoded_data = bytes_value
    else:
        encoded_data = QtCore.QByteArray.fromRawData(bytes_value)
    stream = QtCore.QDataStream(encoded_data, QtCore.QIODevice.ReadOnly)
    text = stream.readQString()
    try:
        return json.loads(text)
    except Exception:
        return None


def convert_data_to_bytes(data):
    bytes_value = QtCore.QByteArray()
    stream = QtCore.QDataStream(bytes_value, QtCore.QIODevice.WriteOnly)
    stream.writeQString(json.dumps(data))
    return bytes_value


class SupportLabel(QtWidgets.QLabel):
    pass


class WarningLabel(QtWidgets.QLabel):
    pass


class InViewButton(IconButton):
    pass


class FilesOverlay(QtWidgets.QFrame):
    """Button shown over bottom of the view on mouse hover.

    Fades in and out when shown or hidden.
    """
    def __init__(self, parent):
        super().__init__(parent)
        opacity_effect = QtWidgets.QGraphicsOpacityEffect(self)
        opacity_effect.setOpacity(0.0)
        self.setGraphicsEffect(opacity_effect)

        anim = QtCore.QPropertyAnimation(opacity_effect, b"opacity", self)
        anim.setDuration(150)
        anim.finished.connect(self._on_anim_finished)

        self.setVisible(False)

        self._opacity_effect = opacity_effect
        self._anim = anim
        self._shown = False

    def set_shown(self, shown):
        if self._shown == shown:
            return
        self._shown = shown
        self._anim.stop()
        self._anim.setStartValue(self._opacity_effect.opacity())
        self._anim.setEndValue(1.0 if shown else 0.0)
        if shown:
            self.setVisible(True)
            self.raise_()
        self._anim.start()

    def _on_anim_finished(self):
        if not self._shown:
            self.setVisible(False)


class DropEmpty(QtWidgets.QWidget):
    _empty_extensions = "Any file"

    browse_requested = QtCore.Signal()

    def __init__(self, single_item, allow_sequences, extensions_label, parent):
        super(DropEmpty, self).__init__(parent)

        drop_label_widget = QtWidgets.QLabel("Drag & Drop here or", self)
        # Row is stacked when it does not fit, don't force minimum width
        drop_label_widget.setMinimumWidth(1)

        browse_btn = QtWidgets.QPushButton("Browse...", self)
        browse_btn.setCursor(QtCore.Qt.PointingHandCursor)

        items_label_widget = SupportLabel(self)
        items_label_widget.setWordWrap(True)
        items_label_widget.setContentsMargins(8, 0, 8, 0)

        drop_layout = QtWidgets.QHBoxLayout()
        drop_layout.setContentsMargins(8, 0, 8, 0)
        drop_layout.setSpacing(6)
        drop_layout.addStretch(1)
        drop_layout.addWidget(drop_label_widget, 0)
        drop_layout.addWidget(browse_btn, 0, QtCore.Qt.AlignCenter)
        drop_layout.addStretch(1)

        # Label without alignment uses the full width, a centered word
        #   wrapped label gets its narrow size hint and wraps too early
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(4)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addSpacing(10)
        layout.addStretch(1)
        layout.addLayout(drop_layout, 0)
        layout.addWidget(items_label_widget, 0)
        layout.addStretch(1)
        layout.addSpacing(10)

        for widget in (
            drop_label_widget,
            items_label_widget,
        ):
            widget.setAlignment(QtCore.Qt.AlignCenter)
            widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        browse_btn.clicked.connect(self.browse_requested)

        if extensions_label and not extensions_label.startswith(" "):
            extensions_label = " " + extensions_label

        self._single_item = single_item
        self._extensions_label = extensions_label
        self._allow_sequences = allow_sequences
        self._allowed_extensions = set()
        self._allow_folders = None

        self._drop_layout = drop_layout
        self._drop_label_widget = drop_label_widget
        self._browse_btn = browse_btn
        self._items_label_widget = items_label_widget

        self.set_allow_folders(False)

    def set_extensions(self, extensions):
        if extensions:
            extensions = {
                ext.lstrip(".")
                for ext in extensions
            }
        if extensions == self._allowed_extensions:
            return
        self._allowed_extensions = extensions

        self._update_items_label()

    def set_allow_folders(self, allowed):
        if self._allow_folders == allowed:
            return

        self._allow_folders = allowed
        self._update_items_label()

    def _update_items_label(self):
        allowed_items = []
        if self._allow_folders:
            allowed_items.append("folder")

        if self._allowed_extensions:
            allowed_items.append("file")
            if self._allow_sequences:
                allowed_items.append("sequence")

        if not self._single_item:
            allowed_items = [item + "s" for item in allowed_items]

        if not allowed_items:
            self._drop_label_widget.setVisible(False)
            self._browse_btn.setVisible(False)
            self._items_label_widget.setText(
                "It is not allowed to add anything here!"
            )
            return

        self._drop_label_widget.setVisible(True)
        self._browse_btn.setVisible(True)
        items_label = "Multiple "
        if self._single_item:
            items_label = "Single "

        if len(allowed_items) == 1:
            extensions_label = allowed_items[0]
        elif len(allowed_items) == 2:
            extensions_label = " or ".join(allowed_items)
        else:
            last_item = allowed_items.pop(-1)
            new_last_item = " or ".join([last_item, allowed_items.pop(-1)])
            allowed_items.append(new_last_item)
            extensions_label = ", ".join(allowed_items)

        allowed_items_label = extensions_label

        items_label += allowed_items_label
        label_tooltip = None
        if self._allowed_extensions:
            items_label += " of {}".format(
                ", ".join(sorted(self._allowed_extensions))
            )

        if self._extensions_label:
            label_tooltip = items_label
            items_label = self._extensions_label

        if self._items_label_widget.text() == items_label:
            return

        self._items_label_widget.setToolTip(label_tooltip)
        self._items_label_widget.setText(items_label)

    def resizeEvent(self, event):
        super(DropEmpty, self).resizeEvent(event)
        self._update_drop_direction()

    def _update_drop_direction(self):
        margins = self._drop_layout.contentsMargins()
        row_width = (
            margins.left()
            + margins.right()
            + self._drop_layout.spacing()
            + self._drop_label_widget.sizeHint().width()
            + self._browse_btn.sizeHint().width()
        )
        direction = QtWidgets.QBoxLayout.LeftToRight
        if self.width() < row_width:
            direction = QtWidgets.QBoxLayout.TopToBottom
        if self._drop_layout.direction() != direction:
            self._drop_layout.setDirection(direction)

    def paintEvent(self, event):
        super(DropEmpty, self).paintEvent(event)

        pen = QtGui.QPen()
        pen.setBrush(QtCore.Qt.darkGray)
        pen.setStyle(QtCore.Qt.DashLine)
        pen.setWidth(1)

        content_margins = self.layout().contentsMargins()
        rect = self.rect()
        left_m = content_margins.left() + pen.width()
        top_m = content_margins.top() + pen.width()
        new_rect = QtCore.QRect(
            left_m,
            top_m,
            (
                rect.width()
                - (left_m + content_margins.right() + pen.width())
            ),
            (
                rect.height()
                - (top_m + content_margins.bottom() + pen.width())
            )
        )

        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(pen)
        painter.drawRect(new_rect)


class FilesModel(QtGui.QStandardItemModel):
    def __init__(self, single_item, allow_sequences):
        super(FilesModel, self).__init__()

        self._id = str(uuid.uuid4())
        self._single_item = single_item
        self._multivalue = False
        self._allow_sequences = allow_sequences

        self._items_by_id = {}
        self._file_items_by_id = {}
        # Items showing what would be added on drop
        self._preview_ids = set()
        self._filenames_by_dirpath = collections.defaultdict(set)
        self._items_by_dirpath = collections.defaultdict(list)

        self.rowsAboutToBeRemoved.connect(self._on_about_to_be_removed)
        self.rowsInserted.connect(self._on_insert)

    @property
    def id(self):
        return self._id

    def _on_about_to_be_removed(self, parent_index, start, end):
        """Make sure that removed items are removed from items mapping.

        Connected with '_on_insert'. When user drag item and drop it to same
        view the item is actually removed and created again but it happens in
        inner calls of Qt.
        """

        for row in range(start, end + 1):
            index = self.index(row, 0, parent_index)
            item_id = index.data(ITEM_ID_ROLE)
            if item_id is not None:
                self._items_by_id.pop(item_id, None)

    def _on_insert(self, parent_index, start, end):
        """Make sure new added items are stored in items mapping.

        Connected to '_on_about_to_be_removed'. Some items are not created
        using '_create_item' but are recreated using Qt. So the item is not in
        mapping and if it would it would not lead to same item pointer.
        """

        for row in range(start, end + 1):
            index = self.index(row, 0, parent_index)
            item_id = index.data(ITEM_ID_ROLE)
            if item_id not in self._items_by_id:
                self._items_by_id[item_id] = self.item(row)

    def set_multivalue(self, multivalue):
        """Disable filtering."""

        if self._multivalue == multivalue:
            return
        self._multivalue = multivalue

    def add_filepaths(self, items):
        if not items:
            return

        if self._multivalue:
            _items = []
            for item in items:
                if isinstance(item, (tuple, list, set)):
                    _items.extend(item)
                else:
                    _items.append(item)
            items = _items

        file_items = FileDefItem.from_value(items, self._allow_sequences)
        if not file_items:
            return

        if not self._multivalue and self._single_item:
            file_items = [file_items[0]]
            current_ids = list(self._file_items_by_id.keys())
            if current_ids:
                self.remove_item_by_ids(current_ids)

        new_model_items = []
        for file_item in file_items:
            item_id, model_item = self._create_item(file_item)
            new_model_items.append(model_item)
            self._file_items_by_id[item_id] = file_item
            self._items_by_id[item_id] = model_item

        if new_model_items:
            roow_item = self.invisibleRootItem()
            roow_item.appendRows(new_model_items)

    def set_preview_items(self, file_items):
        """Show items which would be added on drop.

        Preview items are not part of value.
        """
        self.clear_preview_items()
        new_model_items = []
        for file_item in file_items:
            item_id, model_item = self._create_item(file_item)
            model_item.setData(True, PREVIEW_ROLE)
            model_item.setDragEnabled(False)
            model_item.setSelectable(False)
            self._preview_ids.add(item_id)
            self._items_by_id[item_id] = model_item
            new_model_items.append(model_item)

        if new_model_items:
            self.invisibleRootItem().appendRows(new_model_items)

    def get_item_ids(self):
        """Ids of items in value, without preview items."""
        return set(self._file_items_by_id.keys())

    def clear_preview_items(self):
        preview_ids, self._preview_ids = self._preview_ids, set()
        for item_id in preview_ids:
            item = self._items_by_id.pop(item_id, None)
            if item is not None:
                self.removeRows(item.row(), 1)

    def remove_item_by_ids(self, item_ids):
        if not item_ids:
            return

        items = []
        for item_id in set(item_ids):
            if item_id not in self._items_by_id:
                continue
            item = self._items_by_id.pop(item_id)
            self._file_items_by_id.pop(item_id)
            items.append(item)

        if items:
            for item in items:
                self.removeRows(item.row(), 1)

    def get_file_item_by_id(self, item_id):
        return self._file_items_by_id.get(item_id)

    def _create_item(self, file_item):
        if file_item.is_dir:
            icon_pixmap = paint_image_with_color(
                get_image(filename="folder.png"), QtCore.Qt.white
            )
        else:
            icon_pixmap = paint_image_with_color(
                get_image(filename="file.png"), QtCore.Qt.white
            )

        item = QtGui.QStandardItem()
        item_id = str(uuid.uuid4())
        item.setData(item_id, ITEM_ID_ROLE)
        item.setData(file_item.label or "< empty >", ITEM_LABEL_ROLE)
        item.setData(file_item.filenames, FILENAMES_ROLE)
        item.setData(file_item.directory, DIRPATH_ROLE)
        item.setData(icon_pixmap, ITEM_ICON_ROLE)
        item.setData(file_item.is_dir, IS_DIR_ROLE)
        item.setData(file_item.is_sequence, IS_SEQUENCE_ROLE)

        return item_id, item

    def mimeData(self, indexes):
        item_ids = [
            index.data(ITEM_ID_ROLE)
            for index in indexes
        ]

        item_ids_data = convert_data_to_bytes(item_ids)
        mime_data = super(FilesModel, self).mimeData(indexes)
        mime_data.setData("files_widget/internal_move", item_ids_data)

        file_items = []
        file_item_ids = []
        for item_id in item_ids:
            file_item = self.get_file_item_by_id(item_id)
            if file_item:
                file_items.append(file_item.to_dict())
                file_item_ids.append(item_id)

        full_item_data = convert_data_to_bytes({
            "items": file_items,
            "item_ids": file_item_ids,
            "id": self._id
        })
        mime_data.setData("files_widget/full_data", full_item_data)
        return mime_data

    def dropMimeData(self, mime_data, action, row, col, index):
        item_ids = convert_bytes_to_json(
            mime_data.data("files_widget/internal_move")
        )
        if item_ids is None:
            return False

        # Find matching item after which will be items moved
        #   - store item before moved items are removed
        root = self.invisibleRootItem()
        if row >= 0:
            src_item = self.item(row)
        else:
            src_item_id = index.data(ITEM_ID_ROLE)
            src_item = self._items_by_id.get(src_item_id)

        src_row = None
        if src_item:
            src_row = src_item.row()

        # Take out items that should be moved
        items = []
        for item_id in item_ids:
            item = self._items_by_id.get(item_id)
            if item:
                # Target row moves up for each taken item above it
                if src_row is not None and item.row() < src_row:
                    src_row -= 1
                self.takeRow(item.row())
                items.append(item)

        # Skip if there are not items that can be moved
        if not items:
            return False

        # Calculate row where items should be inserted
        row_count = root.rowCount()
        if src_row is None:
            src_row = row_count

        if src_row > row_count:
            src_row = row_count

        # Each item as a row, 'insertRow' would add them as columns of one
        #   row and only first would be visible
        root.insertRows(src_row, items)
        return True


class FilesProxyModel(QtCore.QSortFilterProxyModel):
    def __init__(self, *args, **kwargs):
        super(FilesProxyModel, self).__init__(*args, **kwargs)
        self._allow_folders = False
        self._allowed_extensions = None
        self._multivalue = False
        self._hidden_item_ids = set()

    def set_multivalue(self, multivalue):
        """Disable filtering."""

        if self._multivalue == multivalue:
            return
        self._multivalue = multivalue
        self.invalidateFilter()

    def get_hidden_item_ids(self):
        return set(self._hidden_item_ids)

    def set_hidden_item_ids(self, item_ids):
        """Hide items which would be moved out or replaced on drop."""
        item_ids = set(item_ids)
        if item_ids == self._hidden_item_ids:
            return
        self._hidden_item_ids = item_ids
        self.invalidateFilter()

    def set_allow_folders(self, allow=None):
        if allow is None:
            allow = not self._allow_folders

        if allow == self._allow_folders:
            return
        self._allow_folders = allow
        self.invalidateFilter()

    def set_allowed_extensions(self, extensions=None):
        if extensions is not None:
            _extensions = set()
            for ext in set(extensions):
                if not ext.startswith("."):
                    ext = ".{}".format(ext)
                _extensions.add(ext.lower())
            extensions = _extensions

        if self._allowed_extensions != extensions:
            self._allowed_extensions = extensions
            self.invalidateFilter()

    def get_allow_folders(self):
        return self._allow_folders

    def get_allowed_extensions(self):
        return set(self._allowed_extensions or [])

    def _is_allowed_file(self, filename):
        return filename.lower().endswith(
            tuple(self._allowed_extensions or ())
        )

    def are_valid_files(self, filepaths):
        for filepath in filepaths:
            if os.path.isfile(filepath):
                if self._is_allowed_file(filepath):
                    return True

            elif self._allow_folders:
                return True
        return False

    def filter_valid_files(self, filepaths):
        filtered_paths = []
        for filepath in filepaths:
            if os.path.isfile(filepath):
                if self._is_allowed_file(filepath):
                    filtered_paths.append(filepath)

            elif self._allow_folders:
                filtered_paths.append(filepath)
        return filtered_paths

    def filterAcceptsRow(self, row, parent_index):
        # Skip filtering if multivalue is set
        if self._multivalue:
            return True

        model = self.sourceModel()
        index = model.index(row, self.filterKeyColumn(), parent_index)
        if index.data(ITEM_ID_ROLE) in self._hidden_item_ids:
            return False

        # First check if item is folder and if folders are enabled
        if index.data(IS_DIR_ROLE):
            if not self._allow_folders:
                return False
            return True

        filenames = index.data(FILENAMES_ROLE)
        return bool(filenames) and self._is_allowed_file(filenames[0])

    def lessThan(self, left, right):
        left_comparison = left.data(DIRPATH_ROLE)
        right_comparison = right.data(DIRPATH_ROLE)
        if left_comparison == right_comparison:
            left_comparison = left.data(ITEM_LABEL_ROLE)
            right_comparison = right.data(ITEM_LABEL_ROLE)

        if sorted((left_comparison, right_comparison))[0] == left_comparison:
            return True
        return False


class ItemWidget(QtWidgets.QWidget):
    context_menu_requested = QtCore.Signal(QtCore.QPoint)

    def __init__(
        self,
        item_id,
        label,
        pixmap_icon,
        is_sequence,
        multivalue,
        details=None,
        tooltip=None,
        parent=None,
    ):
        self._item_id = item_id

        super(ItemWidget, self).__init__(parent)

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        if tooltip:
            self.setToolTip(tooltip)

        icon_widget = PixmapLabel(pixmap_icon, self)
        label_widget = QtWidgets.QLabel(label, self)
        details_widget = SupportLabel(details or "", self)
        details_widget.setVisible(bool(details))

        label_size_hint = label_widget.sizeHint()
        height = label_size_hint.height()
        actions_menu_icon = get_qt_icon(
            MaterialSymbolsIcon("more_horiz", color="#ffffff")
        )

        split_btn = ClickableLabel(self)
        split_btn.setFixedSize(height, height)
        split_btn.setPixmap(actions_menu_icon.pixmap(height, height))
        split_btn.setToolTip("Sequence actions")
        if multivalue:
            split_btn.setVisible(False)
        else:
            split_btn.setVisible(is_sequence)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.addWidget(icon_widget, 0)
        layout.addWidget(label_widget, 1)
        layout.addWidget(details_widget, 0)
        layout.addWidget(split_btn, 0)

        split_btn.clicked.connect(self._on_actions_clicked)

        self._icon_widget = icon_widget
        self._label_widget = label_widget
        self._split_btn = split_btn
        self._actions_menu_icon = actions_menu_icon
        self._last_scaled_pix_height = None

    def _update_btn_size(self):
        label_size_hint = self._label_widget.sizeHint()
        height = label_size_hint.height()
        if height == self._last_scaled_pix_height:
            return
        self._last_scaled_pix_height = height
        self._split_btn.setFixedSize(height, height)
        self._split_btn.setPixmap(
            self._actions_menu_icon.pixmap(height, height)
        )

    def showEvent(self, event):
        super(ItemWidget, self).showEvent(event)
        self._update_btn_size()

    def resizeEvent(self, event):
        super(ItemWidget, self).resizeEvent(event)
        self._update_btn_size()

    def _on_actions_clicked(self):
        pos = self._split_btn.rect().bottomLeft()
        point = self._split_btn.mapToGlobal(pos)
        self.context_menu_requested.emit(point)


class FilesView(QtWidgets.QListView):
    """View showing instances and their groups."""

    remove_requested = QtCore.Signal()
    context_menu_requested = QtCore.Signal(QtCore.QPoint, bool)

    max_visible_rows = 4

    def __init__(self, *args, **kwargs):
        super(FilesView, self).__init__(*args, **kwargs)

        # Used in callbacks which may be triggered from setters
        self._bottom_space = 0

        self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(
            QtWidgets.QAbstractItemView.ExtendedSelection
        )
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollPerPixel
        )
        self.verticalScrollBar().rangeChanged.connect(
            self._on_scroll_range_change
        )

        self.customContextMenuRequested.connect(self._on_context_menu_request)

    def sizeHint(self):
        """Grow with items up to 'max_visible_rows', then scroll."""
        size = super().sizeHint()
        model = self.model()
        rows = 0
        if model is not None:
            rows = min(model.rowCount(), self.max_visible_rows)
        height = 2 * self.frameWidth() + self._bottom_space
        for row in range(rows):
            height += self.sizeHintForRow(row)
        return QtCore.QSize(size.width(), height)

    def hasHeightForWidth(self):
        # Stacked layout with the drop widget, which has word wrapped
        #   label, sizes by height for width of its widgets
        return True

    def heightForWidth(self, width):
        return self.sizeHint().height()

    def set_bottom_space(self, space):
        """Extra scroll space so buttons over viewport don't cover items."""
        if self._bottom_space == space:
            return
        self._bottom_space = space
        self.updateGeometries()

    def _on_scroll_range_change(self, minimum, maximum):
        # Scroll range is set from multiple places in Qt, extend it
        #   whenever it changes
        if not self._bottom_space or self.model() is None:
            return
        if self.model().rowCount() == 0:
            return
        expected = max(0, (
            self.contentsSize().height()
            + self._bottom_space
            - self.viewport().height()
        ))
        if maximum < expected:
            self.verticalScrollBar().setRange(minimum, expected)

    def startDrag(self, supported_actions):
        """Start drag with pixmap of item widgets.

        Default drag pixmap is painted by delegate which does not paint
        anything for items, content is shown by index widgets.

        Items dropped to other files widget are removed by that widget,
        items moved in this view are moved by model.
        """
        # Keep order of items in view, selected indexes are in order of
        #   selection
        indexes = sorted(
            (
                index
                for index in self.selectedIndexes()
                if index.flags() & QtCore.Qt.ItemIsDragEnabled
            ),
            key=lambda index: index.row()
        )
        if not indexes:
            return
        mime_data = self.model().mimeData(indexes)
        if mime_data is None:
            return

        drag = QtGui.QDrag(self)
        drag.setMimeData(mime_data)
        pixmap = self._create_drag_pixmap(indexes)
        if pixmap is not None:
            drag.setPixmap(pixmap)
            # Cursor at start of first row
            drag.setHotSpot(QtCore.QPoint(
                min(20, pixmap.width() // 2), min(12, pixmap.height() // 2)
            ))
        drag.exec_(
            QtCore.Qt.MoveAction | QtCore.Qt.CopyAction,
            QtCore.Qt.MoveAction
        )

    def _create_drag_pixmap(self, indexes):
        max_rows = 5
        pixmaps = []
        for index in indexes[:max_rows]:
            widget = self.indexWidget(index)
            if widget is not None:
                pixmaps.append(widget.grab())
        if not pixmaps:
            return None

        more_count = len(indexes) - len(pixmaps)
        more_text = ""
        if more_count > 0:
            more_text = "+{} more".format(more_count)

        sizes = []
        for pix in pixmaps:
            pix_ratio = pix.devicePixelRatio() or 1.0
            sizes.append((
                int(pix.width() / pix_ratio), int(pix.height() / pix_ratio)
            ))
        metrics = self.fontMetrics()
        more_height = metrics.height() + 6 if more_text else 0
        width = max(size[0] for size in sizes)
        height = sum(size[1] for size in sizes) + more_height

        ratio = self.devicePixelRatioF()
        output = QtGui.QPixmap(int(width * ratio), int(height * ratio))
        output.setDevicePixelRatio(ratio)
        output.fill(QtCore.Qt.transparent)

        bg_color = get_objected_colors("bg-view").get_qcolor()
        border_color = get_objected_colors(
            "bg-view-selection-hover"
        ).get_qcolor()
        painter = QtGui.QPainter(output)
        painter.setOpacity(0.9)
        painter.fillRect(QtCore.QRect(0, 0, width, height), bg_color)
        pos_y = 0
        for pix, size in zip(pixmaps, sizes):
            painter.drawPixmap(QtCore.QPoint(0, pos_y), pix)
            pos_y += size[1]
        if more_text:
            painter.setFont(self.font())
            painter.setPen(
                get_objected_colors("font-disabled").get_qcolor()
            )
            painter.drawText(
                QtCore.QRect(0, pos_y, width, more_height),
                QtCore.Qt.AlignCenter,
                more_text
            )
        painter.setOpacity(1.0)
        painter.setPen(border_color)
        painter.drawRect(QtCore.QRect(0, 0, width - 1, height - 1))
        painter.end()
        return output

    def has_selected_item_ids(self):
        """Is any index selected."""
        for index in self.selectionModel().selectedIndexes():
            instance_id = index.data(ITEM_ID_ROLE)
            if instance_id is not None:
                return True
        return False

    def get_selected_item_ids(self):
        """Ids of selected instances."""

        selected_item_ids = set()
        for index in self.selectionModel().selectedIndexes():
            instance_id = index.data(ITEM_ID_ROLE)
            if instance_id is not None:
                selected_item_ids.add(instance_id)
        return selected_item_ids

    def has_selected_sequence(self):
        for index in self.selectionModel().selectedIndexes():
            if index.data(IS_SEQUENCE_ROLE):
                return True
        return False

    def event(self, event):
        if event.type() == QtCore.QEvent.KeyPress:
            if (
                event.key() == QtCore.Qt.Key_Delete
                and self.has_selected_item_ids()
            ):
                self.remove_requested.emit()
                return True

        return super(FilesView, self).event(event)

    def _on_context_menu_request(self, pos):
        index = self.indexAt(pos)
        point = self.viewport().mapToGlobal(pos)
        self.context_menu_requested.emit(point, index.isValid())


class FilesWidget(QtWidgets.QFrame):
    value_changed = QtCore.Signal()
    revert_requested = QtCore.Signal()

    # Widgets by model id, used to remove items moved to other widget
    _widgets_by_model_id = weakref.WeakValueDictionary()

    def __init__(self, single_item, allow_sequences, extensions_label, parent):
        super().__init__(parent)
        self.setAcceptDrops(True)

        wrapper_widget = QtWidgets.QWidget(self)

        empty_widget = DropEmpty(
            single_item, allow_sequences, extensions_label, wrapper_widget
        )

        files_model = FilesModel(single_item, allow_sequences)
        self._widgets_by_model_id[files_model.id] = self
        files_proxy_model = FilesProxyModel()
        files_proxy_model.setSourceModel(files_model)
        files_view = FilesView(wrapper_widget)
        files_view.setModel(files_proxy_model)

        wrapper_layout = QtWidgets.QStackedLayout(wrapper_widget)
        wrapper_layout.setContentsMargins(0, 0, 0, 0)
        wrapper_layout.setStackingMode(QtWidgets.QStackedLayout.StackAll)
        wrapper_layout.addWidget(empty_widget)
        wrapper_layout.addWidget(files_view)
        wrapper_layout.setCurrentWidget(empty_widget)

        # Buttons over bottom corners of the view, visible on hover
        browse_overlay = FilesOverlay(wrapper_widget)
        browse_btn = InViewButton(browse_overlay)
        remove_overlay = FilesOverlay(wrapper_widget)
        remove_btn = InViewButton(remove_overlay)
        remove_btn.setToolTip("Remove selected")
        remove_btn.setEnabled(False)
        if single_item:
            browse_icon_name = "swap_horiz"
            browse_btn.setToolTip("Replace...")
        else:
            browse_icon_name = "add"
            browse_btn.setToolTip("Add...")
        browse_btn.setIcon(get_qt_icon(
            MaterialSymbolsIcon(browse_icon_name, color="#ffffff")
        ))
        # Icons from 'get_qt_icon' are cached, combine them to new icon
        remove_icon = QtGui.QIcon()
        for color, mode in (
            ("#ffffff", QtGui.QIcon.Normal),
            ("#808080", QtGui.QIcon.Disabled),
        ):
            icon = get_qt_icon(MaterialSymbolsIcon("delete", color=color))
            remove_icon.addPixmap(icon.pixmap(64, 64), mode)
        remove_btn.setIcon(remove_icon)

        for overlay, btn in (
            (browse_overlay, browse_btn),
            (remove_overlay, remove_btn),
        ):
            overlay_layout = QtWidgets.QHBoxLayout(overlay)
            overlay_layout.setSpacing(6)
            overlay_layout.setContentsMargins(2, 2, 2, 2)
            overlay_layout.addWidget(btn, 0)

        # Feedback about dropped items, shown for a while
        message_label = WarningLabel(wrapper_widget)
        message_label.setAlignment(QtCore.Qt.AlignCenter)
        message_label.setVisible(False)

        message_timer = QtCore.QTimer(self)
        message_timer.setSingleShot(True)
        message_timer.setInterval(6000)

        main_layout = QtWidgets.QVBoxLayout(self)
        # Leave space for drop hover border
        main_layout.setContentsMargins(2, 2, 2, 2)
        main_layout.setSpacing(0)
        main_layout.addWidget(wrapper_widget, 1)

        # Handle drops from outside of the view directly, the view is in
        #   'InternalMove' mode and ignores them. Some hosts (e.g. Houdini)
        #   don't propagate ignored drag events to parent widgets.
        files_view.viewport().installEventFilter(self)

        files_proxy_model.rowsInserted.connect(self._on_rows_inserted)
        files_proxy_model.rowsRemoved.connect(self._on_rows_removed)
        files_view.remove_requested.connect(self._on_remove_requested)
        files_view.selectionModel().selectionChanged.connect(
            self._on_selection_changed
        )
        files_view.context_menu_requested.connect(
            self._on_context_menu_requested
        )
        empty_widget.browse_requested.connect(self._on_browse_requested)
        browse_btn.clicked.connect(self._on_browse_requested)
        remove_btn.clicked.connect(self._on_remove_requested)
        message_timer.timeout.connect(self._on_message_timer)

        self._in_set_value = False
        self._single_item = single_item
        self._allow_sequences = allow_sequences
        self._multivalue = False
        # None, DROP_VALID or DROP_INVALID
        self._drop_state = None
        self._drop_colors = {}
        # Rows shown or hidden to preview drop
        self._in_drop_preview = False
        self._drop_preview_key = None
        self._drop_preview = None
        self._applied_drop_preview = None
        # Item ids hidden because dropped item would replace them
        self._replaced_hidden_ids = set()
        # Item ids hidden because other widget previews to move them
        self._moved_out_ids_by_target = {}
        drop_preview_clear_timer = QtCore.QTimer(self)
        drop_preview_clear_timer.setSingleShot(True)
        drop_preview_clear_timer.setInterval(0)
        drop_preview_clear_timer.timeout.connect(self._clear_drop_preview)
        self._drop_preview_clear_timer = drop_preview_clear_timer
        self._mouse_hover = False
        self._message = ""

        self._browse_overlay = browse_overlay
        self._remove_overlay = remove_overlay
        self._remove_btn = remove_btn
        self._message_label = message_label
        self._message_timer = message_timer

        self._empty_widget = empty_widget
        self._files_model = files_model
        self._files_proxy_model = files_proxy_model
        self._files_view = files_view

        self._widgets_by_id = {}

        self._wrapper_widget = wrapper_widget
        self._wrapper_layout = wrapper_layout

        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)

    def eventFilter(self, obj, event):
        if obj is self._files_view.viewport():
            if event.type() == QtCore.QEvent.Resize:
                self._update_overlay_geometry()
            elif event.type() == QtCore.QEvent.DragLeave:
                # Let the view handle it too
                self._on_drag_leave()

        if (
            obj is self._files_view.viewport()
            and event.type() in (
                QtCore.QEvent.DragEnter,
                QtCore.QEvent.DragMove,
                QtCore.QEvent.Drop,
            )
            # Internal move is handled by the view
            and event.source() is not self._files_view
        ):
            event_type = event.type()
            if event_type == QtCore.QEvent.DragEnter:
                self.dragEnterEvent(event)
            elif event_type == QtCore.QEvent.DragMove:
                self.dragMoveEvent(event)
            else:
                self.dropEvent(event)
                # Accept to stop propagation to this widget again, copy
                #   action makes sure the source does not remove the items
                if not event.isAccepted():
                    event.setDropAction(QtCore.Qt.CopyAction)
                    event.accept()
            return True
        return super().eventFilter(obj, event)

    def _set_multivalue(self, multivalue):
        if self._multivalue is multivalue:
            return
        self._multivalue = multivalue
        self._files_model.set_multivalue(multivalue)
        self._files_proxy_model.set_multivalue(multivalue)
        self._wrapper_widget.setEnabled(not multivalue)
        self._update_visibility()

    def set_value(self, value, multivalue):
        self._in_set_value = True

        widget_ids = set(self._widgets_by_id.keys())
        self._remove_item_by_ids(widget_ids)

        self._set_multivalue(multivalue)

        self._add_filepaths(value)

        self._in_set_value = False

    def current_value(self):
        model = self._files_proxy_model
        item_ids = set()
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            item_ids.add(index.data(ITEM_ID_ROLE))
        # Items hidden by drop preview are still part of value
        item_ids |= model.get_hidden_item_ids()

        file_items = []
        for item_id in item_ids:
            file_item = self._files_model.get_file_item_by_id(item_id)
            if file_item is not None:
                file_items.append(file_item.to_dict())

        if not self._single_item:
            return file_items
        if file_items:
            return file_items[0]

        empty_item = FileDefItem.create_empty_item()
        return empty_item.to_dict()

    def set_filters(self, folders_allowed, exts_filter):
        self._files_proxy_model.set_allow_folders(folders_allowed)
        self._files_proxy_model.set_allowed_extensions(exts_filter)
        self._empty_widget.set_extensions(exts_filter)
        self._empty_widget.set_allow_folders(folders_allowed)

    def _on_rows_inserted(self, parent_index, start_row, end_row):
        for row in range(start_row, end_row + 1):
            index = self._files_proxy_model.index(row, 0, parent_index)
            item_id = index.data(ITEM_ID_ROLE)
            if item_id in self._widgets_by_id:
                continue
            label = index.data(ITEM_LABEL_ROLE)
            pixmap_icon = index.data(ITEM_ICON_ROLE)
            is_sequence = index.data(IS_SEQUENCE_ROLE)
            filenames = index.data(FILENAMES_ROLE) or []
            directory = index.data(DIRPATH_ROLE) or ""

            details = None
            if is_sequence:
                details = "{} frames".format(len(filenames))
            tooltip = os.path.join(directory, label) if label else None

            widget = ItemWidget(
                item_id,
                label,
                pixmap_icon,
                is_sequence,
                self._multivalue,
                details=details,
                tooltip=tooltip,
            )
            if index.data(PREVIEW_ROLE):
                opacity_effect = QtWidgets.QGraphicsOpacityEffect(widget)
                opacity_effect.setOpacity(0.5)
                widget.setGraphicsEffect(opacity_effect)
            widget.context_menu_requested.connect(
                self._on_item_context_menu_request
            )
            self._files_view.setIndexWidget(index, widget)
            self._files_proxy_model.setData(
                index, widget.sizeHint(), QtCore.Qt.SizeHintRole
            )
            self._widgets_by_id[item_id] = widget

        if not self._in_set_value and not self._in_drop_preview:
            self.value_changed.emit()

        self._update_visibility()

    def _on_rows_removed(self, parent_index, start_row, end_row):
        available_item_ids = set()
        for row in range(self._files_proxy_model.rowCount()):
            index = self._files_proxy_model.index(row, 0)
            item_id = index.data(ITEM_ID_ROLE)
            available_item_ids.add(item_id)

        widget_ids = set(self._widgets_by_id.keys())
        for item_id in available_item_ids:
            if item_id in widget_ids:
                widget_ids.remove(item_id)

        for item_id in widget_ids:
            widget = self._widgets_by_id.pop(item_id)
            widget.setVisible(False)
            widget.deleteLater()

        if not self._in_set_value and not self._in_drop_preview:
            self.value_changed.emit()
        self._update_visibility()

    def _on_split_request(self):
        if self._multivalue:
            return

        item_ids = self._files_view.get_selected_item_ids()
        if not item_ids:
            return

        for item_id in item_ids:
            file_item = self._files_model.get_file_item_by_id(item_id)
            if not file_item:
                return

            new_items = file_item.split_sequence()
            self._add_filepaths(new_items)
        self._remove_item_by_ids(item_ids)

    def _on_merge_request(self):
        if self._multivalue:
            return

        merged_item_ids, all_paths = self._get_selected_paths()
        if not merged_item_ids:
            return
        self._remove_item_by_ids(merged_item_ids)
        new_items = FileDefItem.from_value(list(all_paths), True)
        self._add_filepaths(new_items)

    def _get_selected_paths(self):
        item_ids = set()
        all_paths = set()
        for item_id in self._files_view.get_selected_item_ids():
            file_item = self._files_model.get_file_item_by_id(item_id)
            if file_item is None:
                continue
            item_ids.add(item_id)
            all_paths |= {
                os.path.join(file_item.directory, filename)
                for filename in file_item.filenames
            }
        return item_ids, all_paths

    def _can_merge_selected(self):
        """Selected items would be merged to less items."""
        if not self._allow_sequences:
            return False
        item_ids, all_paths = self._get_selected_paths()
        if len(item_ids) < 2:
            return False
        new_items = FileDefItem.from_value(list(all_paths), True)
        return len(new_items) < len(item_ids)

    def _on_remove_requested(self):
        if self._multivalue:
            return

        items_to_delete = self._files_view.get_selected_item_ids()
        if items_to_delete:
            self._remove_item_by_ids(items_to_delete)

    def _on_selection_changed(self):
        self._remove_btn.setEnabled(self._files_view.has_selected_item_ids())

    def _on_browse_requested(self):
        if self._multivalue:
            return

        proxy_model = self._files_proxy_model
        extensions = proxy_model.get_allowed_extensions()
        if not extensions:
            if not proxy_model.get_allow_folders():
                return
            dirpath = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Select folder"
            )
            if dirpath:
                self._add_user_filepaths([dirpath])
            return

        ext_filter = "Allowed files ({})".format(
            " ".join("*{}".format(ext) for ext in sorted(extensions))
        )
        # Allow selection of multiple files for sequences
        if self._single_item and not self._allow_sequences:
            filepath, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Select file", "", ext_filter
            )
            filepaths = [filepath] if filepath else []
        else:
            filepaths, _ = QtWidgets.QFileDialog.getOpenFileNames(
                self, "Select files", "", ext_filter
            )
        self._add_user_filepaths(filepaths)

    def _add_user_filepaths(self, filepaths):
        """Add paths picked by user and tell them what was not used."""
        if not filepaths:
            return

        valid_paths = self._files_proxy_model.filter_valid_files(filepaths)
        messages = []
        skipped_count = len(filepaths) - len(valid_paths)
        if skipped_count:
            messages.append(
                "{} item{} skipped, not allowed here".format(
                    skipped_count, "s" if skipped_count > 1 else ""
                )
            )

        if valid_paths and self._single_item:
            file_items = FileDefItem.from_value(
                valid_paths, self._allow_sequences
            )
            if len(file_items) > 1:
                messages.append(
                    "Only one item allowed, used '{}'".format(
                        file_items[0].label
                    )
                )

        if valid_paths:
            self._add_filepaths(valid_paths)
        self._show_message(". ".join(messages))

    def _show_message(self, message):
        self._message = message
        self._message_label.setText(message)
        self._message_label.setToolTip(message)
        self._message_label.setVisible(bool(message))
        if message:
            self._message_timer.start()
        self._update_overlay_geometry()

    def _on_message_timer(self):
        self._show_message("")

    def showEvent(self, event):
        super().showEvent(event)
        self._update_overlay_geometry()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._mouse_hover = True
        self._update_overlay_visibility()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._mouse_hover = False
        self._update_overlay_visibility()

    def _update_overlay_visibility(self):
        visible = (
            self._mouse_hover
            and not self._multivalue
            and self._files_proxy_model.rowCount() > 0
        )
        for overlay in (self._browse_overlay, self._remove_overlay):
            overlay.set_shown(visible)
        # Size hint of hidden buttons may not match the size when shown
        #   (stylesheet is applied on show), place them once visible
        if visible:
            self._update_overlay_geometry()

    def _update_overlay_geometry(self):
        """Place buttons and message over bottom of view viewport."""
        viewport = self._files_view.viewport()
        rect = QtCore.QRect(
            viewport.mapTo(self._wrapper_widget, QtCore.QPoint(0, 0)),
            viewport.size()
        )
        margin = 3
        browse_overlay = self._browse_overlay
        remove_overlay = self._remove_overlay
        browse_overlay.resize(browse_overlay.sizeHint())
        remove_overlay.resize(remove_overlay.sizeHint())
        height = max(browse_overlay.height(), remove_overlay.height())
        self._files_view.set_bottom_space(height + margin * 2)

        pos_y = rect.bottom() - height - margin + 1
        browse_overlay.move(rect.x() + margin, pos_y)
        remove_overlay.move(
            rect.right() - remove_overlay.width() - margin + 1, pos_y
        )

        # Message is centered between the buttons
        label = self._message_label
        if label.isVisible():
            side_width = max(browse_overlay.width(), remove_overlay.width())
            max_width = max(0, rect.width() - (side_width + margin * 2) * 2)
            margins = label.contentsMargins()
            extra_width = margins.left() + margins.right() + 2
            metrics = label.fontMetrics()
            text = metrics.elidedText(
                self._message, QtCore.Qt.ElideRight, max_width - extra_width
            )
            label.setText(text)
            width = min(
                max_width, metrics.horizontalAdvance(text) + extra_width
            )
            label.setFixedWidth(width)
            label.adjustSize()
            label.move(
                rect.x() + (rect.width() - width) // 2,
                pos_y + (height - label.height()) // 2,
            )
            label.raise_()

    def _set_drop_state(self, state):
        if self._drop_state == state:
            return
        self._drop_state = state
        self.update()

    def _get_drop_color(self, state):
        color = self._drop_colors.get(state)
        if color is None:
            if state == DROP_VALID:
                color = get_objected_colors(
                    "bg-view-selection-hover"
                ).get_qcolor()
                color.setAlpha(255)
            else:
                color = get_objected_colors(
                    "publisher", "error"
                ).get_qcolor()
            self._drop_colors[state] = color
        return color

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_state is None:
            return
        # Highlight is painted to layout margins around children
        pen = QtGui.QPen(self._get_drop_color(self._drop_state))
        pen.setWidth(2)
        painter = QtGui.QPainter(self)
        painter.setPen(pen)
        painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
        painter.end()

    def _on_context_menu(self, pos):
        self._on_context_menu_requested(pos, False)

    def _on_context_menu_requested(self, pos, valid_index):
        menu = QtWidgets.QMenu(self._files_view)
        if valid_index and not self._multivalue:
            if self._files_view.has_selected_sequence():
                split_action = QtWidgets.QAction("Split sequence", menu)
                split_action.triggered.connect(self._on_split_request)
                menu.addAction(split_action)

            # Also allow to merge single files, e.g. after split
            if self._can_merge_selected():
                merge_action = QtWidgets.QAction("Merge sequence", menu)
                merge_action.triggered.connect(self._on_merge_request)
                menu.addAction(merge_action)
            remove_action = QtWidgets.QAction("Remove", menu)
            remove_action.triggered.connect(self._on_remove_requested)
            menu.addAction(remove_action)

        if not valid_index:
            revert_action = QtWidgets.QAction(REVERT_TO_DEFAULT_LABEL, menu)
            revert_action.triggered.connect(self.revert_requested)
            menu.addAction(revert_action)

        if menu.actions():
            menu.popup(pos)

    def _on_item_context_menu_request(self, pos):
        self._on_context_menu_requested(pos, True)

    def _get_drop_preview(self, mime_data):
        """What would happen on drop of dragged data.

        Returns:
            Optional[dict[str, Any]]: None when data are not handled.
                Otherwise 'state' ('DROP_VALID' or 'DROP_INVALID'),
                'file_items' that would be added, 'source_id' of files
                widget with 'moved_ids' that would be moved out of it.

        """
        if self._multivalue:
            return None

        copy = self._copy_modifiers_enabled()
        full_data_raw = b""
        if mime_data.hasFormat("files_widget/full_data"):
            full_data_raw = mime_data.data("files_widget/full_data").data()
        urls = mime_data.urls() if mime_data.hasUrls() else []
        # Drag move events are frequent, compute only on change
        key = (full_data_raw, tuple(url.toString() for url in urls), copy)
        if key == self._drop_preview_key:
            return self._drop_preview

        preview = None
        full_data = None
        if full_data_raw:
            full_data = convert_bytes_to_json(
                mime_data.data("files_widget/full_data")
            )

        if full_data is not None:
            # Items from this widget are only reordered
            if full_data["id"] != self._files_model.id:
                item_ids = full_data.get("item_ids") or []
                file_items = []
                moved_ids = set()
                for idx, item in enumerate(full_data["items"]):
                    filepaths = [
                        os.path.join(item["directory"], filename)
                        for filename in item["filenames"]
                    ]
                    valid_paths = self._files_proxy_model.filter_valid_files(
                        filepaths
                    )
                    if not valid_paths:
                        continue
                    file_items.extend(FileDefItem.from_value(
                        valid_paths, self._allow_sequences
                    ))
                    # Same rules as on drop
                    if (
                        len(valid_paths) == len(filepaths)
                        and idx < len(item_ids)
                    ):
                        moved_ids.add(item_ids[idx])
                    if self._single_item:
                        break
                preview = {
                    "file_items": file_items,
                    "source_id": full_data["id"],
                    "moved_ids": set() if copy else moved_ids,
                }

        elif urls:
            filepaths = []
            for url in urls:
                filepath = url.toLocalFile()
                if os.path.exists(filepath):
                    filepaths.append(filepath)
            valid_paths = self._files_proxy_model.filter_valid_files(
                filepaths
            )
            file_items = []
            if valid_paths:
                file_items = FileDefItem.from_value(
                    valid_paths, self._allow_sequences
                )
            preview = {
                "file_items": file_items,
                "source_id": None,
                "moved_ids": set(),
            }

        if preview is not None:
            if self._single_item:
                preview["file_items"] = preview["file_items"][:1]
            preview["state"] = (
                DROP_VALID if preview["file_items"] else DROP_INVALID
            )

        self._drop_preview_key = key
        self._drop_preview = preview
        return preview

    def _apply_drop_preview(self, preview):
        """Show dragged items in this view and hide them in source view."""
        self._drop_preview_clear_timer.stop()
        if preview is None:
            self._clear_drop_preview()
            return

        self._set_drop_state(preview["state"])
        if self._applied_drop_preview is preview:
            return
        self._applied_drop_preview = preview

        file_items = preview["file_items"]
        self._in_drop_preview = True
        try:
            hidden_ids = set()
            if self._single_item and file_items:
                # Current item would be replaced
                hidden_ids = self._files_model.get_item_ids()
            self._files_model.set_preview_items(file_items)
            self._update_hidden_items(hidden_ids)
        finally:
            self._in_drop_preview = False

        source_widget = None
        if preview["source_id"]:
            source_widget = self._widgets_by_model_id.get(
                preview["source_id"]
            )
        if source_widget is not None:
            source_widget.set_moved_out_preview(
                self._files_model.id, preview["moved_ids"]
            )

    def _clear_drop_preview(self):
        self._drop_preview_clear_timer.stop()
        self._set_drop_state(None)
        preview = self._applied_drop_preview
        self._applied_drop_preview = None
        self._drop_preview_key = None
        self._drop_preview = None
        if preview is None:
            return

        self._in_drop_preview = True
        try:
            self._files_model.clear_preview_items()
            self._update_hidden_items(set())
        finally:
            self._in_drop_preview = False

        if preview["source_id"]:
            source_widget = self._widgets_by_model_id.get(
                preview["source_id"]
            )
            if source_widget is not None:
                source_widget.set_moved_out_preview(
                    self._files_model.id, set()
                )

    def set_moved_out_preview(self, target_id, item_ids):
        """Hide items other files widget would move out on drop.

        Args:
            target_id (str): Id of model of target files widget.
            item_ids (set[str]): Ids of items that would be moved.

        """
        if item_ids:
            self._moved_out_ids_by_target[target_id] = set(item_ids)
        else:
            self._moved_out_ids_by_target.pop(target_id, None)
        self._in_drop_preview = True
        try:
            self._update_hidden_items(self._replaced_hidden_ids)
        finally:
            self._in_drop_preview = False

    def _update_hidden_items(self, replaced_ids):
        self._replaced_hidden_ids = replaced_ids
        hidden_ids = set(replaced_ids)
        for item_ids in self._moved_out_ids_by_target.values():
            hidden_ids |= item_ids
        self._files_proxy_model.set_hidden_item_ids(hidden_ids)

    def _on_drag_leave(self):
        # Clear on next event loop, rows of preview may change widget
        #   under mouse which triggers leave and enter right after
        self._drop_preview_clear_timer.start()

    def _get_drop_action(self, mime_data):
        if (
            mime_data.hasFormat("files_widget/full_data")
            and not self._copy_modifiers_enabled()
        ):
            return QtCore.Qt.MoveAction
        return QtCore.Qt.CopyAction

    def dragEnterEvent(self, event):
        preview = self._get_drop_preview(event.mimeData())
        state = preview["state"] if preview else None
        if state == DROP_VALID:
            event.setDropAction(self._get_drop_action(event.mimeData()))
            event.accept()
        elif state == DROP_INVALID:
            # Accept enter to receive leave event that removes highlight,
            #   drop is refused in move event which follows right after
            event.accept()
        self._apply_drop_preview(preview)

    def dragMoveEvent(self, event):
        preview = self._get_drop_preview(event.mimeData())
        state = preview["state"] if preview else None
        if state == DROP_VALID:
            event.setDropAction(self._get_drop_action(event.mimeData()))
            event.accept()
        else:
            event.ignore()
        self._apply_drop_preview(preview)

    def dragLeaveEvent(self, event):
        self._on_drag_leave()
        event.accept()

    def dropEvent(self, event):
        # Real items are added below
        self._clear_drop_preview()
        if self._multivalue:
            return

        mime_data = event.mimeData()
        if mime_data.hasUrls():
            event.accept()
            filepaths = []
            for url in mime_data.urls():
                filepath = url.toLocalFile()
                if os.path.exists(filepath):
                    filepaths.append(filepath)

            self._add_user_filepaths(filepaths)

        if self._handle_full_data_drop(
            mime_data.data("files_widget/full_data")
        ):
            if self._copy_modifiers_enabled():
                event.setDropAction(QtCore.Qt.CopyAction)
            else:
                event.setDropAction(QtCore.Qt.MoveAction)
            event.accept()

        super(FilesWidget, self).dropEvent(event)

    def _handle_full_data_drag(self, value):
        if value is None:
            return False

        full_data = convert_bytes_to_json(value)
        if full_data is None:
            return False

        if full_data["id"] == self._files_model.id:
            return False
        return True

    def _handle_full_data_drop(self, value):
        if value is None:
            return False

        full_data = convert_bytes_to_json(value)
        if full_data is None:
            return False

        source_id = full_data["id"]
        if source_id == self._files_model.id:
            return False

        item_ids = full_data.get("item_ids") or []
        used_item_ids = set()
        for idx, item in enumerate(full_data["items"]):
            filepaths = [
                os.path.join(item["directory"], filename)
                for filename in item["filenames"]
            ]
            valid_paths = self._files_proxy_model.filter_valid_files(
                filepaths
            )
            if not valid_paths:
                continue
            self._add_filepaths(valid_paths)
            # Item can be moved only if all of its files were used
            if len(valid_paths) == len(filepaths) and idx < len(item_ids):
                used_item_ids.add(item_ids[idx])
            # Only one item is used, others would replace it
            if self._single_item:
                break

        # Item view in 'InternalMove' mode does not remove items dropped
        #   to other widget, remove them from source widget here
        source_widget = self._widgets_by_model_id.get(source_id)
        if (
            used_item_ids
            and source_widget is not None
            and not self._copy_modifiers_enabled()
        ):
            source_widget.remove_moved_items(used_item_ids)
        return True

    def remove_moved_items(self, item_ids):
        """Remove items moved to other files widget."""
        if not self._multivalue:
            self._remove_item_by_ids(item_ids)

    def _copy_modifiers_enabled(self):
        if (
            QtWidgets.QApplication.keyboardModifiers()
            & QtCore.Qt.ControlModifier
        ):
            return True
        return False

    def _add_filepaths(self, filepaths):
        self._files_model.add_filepaths(filepaths)

    def _remove_item_by_ids(self, item_ids):
        self._files_model.remove_item_by_ids(item_ids)

    def _update_visibility(self):
        files_exists = self._files_proxy_model.rowCount() > 0
        if files_exists:
            current_widget = self._files_view
        else:
            current_widget = self._empty_widget
        self._wrapper_layout.setCurrentWidget(current_widget)
        self._update_overlay_visibility()
        self._update_overlay_geometry()
        self._files_view.updateGeometry()
        if self._message_label.isVisible():
            self._message_label.raise_()
