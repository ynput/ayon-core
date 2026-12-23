from __future__ import annotations
from abc import ABC, abstractmethod
from collections.abc import Callable
import typing
from typing import Optional

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.tools.common_models import (
    ProjectItem,
    ThumbnailsModel,
    PROJECTS_MODEL_SENDER,
)
from ayon_core.ui.components import AYComboBox, AYTreeView
from ayon_core.ui.style import (
    TreeViewItemDelegate,
    get_ayon_style,
    ComboBoxItemDelegate,
)

from .lib import RefreshThread, get_qt_icon
from .entity_thumbnails import EntityThumbnailsPainter
from .view_preferences import ViewPreferences

if typing.TYPE_CHECKING:
    from typing import TypedDict

    class ExpectedProjectSelectionData(TypedDict):
        name: Optional[str]
        current: Optional[str]
        selected: Optional[str]

    class ExpectedSelectionData(TypedDict):
        project: ExpectedProjectSelectionData


PROJECT_NAME_ROLE = QtCore.Qt.UserRole + 1
PROJECT_IS_ACTIVE_ROLE = QtCore.Qt.UserRole + 2
PROJECT_IS_LIBRARY_ROLE = QtCore.Qt.UserRole + 3
PROJECT_IS_CURRENT_ROLE = QtCore.Qt.UserRole + 4
PROJECT_IS_PINNED_ROLE = QtCore.Qt.UserRole + 5
PROJECT_ITEM_TYPE = QtCore.Qt.UserRole + 6

# Delays in milliseconds before project items are requested again when
#   the request failed or did not return them yet (last value is used
#   repeatedly).
_REFRESH_RETRY_DELAYS: tuple[int, ...] = (500, 1000, 2000, 5000)


class ProjectItemType:
    ProjectItem = 0
    EmptyItem = 1
    SelectItem = 2
    PinSeparator = 3


class AbstractProjectController(ABC):
    """Controller of projects widgets.

    Thumbnails of projects are received using 'get_thumbnail_paths' if
    the controller implements it (see 'ThumbnailsModel' in
    'ayon_core.tools.common_models'), otherwise the widgets receive them
    on their own.
    """

    @abstractmethod
    def register_event_callback(self, topic: str, callback: Callable):
        pass

    @abstractmethod
    def get_project_items(
        self, sender: Optional[str] = None
    ) -> list[str]:
        pass

    @abstractmethod
    def set_selected_project(self, project_name: str):
        pass

    # These are required only if widget should handle expected selection
    @abstractmethod
    def expected_project_selected(self, project_name: str):
        pass

    @abstractmethod
    def get_expected_selection_data(self) -> "ExpectedSelectionData":
        pass


class _ProjectThumbnails:
    """Project thumbnails for controllers that do not provide them.

    Thumbnails of projects do not depend on a state of a tool, so projects
    widgets can show them even in tools whose controller does not implement
    'get_thumbnail_paths', e.g. in tools of other addons.
    """

    def __init__(self) -> None:
        self._thumbnails_model = ThumbnailsModel()

    def get_thumbnail_paths(
        self,
        project_name: Optional[str],
        entity_type: str,
        entity_ids: set[str],
    ) -> dict[str, Optional[str]]:
        return self._thumbnails_model.get_thumbnail_paths(
            project_name, entity_type, entity_ids
        )

    def reset(self) -> None:
        self._thumbnails_model.reset()


def _create_thumbnails_painter(
    view: QtWidgets.QAbstractItemView,
    controller: AbstractProjectController,
) -> tuple[EntityThumbnailsPainter, Optional[_ProjectThumbnails]]:
    """Create painter of project thumbnails for a view.

    Returns:
        Thumbnails painter and object providing the thumbnails, if they
            are not provided by the controller.
    """
    project_thumbnails = None
    if not hasattr(controller, "get_thumbnail_paths"):
        project_thumbnails = controller = _ProjectThumbnails()
    thumbnails_painter = EntityThumbnailsPainter(
        view, controller, "project", PROJECT_NAME_ROLE
    )
    return thumbnails_painter, project_thumbnails


