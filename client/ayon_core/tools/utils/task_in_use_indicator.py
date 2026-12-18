"""Show which tasks and workfiles are in use by a running application.

PROTOTYPE: Used by views that list tasks or workfiles of a task. A badge is
painted on the right side of the first column of an item in use:
- Tasks: users working on the task.
- Workfiles: users who have the workfile opened.
The badge shows the avatar of the first user with a dot. If the item has
space for it, the badge grows to show the first name of the user and count
of other users. A popup with the sessions is shown when the badge is
hovered.

The information is not needed to show the items, so it never delays
them. Sessions are requested in the shared task queue after the view was
filled, and the view is only repainted when they arrive.

The indicators are UI only. They do not know where the sessions come from,
a tool passes them a function that receives them from its controller.
"""
from __future__ import annotations

import datetime
import logging
import os
import typing
from typing import Any, Callable, Hashable, Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.style import load_stylesheet
from ayon_core.ui.components import AYLabel, AYVBoxLayout
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.components.user_avatars import UserAvatarCache
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.ui.variants import QTreeViewVariants

if typing.TYPE_CHECKING:
    from ayon_core.pipeline.workfile.task_usage import TaskUsageItem

    # Function called in a worker thread that returns the sessions
    FetchSessions = Callable[[], Any]

log = logging.getLogger(__name__)

# Warning color of the AYON style
IN_USE_COLOR = "#fb9c15"
# Darker and lighter tone of the warning color
BADGE_COLOR = "#463723"
BADGE_TEXT_COLOR = "#fdc172"
# Sessions are requested again while the view is visible
REFRESH_INTERVAL_MS = 30 * 1000
# Do not delay showing of the items by the request
REQUEST_DELAY_MS = 50
_MAX_CACHED_PIXMAPS = 256


def group_items_by_workfile(
    items: list[TaskUsageItem],
) -> dict[str, list[TaskUsageItem]]:
    """Group sessions by filename of the workfile they have opened.

    Args:
        items (list[TaskUsageItem]): Sessions working on a task.

    Returns:
        dict[str, list[TaskUsageItem]]: Sessions by lowered filename.
            Sessions without opened workfile are skipped.

    """
    output: dict[str, list[TaskUsageItem]] = {}
    for item in items:
        if not item.workfile:
            continue
        filename = os.path.basename(item.workfile).lower()
        output.setdefault(filename, []).append(item)
    return output


def is_in_use_by_user(
    items: list[TaskUsageItem], username: Optional[str]
) -> bool:
    """Any of the sessions is a session of the user."""
    return any(item.username == username for item in items)


