from __future__ import annotations

import os
import re
import typing

from qtpy import QtWidgets, QtCore

from ayon_core.lib import MaterialSymbolsIcon
from ayon_core.ui.components import AYEmptyPlaceholder
from ayon_core.ui.components.tree_view import TreeViewItemDelegate
from ayon_core.ui.components.user_avatars import (
    ITEM_AVATAR_SIZE,
    UserAvatarCache,
    set_avatar_decoration,
)
from ayon_core.tools.utils import get_qt_icon
from ayon_core.tools.utils.delegates import pretty_timestamp
from ayon_core.tools.task_in_use import TaskInUseDialog

if typing.TYPE_CHECKING:
    from ayon_core.tools.workfiles.abstract import (
        AbstractWorkfilesFrontend,
    )


def save_changes_prompt(parent: QtWidgets.QWidget) -> bool | None:
    """Ask user if wants to save changes to current file.

    Args:
        parent (QtWidgets.QWidget): Parent widget of the prompt.

    Returns:
        bool | None: True if user wants to save changes, False if
            user does not want to save changes, None if user cancels
            operation.

    """
    messagebox = QtWidgets.QMessageBox(parent=parent)
    messagebox.setWindowFlags(
        messagebox.windowFlags() | QtCore.Qt.FramelessWindowHint
    )
    messagebox.setIcon(QtWidgets.QMessageBox.Warning)
    messagebox.setWindowTitle("Unsaved changes")
    messagebox.setText(
        "There are unsaved changes to the current file."
        "\nDo you want to save the changes?"
    )
    messagebox.setStandardButtons(
        QtWidgets.QMessageBox.Yes
        | QtWidgets.QMessageBox.No
        | QtWidgets.QMessageBox.Cancel
    )

    result = messagebox.exec_()
    if result == QtWidgets.QMessageBox.Yes:
        return True
    if result == QtWidgets.QMessageBox.No:
        return False
    return None


INCREMENT_AND_OPEN_IDENTIFIER = "core.increment-and-open"


def confirm_task_in_use(
    controller: AbstractWorkfilesFrontend,
    task_id: str,
    parent: QtWidgets.QWidget,
    workfile: str | None = None,
) -> bool:
    """Ask user before working on a task that is in use by other users.

    Nothing is shown if the task is not in use. The user is not asked
    again about confirmed sessions, until the application works on
    another task.

    If other user has opened the selected workfile that is about to be
    opened, the user can choose 'Increment and open' workfile action
    instead.

    Args:
        controller (AbstractWorkfilesFrontend): Controller of the
            Workfiles tool.
        task_id (str): Task id.
        parent (QtWidgets.QWidget): Parent widget of the dialog.
        workfile (str | None): Workfile that is about to be opened.

    Returns:
        bool: False if user did cancel, or did choose 'Increment and
            open' which was triggered.

    """
    items = controller.get_task_usage_items(task_id)
    if not items:
        return True

    increment_selection = None
    filename = os.path.basename(workfile or "").lower()
    if filename and any(
        (item.workfile or "").lower() == filename for item in items
    ):
        selection = controller.get_workfile_action_selection(False)
        if (
            selection.filepath
            and os.path.normpath(selection.filepath)
            == os.path.normpath(workfile)
            and any(
                action_item.identifier == INCREMENT_AND_OPEN_IDENTIFIER
                for action_item in controller.get_workfile_action_items(
                    selection
                )
            )
        ):
            increment_selection = selection

    dialog = TaskInUseDialog(
        items,
        parent=parent,
        increment_and_open=increment_selection is not None,
    )
    confirmed = dialog.exec_() == QtWidgets.QDialog.Accepted
    increment_and_open = dialog.is_increment_requested()
    dialog.deleteLater()
    if not confirmed:
        return False

    controller.confirm_task_usage_items(task_id, items)
    if increment_and_open:
        controller.trigger_workfile_action(
            INCREMENT_AND_OPEN_IDENTIFIER, increment_selection, None, {}
        )
        return False
    return True