class ProjectsQtModel(QtGui.QStandardItemModel):
    refreshed = QtCore.Signal()

    def __init__(self, controller: AbstractProjectController):
        super().__init__()

        self.setColumnCount(1)

        self._controller = controller

        self._project_items = {}

        self._empty_item = None
        self._empty_item_added = False

        self._pin_sep_item = None
        self._pin_sep_item_added = False

        self._select_item = None
        self._select_item_added = False
        self._select_item_visible = None

        self._current_context_project = None
        self._has_pinned_projects = False

        self._selected_project = None

        retry_timer = QtCore.QTimer(self)
        retry_timer.setSingleShot(True)
        retry_timer.timeout.connect(self._refresh)

        self._refresh_thread = None
        self._retry_timer = retry_timer
        self._retries = 0

    @property
    def is_refreshing(self):
        return (
            self._refresh_thread is not None
            or self._retry_timer.isActive()
        )

    def refresh(self):
        self._refresh()

    def has_content(self):
        return len(self._project_items) > 0

    def has_pinned_projects(self) -> bool:
        return self._has_pinned_projects

    def get_index_by_project_name(self, project_name):
        """Get index of project by name.

        Args:
            project_name (str): Project name.

        Returns:
            QtCore.QModelIndex: Index of project item. Index is not valid
                if project is not found.

        """
        item = self._project_items.get(project_name)
        if item is None:
            return QtCore.QModelIndex()
        return self.indexFromItem(item)

    def set_select_item_visible(self, visible):
        if self._select_item_visible is visible:
            return
        self._select_item_visible = visible

        if self._selected_project is None:
            self._add_select_item()

    def set_selected_project(self, project_name):
        if not self._select_item_visible:
            return

        self._selected_project = project_name
        if project_name is None:
            self._add_select_item()
        else:
            self._remove_select_item()

    def set_current_context_project(self, project_name):
        if project_name == self._current_context_project:
            return
        self._unset_current_context_project(self._current_context_project)
        self._current_context_project = project_name
        self._set_current_context_project(project_name)

    def _set_current_context_project(self, project_name):
        item = self._project_items.get(project_name)
        if item is None:
            return
        item.setData(True, PROJECT_IS_CURRENT_ROLE)

    def _unset_current_context_project(self, project_name):
        item = self._project_items.get(project_name)
        if item is None:
            return
        item.setData(False, PROJECT_IS_CURRENT_ROLE)

    def _add_empty_item(self):
        if self._empty_item_added:
            return
        self._empty_item_added = True
        item = self._get_empty_item()
        root_item = self.invisibleRootItem()
        root_item.appendRow(item)

    def _remove_empty_item(self):
        if not self._empty_item_added:
            return
        self._empty_item_added = False
        root_item = self.invisibleRootItem()
        item = self._get_empty_item()
        root_item.takeRow(item.row())

    def _get_empty_item(self):
        if self._empty_item is None:
            item = QtGui.QStandardItem("< No projects >")
            item.setFlags(QtCore.Qt.NoItemFlags)
            item.setData(
                ProjectItemType.EmptyItem,
                PROJECT_ITEM_TYPE
            )
            self._empty_item = item
        return self._empty_item

    def _get_pin_sep_item(self):
        if self._pin_sep_item is not None:
            return self._pin_sep_item

        item = QtGui.QStandardItem()
        item.setSizeHint(QtCore.QSize(60, 8))
        item.setData(
            ProjectItemType.PinSeparator,
            PROJECT_ITEM_TYPE
        )
        item.setFlags(QtCore.Qt.NoItemFlags)
        self._pin_sep_item = item
        return item

    def _add_pin_sep_item(self):
        if self._pin_sep_item_added:
            return
        self._pin_sep_item_added = True
        item = self._get_pin_sep_item()
        root_item = self.invisibleRootItem()
        root_item.appendRow(item)

    def _remove_pin_sep_item(self):
        if not self._pin_sep_item_added:
            return
        self._pin_sep_item_added = False
        item = self._get_pin_sep_item()
        root_item = self.invisibleRootItem()
        root_item.takeRow(item.row())

    def _add_select_item(self):
        if self._select_item_added:
            return
        self._select_item_added = True
        item = self._get_select_item()
        root_item = self.invisibleRootItem()
        root_item.appendRow(item)

    def _remove_select_item(self):
        if not self._select_item_added:
            return
        self._select_item_added = False
        root_item = self.invisibleRootItem()
        item = self._get_select_item()
        root_item.takeRow(item.row())

    def _get_select_item(self):
        if self._select_item is None:
            item = QtGui.QStandardItem("< Select project >")
            item.setEditable(False)
            item.setData(
                ProjectItemType.SelectItem,
                PROJECT_ITEM_TYPE
            )
            self._select_item = item
        return self._select_item

    def _refresh(self):
        if self._refresh_thread is not None:
            return

        self._retry_timer.stop()
        refresh_thread = RefreshThread(
            "projects", self._query_project_items
        )
        refresh_thread.refresh_finished.connect(self._refresh_finished)

        self._refresh_thread = refresh_thread
        refresh_thread.start()

    def _query_project_items(self):
        return self._controller.get_project_items(
            sender=PROJECTS_MODEL_SENDER
        )

    def _refresh_finished(self):
        refresh_thread = self._refresh_thread
        self._refresh_thread = None
        result = refresh_thread.get_result()
        # Result is 'None' while the controller is already refreshing
        #   projects in another thread
        if refresh_thread.failed or result is None:
            idx = min(self._retries, len(_REFRESH_RETRY_DELAYS) - 1)
            self._retries += 1
            self._retry_timer.start(_REFRESH_RETRY_DELAYS[idx])
            return

        self._retries = 0
        self._fill_items(result)
        self.refreshed.emit()

    def _fill_items(self, project_items: list[ProjectItem]):
        new_project_names = {
            project_item.name
            for project_item in project_items
        }

        # Handle "Select item" visibility
        if self._select_item_visible:
            # Add select project. if previously selected project is not in
            #   project items
            if self._selected_project not in new_project_names:
                self._add_select_item()
            else:
                self._remove_select_item()

        root_item = self.invisibleRootItem()

        items_to_remove = set(self._project_items.keys()) - new_project_names
        for project_name in items_to_remove:
            item = self._project_items.pop(project_name)
            root_item.takeRow(item.row())

        new_items = []
        pinned_values = set()
        for project_item in project_items:
            project_name = project_item.name
            item = self._project_items.get(project_name)
            if item is None:
                item = QtGui.QStandardItem()
                item.setData(
                    ProjectItemType.ProjectItem,
                    PROJECT_ITEM_TYPE
                )
                item.setEditable(False)
                new_items.append(item)
            icon = get_qt_icon(project_item.icon)
            item.setData(project_name, QtCore.Qt.DisplayRole)
            item.setData(icon, QtCore.Qt.DecorationRole)
            item.setData(project_name, PROJECT_NAME_ROLE)
            item.setData(project_item.active, PROJECT_IS_ACTIVE_ROLE)
            item.setData(project_item.is_library, PROJECT_IS_LIBRARY_ROLE)
            item.setData(project_item.is_pinned, PROJECT_IS_PINNED_ROLE)
            is_current = project_name == self._current_context_project
            item.setData(is_current, PROJECT_IS_CURRENT_ROLE)
            pinned_values.add(project_item.is_pinned)
            self._project_items[project_name] = item

        self._has_pinned_projects = True in pinned_values
        self._set_current_context_project(self._current_context_project)

        if new_items:
            root_item.appendRows(new_items)

        if self.has_content():
            # Make sure "No projects" item is removed
            self._remove_empty_item()
            if len(pinned_values) == 2:
                self._add_pin_sep_item()
            else:
                self._remove_pin_sep_item()
        else:
            # Keep only "No projects" item
            self._add_empty_item()
            self._remove_select_item()


