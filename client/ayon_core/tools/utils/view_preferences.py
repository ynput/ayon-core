"""How items of views are shown, chosen by the user in a context menu."""
from __future__ import annotations

import weakref
from functools import partial
from typing import Any, Callable, Iterable, Optional

from qtpy import QtWidgets, QtCore, shiboken

from ayon_core.ui.components import AYMenu
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue

from .entity_thumbnails import EntityThumbnailsPainter


class RowHeightItemDelegate(QtWidgets.QStyledItemDelegate):
    """Default item delegate with a row height that can be changed."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._row_height: Optional[int] = None

    def set_row_height(self, height: Optional[int]) -> None:
        """Change height of rows, 'None' for the default height."""
        if height == self._row_height:
            return
        self._row_height = height
        # Views lay out all items again on this signal
        self.sizeHintChanged.emit(QtCore.QModelIndex())

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if self._row_height:
            size.setHeight(self._row_height)
        return size


def request_user_preference(
    controller: Any, key: str, callback: Callable[[Any], None]
) -> None:
    """Receive a preference of the user in a background thread.

    The callback is called in the main thread with the value, 'None' if it
    could not be received. It is not called when its object was deleted
    meanwhile.

    Args:
        controller: Controller with 'get_user_preference' method.
        key: Key of the preference, e.g. 'folders'.
        callback: Method of a Qt object that receives the value.

    """
    callback_ref = weakref.WeakMethod(callback)

    def _on_received(value: Any) -> None:
        method = callback_ref()
        if method is not None and shiboken.isValid(method.__self__):
            method(value)

    get_task_queue().enqueue(AsyncTask(
        name=f"user_preference_{key}",
        function=partial(controller.get_user_preference, key),
        callback=_on_received,
        priority=1,
        cancellable=False,
    ))


class ViewPreferences(QtCore.QObject):
    """Options of how items of a view are shown, chosen by the user.

    Right click in the view, or on its header, shows a menu with the options
    the view has: thumbnails, columns and row height. A change is applied
    right away and stored as preference of the user, so the view looks the
    same next time, also on other machines. The menu is about the view, not
    an item, so right click does not change selection.

    The controller must implement 'get_user_preference' and
    'set_user_preference', otherwise there is no menu.

    The preference is received in a background thread when the view is
    shown for the first time, the menu is available after that. Thumbnails
    are hidden until then, so they are not loaded at all for a user who
    turned them off. What the tool set up is the default.

    Args:
        view: View with the items.
        controller: Controller of the tool.
        key: Key of the preference, e.g. 'folders'.
        thumbnails_painter: Painter of thumbnails in the view.
        status_column: Column with statuses of the items.
        columns: Other columns the user can hide by key, shown in
            'Columns' submenu with label of their header.
        delegates: Delegates of the view with 'set_row_height' method.
        header_only: Show the menu only on the header, for views with
            their own menu of items.

    """
    # Label and height of rows, 'None' is the default height of the view
    row_heights = (
        ("Small", None),
        ("Medium", 32),
        ("Large", 48),
    )

    def __init__(
        self,
        view: QtWidgets.QAbstractItemView,
        controller: Any,
        key: str,
        thumbnails_painter: Optional[EntityThumbnailsPainter] = None,
        status_column: Optional[int] = None,
        columns: Optional[dict[str, int]] = None,
        delegates: Iterable[Any] = (),
        header_only: bool = False,
    ) -> None:
        super().__init__(view)
        if (
            thumbnails_painter is not None
            and not thumbnails_painter.is_available()
        ):
            thumbnails_painter = None
        self._columns = dict(columns or {})
        self._hideable_columns = dict(self._columns)
        if status_column is not None:
            self._hideable_columns["status"] = status_column
        # Objects with 'set_row_height', thumbnails fit to rows too
        self._row_height_items = tuple(delegates)
        if self._row_height_items and thumbnails_painter is not None:
            self._row_height_items += (thumbnails_painter,)

        self._view = view
        self._controller = controller
        self._key = key
        self._thumbnails_painter = thumbnails_painter
        # Values the tool set up, 'None' until the view is shown
        self._defaults: Optional[dict[str, Any]] = None
        # Values shown in the view, empty until the preference is received
        self._values: dict[str, Any] = {}
        # Values the user chose, stored as the preference
        self._stored: dict[str, Any] = {}

        if not hasattr(controller, "get_user_preference"):
            return
        view.installEventFilter(self)
        if isinstance(view, QtWidgets.QTreeView):
            header = view.header()
            header.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            header.customContextMenuRequested.connect(
                self._on_header_context_menu
            )
        if not header_only:
            view.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(self._on_context_menu)
            view.viewport().installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        event_type = event.type()
        if obj is self._view:
            if self._defaults is None and event_type == QtCore.QEvent.Show:
                self._start()

        elif (
            event_type in (
                QtCore.QEvent.MouseButtonPress,
                QtCore.QEvent.MouseButtonDblClick,
            )
            and event.button() == QtCore.Qt.RightButton
        ):
            # Context menu is still shown
            return True
        return False

    def _start(self) -> None:
        defaults = {
            key: not self._view.isColumnHidden(column)
            for key, column in self._hideable_columns.items()
        }
        if self._thumbnails_painter is not None:
            defaults["thumbnails"] = self._thumbnails_painter.is_enabled()
            # Until it is known whether the user wants them
            self._thumbnails_painter.set_enabled(False)
        if self._row_height_items:
            defaults["row_height"] = None
        self._defaults = defaults
        request_user_preference(
            self._controller, self._key, self._on_preference_received
        )

    def _on_preference_received(self, stored: Any) -> None:
        values = dict(self._defaults)
        # 'None' if the preference could not be received
        if isinstance(stored, dict):
            self._stored = stored
            for key, value in stored.items():
                if key in values and self._is_valid_value(key, value):
                    values[key] = value
        self._values = values
        self._apply()

    def _is_valid_value(self, key: str, value: Any) -> bool:
        if key == "row_height":
            return value in {height for _, height in self.row_heights}
        return isinstance(value, bool)

    def _apply(self) -> None:
        values = self._values
        if self._thumbnails_painter is not None:
            self._thumbnails_painter.set_enabled(values["thumbnails"])
        for key, column in self._hideable_columns.items():
            self._view.setColumnHidden(column, not values[key])
        for item in self._row_height_items:
            item.set_row_height(values["row_height"])

    def _set_value(self, key: str, value: Any) -> None:
        if self._values[key] == value:
            return
        self._values[key] = value
        self._stored[key] = value
        self._apply()
        self._controller.set_user_preference(self._key, dict(self._stored))

    def _on_context_menu(self, point: QtCore.QPoint) -> None:
        self._show_menu(self._view.viewport().mapToGlobal(point))

    def _on_header_context_menu(self, point: QtCore.QPoint) -> None:
        self._show_menu(self._view.header().mapToGlobal(point))

    def _show_menu(self, global_pos: QtCore.QPoint) -> None:
        if not self._values:
            return

        menu = AYMenu(self._view)
        if "thumbnails" in self._values:
            self._add_toggle(menu, "thumbnails", "Show thumbnails")
        if "status" in self._values:
            self._add_toggle(menu, "status", "Show status")
        if self._columns:
            columns_menu = AYMenu("Columns", menu)
            model = self._view.model()
            for key, column in self._columns.items():
                label = model.headerData(column, QtCore.Qt.Horizontal)
                self._add_toggle(columns_menu, key, label)
            menu.addMenu(columns_menu)

        if "row_height" in self._values:
            row_height_menu = AYMenu("Row height", menu)
            action_group = QtWidgets.QActionGroup(row_height_menu)
            action_group.triggered.connect(
                lambda action: self._set_value("row_height", action.data())
            )
            for label, height in self.row_heights:
                action = row_height_menu.addAction(label)
                action.setData(height)
                action.setCheckable(True)
                action.setChecked(self._values["row_height"] == height)
                action_group.addAction(action)
            menu.addMenu(row_height_menu)

        menu.exec_(global_pos)

    def _add_toggle(self, menu: QtWidgets.QMenu, key: str, label: str):
        action = menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(self._values[key])
        action.toggled.connect(partial(self._set_value, key))