# Login name of the user shown in the 'Author' column
USERNAME_ROLE = QtCore.Qt.UserRole + 50
# Versions published from the workfile, list of 'PublishedVersionItem'
PUBLISHED_VERSIONS_ROLE = QtCore.Qt.UserRole + 51

PUBLISHED_ICON_SIZE = 16

_NUMBERS_RE = re.compile(r"(\d+)")


def _natural_sort_key(value):
    return [
        int(part) if part.isdigit() else part.lower()
        for part in _NUMBERS_RE.split(value)
    ]


def _natural_compare(left, right):
    """Pure python natural comparison of two strings."""
    left_key = _natural_sort_key(left)
    right_key = _natural_sort_key(right)
    return (left_key > right_key) - (left_key < right_key)


def _get_natural_compare():
    """Function to compare strings the way file browsers sort names.

    Uses 'QCollator', which compares natively using the same system
    functions as the file browser of the platform. Numeric mode is not
    supported by Qt builds without ICU on linux, pure python comparison is
    used in that case.

    Returns:
        Callable[[str, str], int]: Function returning negative number, zero
            or positive number, when first string is lower, equal or higher.
    """
    collator = QtCore.QCollator()
    collator.setNumericMode(True)
    collator.setCaseSensitivity(QtCore.Qt.CaseInsensitive)
    if collator.compare("v2", "v10") < 0:
        return collator.compare
    return _natural_compare


