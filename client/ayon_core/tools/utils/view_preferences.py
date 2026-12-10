"""How items of views are shown, chosen by the user in a context menu."""
from __future__ import annotations

import weakref
from functools import partial
from typing import Any, Iterable, Optional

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


def _call_if_valid(obj_ref: weakref.ref, method_name: str, *args) -> None:
    obj = obj_ref()
    if obj is not None and shiboken.isValid(obj):
        getattr(obj, method_name)(*args)


def request_view_preferences(
    controller: Any,
    view_name: str,
    receiver: QtCore.QObject,
    method_name: str,
) -> None:
    """Receive preferences of a view in a background thread.

    The method of the receiver is called with them in the main thread,
    with 'None' if they could not be received. It is not called when the
    receiver was deleted meanwhile.

    Args:
        controller: Controller with 'get_view_preferences' method.
        view_name: Name of the view in the preferences, e.g. 'folders'.
        receiver: Object that receives the preferences.
        method_name: Name of the method of the receiver.

    """
    get_task_queue().enqueue(AsyncTask(
        name=f"view_preferences_{view_name}",
        function=partial(controller.get_view_preferences, view_name),
        callback=partial(_call_if_valid, weakref.ref(receiver), method_name),
        priority=1,
        cancellable=False,
    ))


class ViewPreferences(QtCore.QObject):
    """Options of how items of a view are shown, chosen by the user.

    Right click in the view, or on its header, shows a menu with the options
    the view has: thumbnails, columns and row height. A change is applied
    right away and the controller stores it for the user, so the view looks
    the same next time, also on other machines. The menu is about the view,
    not an item, so right click does not change selection. A view with its
    own menu of items shows the menu only on its header.

    The controller must implement 'get_view_preferences' and
    'set_view_preference', otherwise there is no menu and the view is
    shown as the tool sets it up.

    Preferences are received in a background thread when the view is shown
    for the first time. Thumbnails are hidden until then, so they are not
    loaded at all for a user who turned them off. What the tool set up
    before that is the default.

    Args:
        view: View with the items.
        controller: Controller of the tool.
        view_name: Name of the view in the preferences, e.g. 'folders'.
        thumbnails_painter: Painter of thumbnails in the view.
        status_column: Column with statuses of the items.
        columns: Other columns the user can hide by preference key, shown
            in 'Columns' submenu with label of their header.
        delegates: Delegates of the view with 'set_row_height' method.
        header_only: Show the menu only on the header of the view.

    """
    # Label and height of rows, 'None' is the default height of the view
    row_heights = (
        ("Small", None),
        ("Medium", 32),
        ("Large", 48),
    )
    # Space above and below a thumbnail
    _thumbnail_margin = 2

    def __init__(
        self,
        view: QtWidgets.QAbstractItemView,
        controller: Any,
        view_name: str,
        thumbnails_painter: Optional[EntityThumbnailsPainter] = None,
        status_column: Optional[int] = None,
        columns: Optional[dict[str, int]] = None,
        delegates: Iterable[Any] = (),
        header_only: bool = False,
    ) -> None:
        super().__init__(view)
        self._view = view
        self._controller = controller
        self._view_name = view_name
        if (
            thumbnails_painter is not None
            and not thumbnails_painter.is_available()
        ):
            thumbnails_painter = None
        self._thumbnails_painter = thumbnails_painter
        self._default_thumbnail_height = None
        if thumbnails_painter is not None:
            self._default_thumbnail_height = (
                thumbnails_painter.get_thumbnail_height()
            )
        self._status_column = status_column
        self._columns = dict(columns or {})
        self._delegates = tuple(delegates)

        # Values shown in the view by name
        self._values: dict[str, Any] = {}
        # Values the user changed before the preferences were received
        self._changed_keys: set[str] = set()
        self._started = False

        if not hasattr(controller, "get_view_preferences"):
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
            if not self._started and event_type == QtCore.QEvent.Show:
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
        self._started = True
        self._values = self._get_default_values()
        if self._thumbnails_painter is not None:
            # Until it is known whether the user wants them
            self._thumbnails_painter.set_enabled(False)

        request_view_preferences(
            self._controller,
            self._view_name,
            self,
            "_on_preferences_received",
        )

    def _get_default_values(self) -> dict[str, Any]:
        values = {}
        if self._thumbnails_painter is not None:
            values["thumbnails"] = self._thumbnails_painter.is_enabled()
        for key, column in self._get_hideable_columns().items():
            values[key] = not self._view.isColumnHidden(column)
        if self._delegates:
            values["row_height"] = None
        return values

    def _on_preferences_received(
        self, preferences: Optional[dict[str, Any]]
    ) -> None:
        # 'None' if the preferences could not be received
        if isinstance(preferences, dict):
            for key, value in preferences.items():
                if (
                    key in self._values
                    and key not in self._changed_keys
                    and self._is_valid_value(key, value)
                ):
                    self._values[key] = value
        self._apply()

    def _is_valid_value(self, key: str, value: Any) -> bool:
        if key == "row_height":
            return value is None or (isinstance(value, int) and value > 0)
        return isinstance(value, bool)

    def _apply(self) -> None:
        thumbnails = self._values.get("thumbnails")
        if thumbnails is not None:
            self._thumbnails_painter.set_enabled(thumbnails)

        for key, column in self._get_hideable_columns().items():
            self._view.setColumnHidden(column, not self._values[key])

        if "row_height" not in self._values:
            return
        row_height = self._values["row_height"]
        for delegate in self._delegates:
            delegate.set_row_height(row_height)
        if self._thumbnails_painter is not None:
            thumbnail_height = self._default_thumbnail_height
            if row_height is not None:
                thumbnail_height = row_height - 2 * self._thumbnail_margin
            self._thumbnails_painter.set_thumbnail_height(thumbnail_height)

    def _get_hideable_columns(self) -> dict[str, int]:
        columns = dict(self._columns)
        if self._status_column is not None:
            columns["status"] = self._status_column
        return columns

    def _set_value(self, key: str, value: Any) -> None:
        if self._values.get(key) == value:
            return
        self._changed_keys.add(key)
        self._values[key] = value
        self._apply()
        self._controller.set_view_preference(self._view_name, key, value)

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
        if self._status_column is not None:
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
            for label, height in self.row_heights:
                action = row_height_menu.addAction(label)
                action.setCheckable(True)
                action.setChecked(self._values["row_height"] == height)
                action_group.addAction(action)
                action.triggered.connect(
                    partial(self._on_row_height_triggered, height)
                )
            menu.addMenu(row_height_menu)

        menu.exec_(global_pos)

    def _add_toggle(self, menu: QtWidgets.QMenu, key: str, label: str):
        action = menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(self._values[key])
        action.toggled.connect(partial(self._set_value, key))

    def _on_row_height_triggered(self, height: Optional[int], *args) -> None:
        self._set_value("row_height", height)