class ProjectSortFilterProxy(QtCore.QSortFilterProxyModel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._filter_inactive = True
        self._filter_standard = False
        self._filter_library = False
        # Disable case sensitivity
        self.setSortCaseSensitivity(QtCore.Qt.CaseInsensitive)
        self.setFilterCaseSensitivity(QtCore.Qt.CaseInsensitive)

    def lessThan(self, left_index, right_index):
        # Current project always on top
        if left_index.data(PROJECT_IS_CURRENT_ROLE):
            return True
        if right_index.data(PROJECT_IS_CURRENT_ROLE):
            return False

        left_item_type = left_index.data(PROJECT_ITEM_TYPE)
        right_item_type = right_index.data(PROJECT_ITEM_TYPE)
        left_is_pinned = left_index.data(PROJECT_IS_PINNED_ROLE)
        right_is_pinned = right_index.data(PROJECT_IS_PINNED_ROLE)
        if left_item_type != right_item_type:
            if left_item_type == ProjectItemType.SelectItem:
                return True

            if right_item_type == ProjectItemType.SelectItem:
                return False

            if left_item_type == ProjectItemType.PinSeparator:
                return not right_is_pinned

            if right_item_type == ProjectItemType.PinSeparator:
                return left_is_pinned
            return right_item_type == ProjectItemType.ProjectItem

        # Non project items should be on top
        l_project_name = left_index.data(PROJECT_NAME_ROLE)
        r_project_name = right_index.data(PROJECT_NAME_ROLE)
        if l_project_name is None:
            return True
        if r_project_name is None:
            return False

        # Move inactive projects to the end
        left_is_active = left_index.data(PROJECT_IS_ACTIVE_ROLE)
        right_is_active = right_index.data(PROJECT_IS_ACTIVE_ROLE)
        if right_is_active != left_is_active:
            return left_is_active

        left_is_pinned = left_index.data(PROJECT_IS_PINNED_ROLE)
        right_is_pinned = right_index.data(PROJECT_IS_PINNED_ROLE)
        if left_is_pinned != right_is_pinned:
            return left_is_pinned

        return super().lessThan(left_index, right_index)

    def filterAcceptsRow(self, source_row, source_parent):
        index = self.sourceModel().index(source_row, 0, source_parent)
        project_name = index.data(PROJECT_NAME_ROLE)
        if project_name is None:
            return True

        # Make sure current project is visible
        if index.data(PROJECT_IS_CURRENT_ROLE):
            return True

        default = super().filterAcceptsRow(source_row, source_parent)
        if not default:
            return default

        string_pattern = self.filterRegularExpression().pattern()
        if (
            string_pattern
            and string_pattern.lower() not in project_name.lower()
        ):
            return False

        if (
            self._filter_inactive
            and not index.data(PROJECT_IS_ACTIVE_ROLE)
        ):
            return False

        if (
            self._filter_standard
            and not index.data(PROJECT_IS_LIBRARY_ROLE)
        ):
            return False

        if (
            self._filter_library
            and index.data(PROJECT_IS_LIBRARY_ROLE)
        ):
            return False
        return self._custom_index_filter(index)

    def _custom_index_filter(self, index):
        return True

    def is_active_filter_enabled(self):
        return self._filter_inactive

    def set_active_filter_enabled(self, enabled):
        if self._filter_inactive == enabled:
            return
        self._filter_inactive = enabled
        self.invalidateFilter()

    def set_library_filter_enabled(self, enabled):
        if self._filter_library == enabled:
            return
        self._filter_library = enabled
        self.invalidateFilter()

    def set_standard_filter_enabled(self, enabled):
        if self._filter_standard == enabled:
            return
        self._filter_standard = enabled
        self.invalidateFilter()


class _ProjectsPinMixin:
    """Mixin class that provides pin icon and thumbnail painting.

    The pin icon is painted on the far right of a project item, the
    project thumbnail on the left side of the pin icon.
    """
    # Space between the pin icon and right side of the item
    _pin_margin = 6

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pin_icon = None
        self._pin_space_reserved = False
        self._thumbnails_painter: Optional[EntityThumbnailsPainter] = None

    def set_thumbnails_painter(
        self, thumbnails_painter: Optional[EntityThumbnailsPainter]
    ) -> None:
        self._thumbnails_painter = thumbnails_painter

    def set_pin_space_reserved(self, reserved: bool) -> None:
        """Keep space for the pin icon free in all project items.

        Thumbnails of pinned and not pinned projects are then painted at
        the same horizontal position.
        """
        self._pin_space_reserved = reserved

    def _get_pin_width(
        self, option: QtWidgets.QStyleOptionViewItem
    ) -> int:
        return option.decorationSize.width() + self._pin_margin

    def _get_thumbnail_item_rect(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
    ) -> QtCore.QRect:
        """Rectangle of the item without the space for the pin icon."""
        rect = QtCore.QRect(option.rect)
        if self._pin_space_reserved or index.data(PROJECT_IS_PINNED_ROLE):
            rect.setRight(rect.right() - self._get_pin_width(option))
        return rect

    def _get_reserved_right_width(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
    ) -> int:
        """Project name is elided before the thumbnail and the pin icon."""
        width = 0
        if index.data(PROJECT_IS_PINNED_ROLE):
            width = self._get_pin_width(option)

        if self._thumbnails_painter is not None:
            item_rect = self._get_thumbnail_item_rect(option, index)
            thumbnail_width = self._thumbnails_painter.get_reserved_width(
                item_rect, index
            )
            if thumbnail_width:
                width = (
                    option.rect.right() - item_rect.right() + thumbnail_width
                )
        return width

    def _paint_thumbnail(
        self,
        painter: QtGui.QPainter,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
    ) -> None:
        """Paint project thumbnail, is requested if is not loaded yet."""
        if self._thumbnails_painter is None:
            return
        self._thumbnails_painter.paint(
            painter, self._get_thumbnail_item_rect(option, index), index
        )

    def _paint_pin_icon(self, painter, option, index):
        """Paint pin icon for pinned projects."""
        is_pinned = index.data(PROJECT_IS_PINNED_ROLE)
        if not is_pinned:
            return

        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        pin_icon = self._get_pin_icon()
        icon_size = option.decorationSize
        # Position pin icon on the right side of the row, vertically centered
        pin_rect = QtCore.QRect(
            option.rect.right() - icon_size.width() - self._pin_margin,
            option.rect.center().y() - icon_size.height() // 2,
            icon_size.width(),
            icon_size.height(),
        )
        mode = (
            QtGui.QIcon.Mode.Normal
            if option.state & QtWidgets.QStyle.StateFlag.State_Enabled
            else QtGui.QIcon.Mode.Disabled
        )
        pin_icon.paint(
            painter,
            pin_rect,
            QtCore.Qt.AlignmentFlag.AlignCenter,
            mode,
        )
        painter.restore()

    def _paint_separator(
        self,
        painter: QtGui.QPainter,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex | QtCore.QPersistentModelIndex,
        bg_color: QtGui.QColor | None,
    ) -> None:
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        # NOTE: Background is drawn because AYMenu view background has
        #   different color from items color.
        # If that will change we can reduce this to just draw the line.
        if bg_color is None:
            bg_color = opt.palette.color(
                QtGui.QPalette.ColorGroup.Active,
                QtGui.QPalette.ColorRole.Window,
            )
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(bg_color)
        painter.drawRect(option.rect)

        pen = QtGui.QPen()
        color = opt.palette.color(
            QtGui.QPalette.Disabled, QtGui.QPalette.Text
        )
        color.setAlphaF(0.25)
        pen.setColor(color)
        pen.setWidth(1)
        painter.setPen(pen)

        bottom = option.rect.bottom() - 3
        l_point = QtCore.QPoint(option.rect.left() + 5, bottom)
        r_point = QtCore.QPoint(option.rect.right() - 5, bottom)
        painter.drawLine(l_point, r_point)

    def _get_pin_icon(self):
        if self._pin_icon is None:
            self._pin_icon = get_qt_icon(MaterialSymbolsIcon("keep"))
        return self._pin_icon


class ProjectsTreeDelegate(_ProjectsPinMixin, TreeViewItemDelegate):
    """Tree view delegate with pin icon and thumbnail support."""

    def paint(self, painter, option, index):
        """Paint tree item with pin icon for pinned projects."""
        item_type = index.data(PROJECT_ITEM_TYPE)
        if item_type == ProjectItemType.PinSeparator:
            self._paint_separator(
                painter, option, index, QtCore.Qt.transparent
            )
            return
        super().paint(painter, option, index)
        self._paint_thumbnail(painter, option, index)
        self._paint_pin_icon(painter, option, index)


class ProjectsComboBoxDelegate(_ProjectsPinMixin, ComboBoxItemDelegate):
    """Combobox delegate with pin icon and thumbnail support."""

    def paint(self, painter, option, index):
        """Paint combobox item with pin icon for pinned projects."""
        item_type = index.data(PROJECT_ITEM_TYPE)
        if item_type == ProjectItemType.PinSeparator:
            cb = self.parent()
            # Menu background from the AYON style JSON
            menu_bg = None
            if self._style_model:
                cb_style = self._style_model.get_style("QComboBox")
                cb_style.set_context(cb)
                menu_bg = QtGui.QColor(
                    cb_style.get("menu-background-color", "#1c2026")
                )
            self._paint_separator(painter, option, index, menu_bg)
            return
        super().paint(painter, option, index)
        self._paint_thumbnail(painter, option, index)
        self._paint_pin_icon(painter, option, index)


class ProjectsCombobox(QtWidgets.QWidget):
    refreshed = QtCore.Signal()
    selection_changed = QtCore.Signal(str)

    def __init__(
        self,
        controller: AbstractProjectController,
        parent: QtWidgets.QWidget,
        handle_expected_selection: bool = False,
        variant: AYComboBox.Variants = AYComboBox.Variants.Low,
    ):
        super().__init__(parent)

        projects_combobox = AYComboBox(self, variant=variant)
        projects_model = ProjectsQtModel(controller)
        projects_proxy_model = ProjectSortFilterProxy()
        projects_proxy_model.setSourceModel(projects_model)

        # Set custom delegate for combobox items
        ayon_style = get_ayon_style()
        combobox_delegate = ProjectsComboBoxDelegate(
            parent=projects_combobox.view(),
            style_model=ayon_style.model
        )
        projects_combobox.setItemDelegate(combobox_delegate)

        projects_combobox.setModel(projects_proxy_model)

        # Thumbnails are painted in the popup on the left side of pin icon,
        #   they are requested when the popup is shown for the first time
        thumbnails_painter, project_thumbnails = _create_thumbnails_painter(
            projects_combobox.view(), controller
        )
        combobox_delegate.set_thumbnails_painter(thumbnails_painter)

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(projects_combobox, 1)

        projects_model.refreshed.connect(self._on_model_refresh)

        controller.register_event_callback(
            "projects.refresh.finished",
            self._on_projects_refresh_finished
        )
        controller.register_event_callback(
            "controller.refresh.finished",
            self._on_controller_refresh
        )
        controller.register_event_callback(
            "expected_selection_changed",
            self._on_expected_selection_change
        )

        projects_combobox.currentIndexChanged.connect(
            self._on_current_index_changed
        )

        self._controller = controller
        self._listen_selection_change = True
        self._select_item_visible = False

        self._handle_expected_selection = handle_expected_selection
        self._expected_selection = None

        self._projects_combobox = projects_combobox
        self._combobox_delegate = combobox_delegate
        self._projects_model = projects_model
        self._projects_proxy_model = projects_proxy_model
        self._thumbnails_painter = thumbnails_painter
        self._project_thumbnails = project_thumbnails

    def refresh(self):
        self._projects_model.refresh()

    def set_thumbnails_visible(self, visible: bool):
        """Show or hide project thumbnails in the popup.

        Thumbnails are visible by default.
        """
        self._thumbnails_painter.set_enabled(visible)

    def set_selection(self, project_name: str):
        """Set selection to a given project.

        Selection change is ignored if project is not found.

        Args:
            project_name (str): Name of project.

        Returns:
            bool: True if selection was changed, False otherwise. NOTE:
                Selection may not be changed if project is not found, or if
                project is already selected.

        """
        idx = self._projects_combobox.findData(
            project_name, PROJECT_NAME_ROLE)
        if idx < 0:
            return False
        if idx != self._projects_combobox.currentIndex():
            self._projects_combobox.setCurrentIndex(idx)
            return True
        return False

    def set_listen_to_selection_change(self, listen: bool):
        """Disable listening to changes of the selection.

        Because combobox is triggering selection change when it's model
        is refreshed, it's necessary to disable listening to selection for
        some cases, e.g. when is on a different page of UI and should be just
        refreshed.

        Args:
            listen (bool): Enable or disable listening to selection changes.
        """

        self._listen_selection_change = listen

    def get_selected_project_name(self):
        """Name of selected project.

        Returns:
            Union[str, None]: Name of selected project, or None if no project
        """

        idx = self._projects_combobox.currentIndex()
        if idx < 0:
            return None
        return self._projects_combobox.itemData(idx, PROJECT_NAME_ROLE)

    def set_current_context_project(self, project_name: str):
        self._projects_model.set_current_context_project(project_name)
        self._projects_proxy_model.invalidateFilter()

    def set_select_item_visible(self, visible: bool):
        self._select_item_visible = visible
        self._projects_model.set_select_item_visible(visible)
        self._update_select_item_visiblity()

    def is_active_filter_enabled(self):
        return self._projects_proxy_model.is_active_filter_enabled()

    def set_active_filter_enabled(self, enabled):
        return self._projects_proxy_model.set_active_filter_enabled(enabled)

    def set_standard_filter_enabled(self, enabled):
        return self._projects_proxy_model.set_standard_filter_enabled(enabled)

    def set_library_filter_enabled(self, enabled):
        return self._projects_proxy_model.set_library_filter_enabled(enabled)

    def _update_select_item_visiblity(self, **kwargs):
        if not self._select_item_visible:
            return
        if "project_name" not in kwargs:
            project_name = self.get_selected_project_name()
        else:
            project_name = kwargs.get("project_name")

        # Hide the item if a project is selected
        self._projects_model.set_selected_project(project_name)

    def _on_current_index_changed(self, idx):
        if not self._listen_selection_change:
            return
        project_name = self._projects_combobox.itemData(
            idx, PROJECT_NAME_ROLE)
        self._update_select_item_visiblity(project_name=project_name)
        self._controller.set_selected_project(project_name)
        self.selection_changed.emit(project_name or "")

    def _on_model_refresh(self):
        self._projects_proxy_model.sort(0)
        self._projects_proxy_model.invalidateFilter()
        self._combobox_delegate.set_pin_space_reserved(
            self._projects_model.has_pinned_projects()
        )
        if self._project_thumbnails is not None:
            # Controller would reset its thumbnails on refresh
            self._project_thumbnails.reset()
        self._thumbnails_painter.set_outdated()
        if self._expected_selection:
            self._set_expected_selection()
        self._update_select_item_visiblity()
        self.refreshed.emit()

    def _on_projects_refresh_finished(self, event):
        if event["sender"] != PROJECTS_MODEL_SENDER:
            self._projects_model.refresh()

    def _on_controller_refresh(self):
        self._update_expected_selection()

    # Expected selection handling
    def _on_expected_selection_change(self, event):
        self._update_expected_selection(event.data)

    def _set_expected_selection(self):
        if not self._handle_expected_selection:
            return
        project_name = self._expected_selection
        if project_name is not None:
            if project_name != self.get_selected_project_name():
                self.set_selection(project_name)
            else:
                # Fake project change
                self._on_current_index_changed(
                    self._projects_combobox.currentIndex()
                )

        self._controller.expected_project_selected(project_name)

    def _update_expected_selection(self, expected_data=None):
        if not self._handle_expected_selection:
            return
        if expected_data is None:
            expected_data = self._controller.get_expected_selection_data()

        project_data = expected_data.get("project")
        if (
            not project_data
            or not project_data["current"]
            or project_data["selected"]
        ):
            return
        self._expected_selection = project_data["name"]
        if not self._projects_model.is_refreshing:
            self._set_expected_selection()


class ProjectsWidget(QtWidgets.QWidget):
    """Projects widget showing projects in list.

    Warnings:
        This widget does not support expected selection handling.

    """
    refreshed = QtCore.Signal()
    selection_changed = QtCore.Signal(str)
    double_clicked = QtCore.Signal()

    def __init__(
        self,
        controller: AbstractProjectController,
        parent: Optional[QtWidgets.QWidget] = None
    ):
        super().__init__(parent=parent)

        projects_view = AYTreeView(self)
        projects_view.setIndentation(0)
        projects_view.setHeaderHidden(True)
        projects_view.setSelectionMode(
            AYTreeView.SelectionMode.SingleSelection
        )

        # Set custom delegate for tree view items
        ayon_style = get_ayon_style()
        projects_delegate = ProjectsTreeDelegate(
            parent=projects_view,
            style_model=ayon_style.model,
            variant=projects_view._variant_str
        )
        projects_view.setItemDelegate(projects_delegate)

        # Thumbnails are painted on the left side of pin icon
        thumbnails_painter, project_thumbnails = _create_thumbnails_painter(
            projects_view, controller
        )
        projects_delegate.set_thumbnails_painter(thumbnails_painter)
        view_preferences = ViewPreferences(
            projects_view,
            controller,
            "projects",
            thumbnails_painter=thumbnails_painter,
            delegates=(projects_delegate,),
        )

        projects_model = ProjectsQtModel(controller)
        projects_proxy_model = ProjectSortFilterProxy()
        projects_proxy_model.setSourceModel(projects_model)
        projects_view.setModel(projects_proxy_model)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(projects_view, 1)

        projects_view.selection_changed.connect(
            self._on_selection_change
        )
        projects_view.double_clicked.connect(self.double_clicked)
        projects_model.refreshed.connect(self._on_model_refresh)

        controller.register_event_callback(
            "projects.refresh.finished",
            self._on_projects_refresh_finished
        )

        self._controller = controller

        self._projects_view = projects_view
        self._projects_model = projects_model
        self._projects_proxy_model = projects_proxy_model
        self._projects_delegate = projects_delegate
        self._thumbnails_painter = thumbnails_painter
        self._project_thumbnails = project_thumbnails
        self._view_preferences = view_preferences

    def refresh(self):
        self._projects_model.refresh()

    def set_thumbnails_visible(self, visible: bool):
        """Show or hide project thumbnails.

        Thumbnails are visible by default.
        """
        self._thumbnails_painter.set_enabled(visible)

    def has_content(self) -> bool:
        """Model has at least one project.

        Returns:
             bool: True if there is any content in the model.

        """
        return self._projects_model.has_content()

    def set_name_filter(self, text: str):
        self._projects_proxy_model.setFilterFixedString(text)

    def get_selected_project(self) -> Optional[str]:
        selection_model = self._projects_view.selectionModel()
        for index in selection_model.selectedIndexes():
            project_name = index.data(PROJECT_NAME_ROLE)
            if project_name:
                return project_name
        return None

    def set_selected_project(self, project_name: Optional[str]):
        if project_name is None:
            self._projects_view.clearSelection()
            self._projects_view.setCurrentIndex(QtCore.QModelIndex())
            return

        index = self._projects_model.get_index_by_project_name(project_name)
        if not index.isValid():
            return
        proxy_index = self._projects_proxy_model.mapFromSource(index)
        if proxy_index.isValid():
            selection_model = self._projects_view.selectionModel()
            selection_model.setCurrentIndex(
                proxy_index,
                QtCore.QItemSelectionModel.SelectCurrent
            )

    def _on_model_refresh(self):
        self._projects_proxy_model.sort(0)
        self._projects_proxy_model.invalidateFilter()
        self._projects_delegate.set_pin_space_reserved(
            self._projects_model.has_pinned_projects()
        )
        if self._project_thumbnails is not None:
            # Controller would reset its thumbnails on refresh
            self._project_thumbnails.reset()
        self._thumbnails_painter.set_outdated()
        self.refreshed.emit()

    def _on_selection_change(self, new_selection, _old_selection):
        project_name = None
        for index in new_selection.indexes():
            name = index.data(PROJECT_NAME_ROLE)
            if name:
                project_name = name
                break
        self.selection_changed.emit(project_name or "")
        self._controller.set_selected_project(project_name)

    def _on_projects_refresh_finished(self, event):
        if event["sender"] != PROJECTS_MODEL_SENDER:
            self._projects_model.refresh()