class TaskInUseToolTip(QtWidgets.QFrame):
    """Popup with sessions of an item."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent, QtCore.Qt.ToolTip)
        self.setObjectName("TaskInUseToolTip")
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self._layout = AYVBoxLayout(self, margin=12, spacing=10)
        self._content: Optional[QtWidgets.QWidget] = None
        self.setStyleSheet(
            load_stylesheet()
            + "#TaskInUseToolTip {border: 1px solid #4b5564;}"
        )

    def set_sessions(
        self,
        title: str,
        items: list[TaskUsageItem],
        note: Optional[str] = None,
    ) -> None:
        """Change content of the popup.

        Args:
            title (str): Text above the sessions.
            items (list[TaskUsageItem]): Sessions to show.
            note (Optional[str]): Highlighted text below the sessions.

        """
        # Avoid import of the dialogs until a popup is needed
        from ayon_core.tools.task_in_use.dialog import SessionWidget

        if self._content is not None:
            self._layout.removeWidget(self._content)
            self._content.setVisible(False)
            self._content.deleteLater()

        content = QtWidgets.QWidget(self)
        layout = AYVBoxLayout(content, margin=0, spacing=10)
        layout.addWidget(AYLabel(title, parent=content), 0)
        now = datetime.datetime.now(datetime.timezone.utc)
        for item in items:
            layout.addWidget(SessionWidget(item, now, content), 0)

        if note:
            layout.addWidget(
                AYLabel(note, text_color=BADGE_TEXT_COLOR, parent=content),
                0,
            )

        self._layout.addWidget(content, 0)
        self._content = content
        self.adjustSize()


class _InUseIndicator(QtCore.QObject):
    """Receive sessions in the background, paint badges of items in use.

    Subclasses define which sessions belong to an item of the view.

    A delegate of the view keeps width for the badge free on the right side
    of the first column with 'get_reserved_width' and paints the badge with
    'paint'.

    Args:
        view (QtWidgets.QAbstractItemView): View with the items.

    """
    sessions_changed = QtCore.Signal()
    popup_title = ""
    badge_height = 20
    avatar_size = 16
    dot_size = 6
    # Space around the badge
    margin = 4
    # Space between avatar and text of the badge
    text_spacing = 6

    def __init__(self, view: QtWidgets.QAbstractItemView):
        super().__init__(view)
        self._view = view

        self._context: Optional[Hashable] = None
        self._fetch_sessions: Optional[FetchSessions] = None
        self._request_id = 0
        self._context_id = f"task_in_use_indicator_{id(self)}"
        self._items_by_key: dict[str, list[TaskUsageItem]] = {}

        self._avatar_cache = UserAvatarCache(self)
        self._avatar_cache.avatar_updated.connect(
            lambda _username: self._view.viewport().update()
        )
        # Where badges of items were painted, the popup is shown there
        self._painted_rects: dict[str, QtCore.QRect] = {}
        self._compact_pixmaps: dict[tuple, QtGui.QPixmap] = {}
        # Layout of the item text, to know if the badge has space to grow
        item_style = get_ayon_style().model.get_styles(
            "QTreeView", QTreeViewVariants.Default.value, ["base"]
        )["base"]
        self._item_padding = int(item_style.get("item-padding", [4, 8])[1])
        self._icon_text_spacing = int(item_style.get("icon-text-spacing", 6))

        self._tooltip: Optional[TaskInUseToolTip] = None
        self._tooltip_rect = QtCore.QRect()

        request_timer = QtCore.QTimer(self)
        request_timer.setSingleShot(True)
        request_timer.setInterval(REQUEST_DELAY_MS)
        request_timer.timeout.connect(self._request)

        refresh_timer = QtCore.QTimer(self)
        refresh_timer.setInterval(REFRESH_INTERVAL_MS)
        refresh_timer.timeout.connect(self._on_refresh_timer)
        refresh_timer.start()

        self._request_timer = request_timer
        self._refresh_timer = refresh_timer

        view.viewport().installEventFilter(self)
        view.viewport().setMouseTracking(True)

    def set_context(
        self,
        context: Optional[Hashable],
        fetch_sessions: Optional[FetchSessions] = None,
    ) -> None:
        """Change context of items shown in the view.

        Should be called when the view was filled. Known sessions are
        dropped if the context did change. Sessions are received in the
        background.

        Args:
            context (Optional[Hashable]): Identifier of the context, e.g.
                task id. Nothing is shown if is not passed.
            fetch_sessions (Optional[FetchSessions]): Function that returns
                the sessions. Is called in a worker thread.

        """
        if context is None:
            fetch_sessions = None
        if context != self._context:
            self._context = context
            self._set_sessions({})
        self._fetch_sessions = fetch_sessions
        self.refresh()

    def refresh(self) -> None:
        """Receive sessions of current context in the background."""
        self._request_id += 1
        self._request_timer.start()

    def get_sessions(self, index: QtCore.QModelIndex) -> list[TaskUsageItem]:
        """Sessions of the item of an index."""
        if not self._items_by_key:
            return []
        key = self._get_key(index)
        if not key:
            return []
        return self._items_by_key.get(key, [])

    def get_reserved_width(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
        reserved_width: int = 0,
    ) -> int:
        """Width on the right side of an item kept free for the badge.

        Args:
            option (QtWidgets.QStyleOptionViewItem): Option of the item
                with its text and icon.
            index (QtCore.QModelIndex): Index of the item.
            reserved_width (int): Width on the right side of the item kept
                free for other content, the badge is left of it.

        Returns:
            int: Width of the badge with space around, 0 if the item is not
                in use.

        """
        if index.column() != 0:
            return 0
        users = self._get_users(index)
        if not users:
            return 0
        text = self._get_badge_text(option, users, reserved_width)
        return self._get_badge_width(text) + 2 * self.margin

    def paint(
        self,
        painter: QtGui.QPainter,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
        reserved_width: int = 0,
    ) -> None:
        """Paint badge of an item in use.

        Args:
            painter (QtGui.QPainter): Painter of the item.
            option (QtWidgets.QStyleOptionViewItem): Option of the item
                with its text and icon.
            index (QtCore.QModelIndex): Index of the item.
            reserved_width (int): Width on the right side of the item kept
                free for other content, the badge is left of it.

        """
        if index.column() != 0:
            return
        users = self._get_users(index)
        if not users:
            return
        text = self._get_badge_text(option, users, reserved_width)
        rect = QtCore.QRect(
            0, 0, self._get_badge_width(text), self.badge_height
        )
        rect.moveCenter(option.rect.center())
        rect.moveRight(option.rect.right() - reserved_width - self.margin)
        self._painted_rects[self._get_key(index)] = rect

        username, label = users[0]
        avatar = self._avatar_cache.pixmap(username, label, self.avatar_size)
        if text is None:
            painter.drawPixmap(rect, self._get_compact_pixmap(avatar))
            return

        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(BADGE_COLOR))
        radius = self.badge_height / 2
        painter.drawRoundedRect(QtCore.QRectF(rect), radius, radius)
        avatar_offset = (self.badge_height - self.avatar_size) // 2
        if avatar is not None:
            painter.drawPixmap(
                QtCore.QRect(
                    rect.left() + avatar_offset,
                    rect.top() + avatar_offset,
                    self.avatar_size,
                    self.avatar_size,
                ),
                avatar,
            )
        painter.setPen(QtGui.QColor(BADGE_TEXT_COLOR))
        painter.setFont(self._get_badge_font())
        painter.drawText(
            rect.adjusted(
                avatar_offset + self.avatar_size + self.text_spacing, 0, 0, 0
            ),
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
            text,
        )
        painter.restore()

    def eventFilter(self, obj, event):
        event_type = event.type()
        if event_type == QtCore.QEvent.ToolTip:
            if self._show_tooltip(event.pos()):
                return True
            self._hide_tooltip()

        elif event_type == QtCore.QEvent.MouseMove:
            if (
                self._tooltip_rect.isValid()
                and not self._tooltip_rect.contains(event.pos())
            ):
                self._hide_tooltip()

        elif event_type in (
            QtCore.QEvent.Leave,
            QtCore.QEvent.Wheel,
            QtCore.QEvent.MouseButtonPress,
            QtCore.QEvent.Hide,
            QtCore.QEvent.WindowDeactivate,
        ):
            self._hide_tooltip()
        return super().eventFilter(obj, event)

    def _get_key(self, index: QtCore.QModelIndex) -> Optional[str]:
        """Key of sessions of an item."""
        raise NotImplementedError

    def _group_sessions(self, result: Any) -> dict[str, list[TaskUsageItem]]:
        """Sessions by key from result of the fetch function."""
        return result

    def _get_popup_note(
        self, index: QtCore.QModelIndex, items: list[TaskUsageItem]
    ) -> Optional[str]:
        return None

    def _get_users(self, index: QtCore.QModelIndex) -> list[tuple[str, str]]:
        """Usernames and labels of users of the sessions of an item."""
        labels_by_username: dict[str, str] = {}
        for item in self.get_sessions(index):
            labels_by_username.setdefault(
                item.username, item.user_full_name or item.username
            )
        return list(labels_by_username.items())

    def _get_badge_font(self) -> QtGui.QFont:
        font = QtGui.QFont(self._view.font())
        font.setPixelSize(11)
        font.setWeight(QtGui.QFont.Weight.DemiBold)
        return font

    def _get_badge_text(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        users: list[tuple[str, str]],
        reserved_width: int,
    ) -> Optional[str]:
        """Text of the badge, None if the item has no space for it."""
        text = users[0][1].split()[0]
        if len(users) > 1:
            text += f" +{len(users) - 1}"

        content_width = (
            2 * self._item_padding
            + option.fontMetrics.horizontalAdvance(option.text)
        )
        if not option.icon.isNull():
            content_width += (
                option.decorationSize.width() + self._icon_text_spacing
            )
        free_width = option.rect.width() - reserved_width - content_width
        if free_width < self._get_badge_width(text) + 2 * self.margin:
            return None
        return text

    def _get_badge_width(self, text: Optional[str]) -> int:
        if text is None:
            return self.badge_height
        metrics = QtGui.QFontMetrics(self._get_badge_font())
        avatar_offset = (self.badge_height - self.avatar_size) // 2
        return (
            avatar_offset
            + self.avatar_size
            + self.text_spacing
            + metrics.horizontalAdvance(text)
            + self.badge_height // 2
        )

    def _get_compact_pixmap(
        self, avatar: Optional[QtGui.QPixmap]
    ) -> QtGui.QPixmap:
        """Avatar on the badge background with a dot cut out of them."""
        ratio = self._view.devicePixelRatioF()
        key = (avatar.cacheKey() if avatar is not None else None, ratio)
        pixmap = self._compact_pixmaps.get(key)
        if pixmap is not None:
            return pixmap

        size = self.badge_height
        pixmap = QtGui.QPixmap(int(size * ratio), int(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(BADGE_COLOR))
        painter.drawEllipse(QtCore.QRectF(0, 0, size, size))
        if avatar is not None:
            offset = (size - self.avatar_size) // 2
            painter.drawPixmap(
                QtCore.QRect(
                    offset, offset, self.avatar_size, self.avatar_size
                ),
                avatar,
            )
        dot_rect = QtCore.QRectF(
            size - self.dot_size, 0, self.dot_size, self.dot_size
        )
        painter.setCompositionMode(QtGui.QPainter.CompositionMode_Clear)
        painter.setBrush(QtCore.Qt.black)
        painter.drawEllipse(dot_rect.adjusted(-1.5, -1.5, 1.5, 1.5))
        painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
        painter.setBrush(QtGui.QColor(IN_USE_COLOR))
        painter.drawEllipse(dot_rect)
        painter.end()

        if len(self._compact_pixmaps) >= _MAX_CACHED_PIXMAPS:
            self._compact_pixmaps.clear()
        self._compact_pixmaps[key] = pixmap
        return pixmap

    def _show_tooltip(self, pos: QtCore.QPoint) -> bool:
        index = self._view.indexAt(pos)
        if not index.isValid():
            return False
        items = self.get_sessions(index)
        rect = self._painted_rects.get(self._get_key(index), QtCore.QRect())
        if not items or not rect.contains(pos):
            return False

        if self._tooltip is None:
            self._tooltip = TaskInUseToolTip(self._view)
        self._tooltip.set_sessions(
            self.popup_title, items, self._get_popup_note(index, items)
        )
        global_pos = self._view.viewport().mapToGlobal(rect.bottomLeft())
        self._tooltip.move(global_pos + QtCore.QPoint(0, 4))
        self._tooltip.show()
        self._tooltip_rect = rect
        return True

    def _hide_tooltip(self) -> None:
        self._tooltip_rect = QtCore.QRect()
        if self._tooltip is not None:
            self._tooltip.hide()

    def _on_refresh_timer(self) -> None:
        if self._fetch_sessions is not None and self._view.isVisible():
            self.refresh()

    def _request(self) -> None:
        fetch_sessions = self._fetch_sessions
        if fetch_sessions is None:
            return

        request_id = self._request_id
        task_queue = get_task_queue()
        # Drop pending requests of previous context
        task_queue.clear_context_tasks(self._context_id)
        task_queue.enqueue(AsyncTask(
            name="fetch_task_in_use",
            function=lambda: _call_fetch_sessions(fetch_sessions),
            callback=lambda result: self._on_fetched(request_id, result),
            # Less important than anything else in the queue
            priority=10,
            context_id=self._context_id,
            cancellable=True,
        ))

    def _on_fetched(self, request_id: int, result: Any) -> None:
        # Context did change meanwhile or the request failed
        if request_id != self._request_id or result is None:
            return
        self._set_sessions(self._group_sessions(result))

    def _set_sessions(
        self, items_by_key: dict[str, list[TaskUsageItem]]
    ) -> None:
        if items_by_key == self._items_by_key:
            return
        self._items_by_key = items_by_key
        self._painted_rects = {}
        self._hide_tooltip()
        self._view.viewport().update()
        self.sessions_changed.emit()


class TaskInUseIndicator(_InUseIndicator):
    """Show which workfiles of a task shown in a view are in use.

    The indicator receives sessions of a task in the background. Badge
    with users who have a workfile opened in a running application is
    painted next to the filename.

    The fetch function returns sessions working on the task.

    Args:
        view (QtWidgets.QAbstractItemView): View with workfiles of a task.
            First column of a row must have the filename in display role.
        username_role (int): Role with username of the user who saved the
            workfile last, received from the first column.
        user_label_role (Optional[int]): Role with label of the user.

    """
    popup_title = "Opened in a running application"

    def __init__(
        self,
        view: QtWidgets.QAbstractItemView,
        username_role: int,
        user_label_role: Optional[int] = None,
    ):
        super().__init__(view)
        self._username_role = username_role
        self._user_label_role = user_label_role

    def _get_key(self, index: QtCore.QModelIndex) -> Optional[str]:
        filename = index.sibling(index.row(), 0).data(QtCore.Qt.DisplayRole)
        if not filename:
            return None
        return str(filename).lower()

    def _group_sessions(self, result: Any) -> dict[str, list[TaskUsageItem]]:
        return group_items_by_workfile(result)

    def _get_popup_note(
        self, index: QtCore.QModelIndex, items: list[TaskUsageItem]
    ) -> Optional[str]:
        first_index = index.sibling(index.row(), 0)
        author = first_index.data(self._username_role)
        if not author or is_in_use_by_user(items, author):
            return None
        author_label = None
        if self._user_label_role is not None:
            author_label = first_index.data(self._user_label_role)
        return (
            f"Different from {author_label or author},"
            " who saved this workfile last."
        )


class TasksInUseIndicator(_InUseIndicator):
    """Show which tasks shown in a view are in use.

    Badge with users working on a task is painted next to the task name.

    The fetch function returns sessions by task id.

    Args:
        view (QtWidgets.QAbstractItemView): View with tasks.
        task_id_role (int): Role with task id, received from the first
            column.

    """
    popup_title = "Working on this task"

    def __init__(self, view: QtWidgets.QAbstractItemView, task_id_role: int):
        super().__init__(view)
        self._task_id_role = task_id_role

    def _get_key(self, index: QtCore.QModelIndex) -> Optional[str]:
        return index.sibling(index.row(), 0).data(self._task_id_role)


def _call_fetch_sessions(fetch_sessions: FetchSessions) -> Any:
    """Called in a worker thread."""
    try:
        return fetch_sessions()
    except Exception:
        log.debug("Failed to receive task in-use sessions.", exc_info=True)
        return None