class NaturalSortProxyModel(QtCore.QSortFilterProxyModel):
    """Proxy model sorting strings in natural order.

    Numbers inside of strings are sorted by their value, so 'v2' is before
    'v10', the same way as in file browsers.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._natural_compare = _get_natural_compare()

    def lessThan(self, left, right):
        role = self.sortRole()
        left_value = left.data(role)
        right_value = right.data(role)
        if isinstance(left_value, str) and isinstance(right_value, str):
            return self._natural_compare(left_value, right_value) < 0
        return super().lessThan(left, right)


class WorkfilesDelegate(TreeViewItemDelegate):
    """Unified delegate for the workfiles tree view.

    Column 0: workfile name with middle-elide, and a publish icon on the
        right when versions were published from the workfile. Hovering
        the icon shows the versions in a popup, a click pins it.
    Column 1: author name with the avatar of the user.
    Column 2: pretty-printed timestamp (falls back to ``"N/A"``).

    Args:
        avatar_cache (UserAvatarCache): Cache of the user avatars. The
            view should be repainted when an avatar is updated.
        parent (QtWidgets.QWidget): The parent widget.
        style_model (StyleData): Style data of the tree view.
        published_versions_popup (PublishedVersionsPopup | None): Popup
            showing versions published from a workfile.
    """

    def __init__(
        self,
        avatar_cache,
        parent=None,
        style_model=None,
        published_versions_popup=None,
    ):
        super().__init__(parent=parent, style_model=style_model)
        self._avatar_cache = avatar_cache
        self._published_versions_popup = published_versions_popup
        self._published_icon = get_qt_icon(
            MaterialSymbolsIcon(name="chip_extraction")
        )

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        icon_rect = self._get_published_icon_rect(option, index)
        if icon_rect is not None:
            self._published_icon.paint(painter, icon_rect)

    def helpEvent(self, event, view, option, index):
        icon_rect = self._get_published_icon_rect(option, index)
        if (
            event.type() == QtCore.QEvent.ToolTip
            and icon_rect is not None
            and icon_rect.contains(event.pos())
            and self._published_versions_popup is not None
        ):
            self._published_versions_popup.show_versions(
                index.data(PUBLISHED_VERSIONS_ROLE), icon_rect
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
                    icon_rect,
                    pinned=True,
                )
                return True
        return super().editorEvent(event, model, option, index)

    def _get_reserved_right_width(self, option, index):
        if self._get_published_icon_rect(option, index) is None:
            return 0
        return PUBLISHED_ICON_SIZE + 6  # padding

    @staticmethod
    def _get_published_icon_rect(option, index):
        if index.column() != 0 or not index.data(PUBLISHED_VERSIONS_ROLE):
            return None
        icon_rect = QtCore.QRect(
            0, 0, PUBLISHED_ICON_SIZE, PUBLISHED_ICON_SIZE
        )
        icon_rect.moveCenter(option.rect.center())
        icon_rect.moveRight(option.rect.right() - 4)
        return icon_rect

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() == 0:
            option.textElideMode = QtCore.Qt.ElideMiddle

        elif index.column() == 1:
            # Never blocks, the avatar is downloaded in the background.
            set_avatar_decoration(
                option,
                self._avatar_cache,
                index.data(USERNAME_ROLE),
                option.text,
            )

        elif index.column() == 2:
            # Column 2 exposes timestamp through DisplayRole in WorkfilesModel.
            raw = index.data(QtCore.Qt.DisplayRole)
            text = "N/A"
            if raw is not None:
                pretty = pretty_timestamp(raw)
                if pretty is not None:
                    text = pretty
            option.text = text


def create_avatar_cache(view):
    """Create cache of user avatars for a files view.

    The view must have its model set, the 'Author' column is made wider
    to fit the avatars.

    Args:
        view (QtWidgets.QAbstractItemView): View showing the avatars.

    Returns:
        UserAvatarCache: Cache that repaints the view when an avatar
            is downloaded.
    """
    # Keep the space the author names had before the avatars were added
    view.setColumnWidth(1, view.columnWidth(1) + ITEM_AVATAR_SIZE + 6)

    avatar_cache = UserAvatarCache(view)
    avatar_cache.avatar_updated.connect(
        lambda _username: view.viewport().update()
    )
    return avatar_cache


class FilesView(QtWidgets.QWidget):
    """Files view with a message shown in place of missing workfiles.

    Args:
        view (QtWidgets.QAbstractItemView): View of the workfiles with
            its proxy model set.
        missing_context_text (str): Message when context is not selected.
        empty_text (str): Message when there are no workfiles.
        parent (QtWidgets.QWidget): Parent widget.

    """
    def __init__(
        self,
        view: QtWidgets.QAbstractItemView,
        missing_context_text: str,
        empty_text: str,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(parent)

        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(view, 0, 0)

        # Must be created after the view is added to be on top of it
        placeholder = AYEmptyPlaceholder(parent=self)
        # Mouse events are for the view, e.g. to show its context menu
        placeholder.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        layout.addWidget(placeholder, 0, 0)

        self._view = view
        self._placeholder = placeholder
        self._missing_context_text = missing_context_text
        self._empty_text = empty_text

    def update_empty_state(self, has_context: bool) -> None:
        """Show or hide the message based on rows in the view.

        Args:
            has_context (bool): Context of the workfiles is selected.

        """
        proxy_model = self._view.model()
        is_empty = proxy_model.rowCount() == 0
        self._placeholder.setVisible(is_empty)
        if not is_empty:
            return

        variant = AYEmptyPlaceholder.Variants.Default
        if not has_context:
            variant = AYEmptyPlaceholder.Variants.Muted
            text = self._missing_context_text
        elif proxy_model.sourceModel().rowCount():
            text = "No workfiles match the filter"
        else:
            text = self._empty_text
        self._placeholder.set_variant(variant)
        self._placeholder.set_text(text)


class BaseOverlayFrame(QtWidgets.QFrame):
    """Base frame for overlay widgets.

    Has implemented automated resize and event filtering.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("OverlayFrame")

        self._parent = parent

    def setVisible(self, visible):
        super().setVisible(visible)
        if visible:
            self._parent.installEventFilter(self)
            self.resize(self._parent.size())
        else:
            self._parent.removeEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize:
            self.resize(obj.size())

        return super().eventFilter(obj, event)
