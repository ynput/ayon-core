from __future__ import annotations

import collections
import logging
from dataclasses import dataclass
from typing import Any

try:
    import commonmark
except Exception:
    commonmark = None

from qtmaterialsymbols import get_icon
from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.style import get_objected_colors
from ayon_core.pipeline.publish.report import (
    PublishReport,
    PublishInstanceInfo,
    ReportLog,
    LogsSummary,
    CONTEXT_ID,
)
from ayon_core.tools.utils import (
    ClickableFrame,
    ExpandingTextEdit,
    ClassicExpandBtn,
    paint_image_with_color,
    SeparatorWidget,
    set_style_property,
)
from ayon_core.tools.utils.lib import html_escape
from ayon_core.tools.publisher.abstract import (
    AbstractPublisherFrontend,
    UIPublishErrorReport,
    UIFailInfo,
)
from ayon_core.tools.publisher.constants import (
    INSTANCE_ID_ROLE,
    CONTEXT_LABEL,
)

from ayon_core.ui.components import AYButton, AYFrame, AYLabel
from ayon_core.ui.style_types import get_ayon_style

from .widgets import (
    CardFrame,
    IconValuePixmapLabel,
    get_creator_qt_icon,
    parse_icon_def,
)
from .icons import (
    get_image,
)

LOG_DEBUG_VISIBLE = 1 << 0
LOG_INFO_VISIBLE = 1 << 1
LOG_WARNING_VISIBLE = 1 << 2
LOG_ERROR_VISIBLE = 1 << 3
LOG_CRITICAL_VISIBLE = 1 << 4
ERROR_VISIBLE = 1 << 5
INFO_VISIBLE = 1 << 6
LOG_LEVEL_TO_FLAG = {
    10: LOG_DEBUG_VISIBLE,
    20: LOG_INFO_VISIBLE,
    30: LOG_WARNING_VISIBLE,
    40: LOG_ERROR_VISIBLE,
    50: LOG_CRITICAL_VISIBLE,
}


@dataclass
class ReportLogWrap:
    log: ReportLog
    instance_id: str
    plugin_id: str


class VerticalScrollArea(QtWidgets.QScrollArea):
    """Scroll area for publish error titles.

    The biggest difference is that the scroll area has scroll bar on left side
    and resize of content will also resize scrollarea itself.

    Resize if deferred by 100ms because at the moment of resize are not yet
    propagated sizes and visibility of scroll bars.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.setLayoutDirection(QtCore.Qt.RightToLeft)

        self.setObjectName("PublisherVerticalScrollArea")

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        # Background of scrollbar will be transparent
        scrollbar_bg = self.verticalScrollBar().parent()
        if scrollbar_bg:
            scrollbar_bg.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setViewportMargins(0, 0, 0, 0)

        self.verticalScrollBar().installEventFilter(self)

        # Timer with 100ms offset after changing size
        size_changed_timer = QtCore.QTimer()
        size_changed_timer.setInterval(100)
        size_changed_timer.setSingleShot(True)

        size_changed_timer.timeout.connect(self._on_timer_timeout)
        self._size_changed_timer = size_changed_timer

    def setVerticalScrollBar(self, widget):
        old_widget = self.verticalScrollBar()
        if old_widget:
            old_widget.removeEventFilter(self)

        super().setVerticalScrollBar(widget)
        if widget:
            widget.installEventFilter(self)

    def setWidget(self, widget):
        old_widget = self.widget()
        if old_widget:
            old_widget.removeEventFilter(self)

        super().setWidget(widget)
        if widget:
            widget.installEventFilter(self)

    def _on_timer_timeout(self):
        width = self.widget().width()
        if self.verticalScrollBar().isVisible():
            width += self.verticalScrollBar().width()
        self.setMinimumWidth(width)

    def eventFilter(self, obj, event):
        if (
            event.type() == QtCore.QEvent.Resize
            and (obj is self.widget() or obj is self.verticalScrollBar())
        ):
            self._size_changed_timer.start()
        return super().eventFilter(obj, event)


# --- Publish actions widget ---
class ActionButton(AYButton):
    """Plugin's action callback button.

    Action may have label or icon or both.

    Args:
        plugin_action_item (UIPublishPluginActionItem): Action item that can be
            triggered by its id.
        primary (bool): Action is the main way to fix the issue.
    """

    action_clicked = QtCore.Signal(str, str)

    def __init__(self, plugin_action_item, primary, parent):
        variant = AYButton.Variants.Surface
        if primary:
            variant = AYButton.Variants.Filled
        super().__init__(
            plugin_action_item.label, parent, variant=variant
        )

        self.plugin_action_item = plugin_action_item

        self._icon_image = None
        pixmap = parse_icon_def(plugin_action_item.icon, 64, 64)
        if pixmap is not None:
            self._icon_image = pixmap.toImage()
            self.setIcon(self.get_icon(self._icon_color))

        self.clicked.connect(self._on_click)

    def get_icon(self, color: str) -> QtGui.QIcon:
        """Icon of the action painted with the color."""
        if self._icon_image is None:
            return QtGui.QIcon()
        return QtGui.QIcon(
            paint_image_with_color(self._icon_image, QtGui.QColor(color))
        )

    def _on_click(self):
        self.action_clicked.emit(
            self.plugin_action_item.plugin_id,
            self.plugin_action_item.action_id
        )


class PublishActionsWidget(QtWidgets.QFrame):
    """Wrapper widget for plugin actions.

    Change actions based on selected publish error. Actions can be
        collapsed into one menu button when they do not fit.
    """
    action_started = QtCore.Signal(str)

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        menu_btn = AYButton("Actions", self, icon="more_vert")
        menu_btn.setVisible(False)

        content_layout = QtWidgets.QHBoxLayout(self)
        content_layout.setSpacing(6)
        content_layout.setContentsMargins(0, 0, 0, 0)
        # Size hints are based on all buttons, not only on the visible ones
        content_layout.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        content_layout.addWidget(menu_btn)

        menu_btn.clicked.connect(self._on_menu_btn_click)

        self._controller: AbstractPublisherFrontend = controller
        self._content_layout = content_layout
        self._menu_btn = menu_btn
        self._buttons: list[ActionButton] = []
        self._collapsed = False

        self._actions_mapping = {}

        self._visible_mode = True

    def full_width(self) -> int:
        """Width needed to show all action buttons."""
        spacing = self._content_layout.spacing()
        return sum(
            button.sizeHint().width() + spacing for button in self._buttons
        ) - spacing

    def set_collapsed(self, collapsed: bool) -> None:
        if collapsed is self._collapsed:
            return
        self._collapsed = collapsed
        self._update_buttons_visibility()
        self.updateGeometry()

    def sizeHint(self) -> QtCore.QSize:
        hint = self._menu_btn.sizeHint()
        if self._buttons and not self._collapsed:
            hint.setWidth(self.full_width())
        return hint

    def minimumSizeHint(self) -> QtCore.QSize:
        # Parent can make it narrower, then it should collapse the actions
        return self._menu_btn.sizeHint()

    def _update_buttons_visibility(self) -> None:
        for button in self._buttons:
            button.setVisible(not self._collapsed)
        self._menu_btn.setVisible(self._collapsed and bool(self._buttons))

    def _on_menu_btn_click(self) -> None:
        self.show_actions_menu(
            self._menu_btn.mapToGlobal(
                QtCore.QPoint(0, self._menu_btn.height())
            )
        )

    def _update_visibility(self):
        self.setVisible(self._visible_mode and bool(self._buttons))

    def set_visible_mode(self, visible):
        if self._visible_mode is visible:
            return
        self._visible_mode = visible
        self._update_visibility()

    def _clear(self):
        """Remove actions from widget."""
        for button in self._buttons:
            self._content_layout.removeWidget(button)
            button.setVisible(False)
            button.deleteLater()
        self._buttons = []
        self._actions_mapping = {}

    def set_error_info(self, error_info):
        """Set selected plugin and show it's actions.

        Clears current actions from widget and recreate them from the plugin.

        Args:
            Dict[str, Any]: Object holding error items, title and possible
                actions to run.
        """

        self._clear()

        if not error_info:
            self.setVisible(False)
            return

        plugin_action_items = [
            plugin_action_item
            for plugin_action_item in error_info.plugin_action_items
            if (
                plugin_action_item.active
                and plugin_action_item.on_filter in ("failed", "all")
            )
        ]
        repair_ids = {
            plugin_action_item.action_id
            for plugin_action_item in plugin_action_items
            if plugin_action_item.label.lower().startswith("repair")
        }
        for plugin_action_item in plugin_action_items:
            action_id = plugin_action_item.action_id
            self._actions_mapping[action_id] = plugin_action_item

            primary = len(repair_ids) == 1 and action_id in repair_ids
            action_btn = ActionButton(plugin_action_item, primary, self)
            action_btn.action_clicked.connect(self._on_action_click)
            # Primary action is the last one, the menu button is after it
            index = len(self._buttons) if primary else 0
            self._content_layout.insertWidget(index, action_btn)
            self._buttons.insert(index, action_btn)

        self._update_buttons_visibility()
        self._update_visibility()
        self.updateGeometry()

    def _set_buttons_enabled(self, enabled: bool) -> None:
        for button in self._buttons:
            button.setEnabled(enabled)
        self._menu_btn.setEnabled(enabled)

    def _on_action_click(self, plugin_id, action_id):
        action_item = self._actions_mapping[action_id]
        self._set_buttons_enabled(False)
        self.action_started.emit(action_item.label)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self._controller.run_action(plugin_id, action_id)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            self._set_buttons_enabled(True)

    def show_actions_menu(self, global_pos: QtCore.QPoint) -> None:
        """Show actions of the selected issue as context menu."""
        buttons = self._buttons
        if not buttons:
            return

        menu = QtWidgets.QMenu(self)
        icon_color = get_ayon_style().model.palette()[
            "--md-sys-color-on-surface-dark"
        ]
        # Primary action is the last button, it is first in the menu
        for button in reversed(buttons):
            action = menu.addAction(
                button.get_icon(icon_color), button.text()
            )
            action.triggered.connect(button.click)
        menu.exec_(global_pos)
        menu.deleteLater()


class ActionResultWidget(AYFrame):
    """Running state and logs of the last action run on a plugin.

    Action can do anything, so it only tells that it ran, how it ended and
        what it logged. Logs take height of their content up to a few lines.

    ┌──────────────────────────────────────────────────┐
    │ <icon> Repair  finished · 25 ms          [⧉] [×] │
    │ • log message                                    │
    │ ──────────────────────────────────────────────── │
    │ The issue shows the result of the last ...       │
    └──────────────────────────────────────────────────┘
    """
    close_requested = QtCore.Signal()
    max_log_lines = 8

    def __init__(self, parent: QtWidgets.QWidget):
        super().__init__(parent, variant=AYFrame.Variants.Popover)

        palette = get_ayon_style().model.palette()
        self._neutral_color = palette["--md-sys-color-on-surface-variant-dark"]
        self._warning_color = _get_status_color("warning")
        self._error_color = _get_status_color("crash")

        header_widget = QtWidgets.QWidget(self)
        icon_label = AYLabel(
            parent=header_widget,
            icon="hourglass_top",
            icon_size=18,
            icon_color=self._neutral_color,
        )
        title_label = AYLabel(parent=header_widget, bold=True)
        status_label = AYLabel(parent=header_widget, dim=True)
        copy_btn = AYButton(
            header_widget,
            variant=AYButton.Variants.Nav_Small,
            icon="content_copy",
            icon_size=18,
            tooltip="Copy logs",
        )
        close_btn = AYButton(
            header_widget,
            variant=AYButton.Variants.Nav_Small,
            icon="close",
            icon_size=18,
            tooltip="Hide result of the action",
        )
        header_layout = QtWidgets.QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)
        header_layout.addWidget(icon_label, 0)
        header_layout.addWidget(title_label, 0)
        header_layout.addWidget(status_label, 0)
        header_layout.addStretch(1)
        header_layout.addWidget(copy_btn, 0)
        header_layout.addWidget(close_btn, 0)

        logs_scroll = QtWidgets.QScrollArea(self)
        logs_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        logs_scroll.setWidgetResizable(True)
        logs_scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarAlwaysOff
        )
        logs_scroll.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        logs_scroll.viewport().setAttribute(
            QtCore.Qt.WA_TranslucentBackground
        )
        logs_label = _make_wrapped_label(logs_scroll, False, 0)
        logs_label.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        logs_label.setTextFormat(QtCore.Qt.RichText)
        logs_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        logs_label.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        logs_scroll.setWidget(logs_label)

        # Hint is not part of the logs
        separator_widget = SeparatorWidget(1, parent=self)
        hint_label = _make_wrapped_label(self, False, 0)
        set_style_property(hint_label, "dim", "1")
        hint_label.setText(
            "The issue shows the result of the last validation."
            " Reset and validate to check it again."
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(header_widget, 0)
        layout.addWidget(logs_scroll, 0)
        layout.addWidget(separator_widget, 0)
        layout.addWidget(hint_label, 0)

        copy_btn.clicked.connect(self._on_copy)
        close_btn.clicked.connect(self.close_requested)

        self.setVisible(False)

        self._icon_label = icon_label
        self._title_label = title_label
        self._status_label = status_label
        self._copy_btn = copy_btn
        self._close_btn = close_btn
        self._logs_scroll = logs_scroll
        self._logs_label = logs_label
        self._separator_widget = separator_widget
        self._hint_label = hint_label
        self._logs_text = ""

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_logs_height()

    def set_running(self, label: str) -> None:
        self._icon_label.set_icon("hourglass_top", self._neutral_color)
        self._title_label.setText(label)
        self._status_label.setText("running...")
        self._set_logs("", "")
        self._close_btn.setVisible(False)
        self._hint_label.setVisible(False)
        self.setVisible(True)

    def set_result(self, result: dict[str, Any] | None) -> None:
        """Show data of 'publish.action.finished' event."""
        if result is None:
            self.setVisible(False)
            return

        duration = result["duration"]
        if duration < 1.0:
            duration_text = f"{duration * 1000:.0f} ms"
        else:
            duration_text = f"{duration:.1f} s"

        if result["success"]:
            self._icon_label.set_icon("check", self._neutral_color)
            self._status_label.setText(f"finished \u00b7 {duration_text}")
        else:
            self._icon_label.set_icon("error", self._error_color)
            self._status_label.setText(f"failed \u00b7 {duration_text}")
        self._title_label.setText(result["label"])

        lines = []
        messages = []
        for log in result["logs"]:
            messages.append(log["message"])
            line = html_escape(log["message"]).replace("\n", "<br>")
            levelno = log["levelno"] or 0
            color = None
            if levelno >= logging.ERROR:
                color = self._error_color
            elif levelno >= logging.WARNING:
                color = self._warning_color
            if color:
                line = f'<span style="color:{color}">{line}</span>'
            lines.append(f"\u2022 {line}")
        self._set_logs("<br>".join(lines), "\n".join(messages))
        self._close_btn.setVisible(True)
        self._hint_label.setVisible(True)
        self.setVisible(True)

    def _set_logs(self, html: str, text: str) -> None:
        self._logs_text = text
        self._logs_label.setText(html)
        self._logs_scroll.setVisible(bool(text))
        self._separator_widget.setVisible(bool(text))
        self._copy_btn.setVisible(bool(text))
        self._update_logs_height()

    def _update_logs_height(self) -> None:
        label = self._logs_label
        max_height = label.fontMetrics().lineSpacing() * self.max_log_lines
        # Width without scrollbar, it is shown only when content is higher
        content_height = label.heightForWidth(self._logs_scroll.width())
        self._logs_scroll.setFixedHeight(min(content_height, max_height))

    def _on_copy(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self._logs_text)


# --- Publish error titles ---
class PublishErrorInstanceList(QtWidgets.QListView):
    """List of publish instances that caused a publish error.

    Instances are collected per plugin's publish error title.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.setObjectName("PublishErrorInstanceList")
        self.setIconSize(QtCore.QSize(16, 16))
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.viewport().setAttribute(QtCore.Qt.WA_TranslucentBackground)

        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)

    def minimumSizeHint(self):
        return self.sizeHint()

    def sizeHint(self):
        result = super().sizeHint()
        row_count = self.model().rowCount()
        height = 0
        if row_count > 0:
            height = self.sizeHintForRow(0) * row_count
        result.setHeight(height)
        return result


class PublishErrorTitleWidget(QtWidgets.QWidget):
    """Title of publish error.

    Widget is used as radio button so requires clickable functionality and
    changing style on selection/deselection.

    Has toggle button to show/hide instances on which publish error happened
    if there is a list (Valdation error may happen on context).
    """

    selected = QtCore.Signal(str)
    instance_changed = QtCore.Signal(str)
    actions_menu_requested = QtCore.Signal(QtCore.QPoint)

    def __init__(
        self,
        title_id: str,
        error_info: UIPublishErrorReport,
        icons_by_instance_id: dict[str, QtGui.QIcon],
        parent: QtWidgets.QWidget,
    ):
        super().__init__(parent)

        self._title_id: str = title_id
        self._error_info: UIPublishErrorReport = error_info
        self._selected: bool = False

        instances_model = QtGui.QStandardItemModel()

        instance_ids = []

        items = []
        is_context_plugin = False
        is_crashing_error = False
        for error_item in error_info.error_items:
            is_crashing_error = not error_item.is_validation_error
            is_context_plugin = error_item.is_context_plugin
            if is_context_plugin:
                instance_ids.append(CONTEXT_ID)
                # Add fake item to have minimum size hint of view widget
                items.append(QtGui.QStandardItem(CONTEXT_LABEL))
                continue

            label = error_item.instance_label
            item = QtGui.QStandardItem(label)
            icon = icons_by_instance_id.get(error_item.instance_id)
            if icon is not None:
                item.setIcon(icon)
            item.setFlags(
                QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
            )
            item.setData(label, QtCore.Qt.ToolTipRole)
            item.setData(error_item.instance_id, INSTANCE_ID_ROLE)
            items.append(item)
            instance_ids.append(error_item.instance_id)

        if items:
            root_item = instances_model.invisibleRootItem()
            root_item.appendRows(items)

        title_frame = CardFrame(self)

        toggle_instance_btn = AYButton(
            title_frame,
            variant=AYButton.Variants.Nav_Small,
            icon="chevron_right",
            icon_size=18,
            tooltip="Show or hide products",
        )
        toggle_size_policy = toggle_instance_btn.sizePolicy()
        toggle_size_policy.setRetainSizeWhenHidden(True)
        toggle_instance_btn.setSizePolicy(toggle_size_policy)
        toggle_instance_btn.setVisible(not is_context_plugin)

        palette = get_ayon_style().model.palette()
        severity_color = _get_status_color("warning")
        severity_icon = "warning"
        if is_crashing_error:
            severity_color = _get_status_color("crash")
            severity_icon = "error"
        icon_label = AYLabel(
            parent=title_frame,
            icon=severity_icon,
            icon_color=severity_color,
            icon_size=18,
        )

        label_widget = AYLabel(
            error_info.title,
            parent=title_frame,
            elide_mode=QtCore.Qt.ElideRight,
        )
        label_widget.setToolTip(error_info.title)

        count_label = AYLabel(
            str(len(error_info.error_items)),
            parent=title_frame,
            variant=AYLabel.Variants.Pill,
            icon_color=palette[
                "--md-sys-color-surface-container-highest-dark"
            ],
            rel_text_size=-2,
        )

        title_frame_layout = QtWidgets.QHBoxLayout(title_frame)
        title_frame_layout.setContentsMargins(2, 4, 8, 4)
        title_frame_layout.setSpacing(4)
        title_frame_layout.addWidget(toggle_instance_btn, 0)
        title_frame_layout.addWidget(icon_label, 0)
        title_frame_layout.addSpacing(2)
        title_frame_layout.addWidget(label_widget, 1)
        title_frame_layout.addWidget(count_label, 0)

        instances_view = PublishErrorInstanceList(self)
        instances_view.setModel(instances_model)

        self.setLayoutDirection(QtCore.Qt.LeftToRight)

        view_widget = QtWidgets.QWidget(self)
        view_layout = QtWidgets.QHBoxLayout(view_widget)
        view_layout.setContentsMargins(0, 2, 0, 0)
        view_layout.setSpacing(0)
        view_layout.addSpacing(24)
        view_layout.addWidget(instances_view, 1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title_frame, 0)
        layout.addWidget(view_widget, 0)
        view_widget.setVisible(False)

        if not is_context_plugin:
            toggle_instance_btn.clicked.connect(self._on_toggle_btn_click)

        title_frame.clicked.connect(self._mouse_release_callback)
        instances_view.selectionModel().selectionChanged.connect(
            self._on_selection_change
        )

        self._title_frame = title_frame

        self._toggle_instance_btn = toggle_instance_btn

        self._view_widget = view_widget

        self._instances_model = instances_model
        self._instances_view = instances_view

        self._is_context_plugin: bool = is_context_plugin
        self._is_crashing_error: bool = is_crashing_error

        self._instance_ids: list[str] = instance_ids
        self._expanded: bool = False

    def sizeHint(self):
        result = super().sizeHint()
        expected_width = max(
            self._view_widget.minimumSizeHint().width(),
            self._view_widget.sizeHint().width()
        )

        if expected_width < 200:
            expected_width = 200

        if result.width() < expected_width:
            result.setWidth(expected_width)

        return result

    def minimumSizeHint(self):
        return self.sizeHint()

    def _mouse_release_callback(self) -> None:
        """Mark this widget as selected on click."""

        self.set_selected(True)

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
        # Actions run for the selected issue
        self.set_selected(True)
        self.actions_menu_requested.emit(event.globalPos())
        event.accept()

    @property
    def is_selected(self) -> bool:
        """Is widget marked a selected.

        Returns:
            bool: Item is selected or not.
        """

        return self._selected

    @property
    def id(self) -> str:
        return self._title_id

    @property
    def is_crashing_error(self) -> bool:
        return self._is_crashing_error

    def _change_style_property(self, selected: bool) -> None:
        """Change style of widget based on selection."""

        self._title_frame.set_selected(selected)

    def set_selected(self, selected: bool | None = None) -> None:
        """Change selected state of widget."""

        if selected is None:
            selected = not self._selected

        # Clear instance view selection on deselect
        if not selected:
            self._instances_view.clearSelection()

        # Skip if has same value
        if selected == self._selected:
            return

        self._selected = selected
        self._change_style_property(selected)
        if selected:
            self.selected.emit(self._title_id)
            self._set_expanded(True)

    def _on_toggle_btn_click(self) -> None:
        """Show/hide instances list."""

        self._set_expanded()

    def _set_expanded(self, expanded: bool | None = None) -> None:
        if expanded is None:
            expanded = not self._expanded

        elif expanded is self._expanded:
            return

        if expanded and self._is_context_plugin:
            return

        self._expanded = expanded
        self._view_widget.setVisible(expanded)
        self._toggle_instance_btn.set_icon(
            "expand_more" if expanded else "chevron_right"
        )

    def _on_selection_change(self) -> None:
        self.instance_changed.emit(self._title_id)

    def get_selected_instances(self) -> list[str]:
        if self._is_context_plugin:
            return [CONTEXT_ID]
        sel_model = self._instances_view.selectionModel()
        return [
            index.data(INSTANCE_ID_ROLE)
            for index in sel_model.selectedIndexes()
            if index.isValid()
        ]

    def get_available_instances(self) -> list[str]:
        return list(self._instance_ids)


class PublishErrorsView(QtWidgets.QWidget):
    selection_changed = QtCore.Signal()
    actions_menu_requested = QtCore.Signal(QtCore.QPoint)

    def __init__(self, parent):
        super().__init__(parent)

        errors_scroll = VerticalScrollArea(self)
        errors_scroll.setWidgetResizable(True)

        errors_widget = QtWidgets.QWidget(errors_scroll)
        errors_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        errors_scroll.setWidget(errors_widget)

        errors_layout = QtWidgets.QVBoxLayout(errors_widget)
        errors_layout.setSpacing(4)
        errors_layout.setContentsMargins(0, 0, 0, 0)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(errors_scroll, 1)

        self._errors_widget = errors_widget
        self._errors_layout = errors_layout
        self._title_widgets: dict[str, PublishErrorTitleWidget] = {}
        self._previous_select: PublishErrorTitleWidget | None = None

    def _clear(self):
        """Delete all dynamic widgets and hide all wrappers."""

        self._title_widgets = {}
        self._previous_select = None
        while self._errors_layout.count():
            item = self._errors_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    def set_errors(
        self,
        grouped_error_items: list[UIPublishErrorReport],
        icons_by_instance_id: dict[str, QtGui.QIcon],
    ) -> None:
        """Set errors into context and created titles.

        Args:
            grouped_error_items (list[UIPublishErrorReport]): Report
                with information about publish errors and publish plugin
                actions.
            icons_by_instance_id (dict[str, QtGui.QIcon]): Product type
                icons of instances.
        """

        self._clear()

        select_id = None
        for title_item in grouped_error_items:
            title_id = title_item.id
            if select_id is None:
                select_id = title_id
            widget = PublishErrorTitleWidget(
                title_id, title_item, icons_by_instance_id, self
            )
            widget.selected.connect(self._on_select)
            widget.instance_changed.connect(self._on_instance_change)
            widget.actions_menu_requested.connect(
                self.actions_menu_requested
            )
            if widget.is_crashing_error:
                select_id = title_id
            self._errors_layout.addWidget(widget)
            self._title_widgets[title_id] = widget

        self._errors_layout.addStretch(1)

        if select_id:
            self._title_widgets[select_id].set_selected(True)
        else:
            self.selection_changed.emit()

        self.updateGeometry()

    def _on_select(self, title_id: str) -> None:
        if self._previous_select:
            if self._previous_select.id == title_id:
                return
            self._previous_select.set_selected(False)

        self._previous_select = self._title_widgets[title_id]
        self.selection_changed.emit()

    def _on_instance_change(self, title_id: str) -> None:
        if self._previous_select and self._previous_select.id != title_id:
            self._title_widgets[title_id].set_selected(True)
        else:
            self.selection_changed.emit()

    def get_selected_items(self) -> tuple[str | None, list[str]]:
        if not self._previous_select:
            return None, []

        title_id = self._previous_select.id
        instance_ids = self._previous_select.get_selected_instances()
        if not instance_ids:
            instance_ids = self._previous_select.get_available_instances()
        return title_id, instance_ids


class _SortHelper:
    def __init__(self, instance: PublishInstanceInfo) -> None:
        self.instance = instance

    def __eq__(self, other):
        for s_v, o_v in self._o_iter(other):
            if s_v != o_v:
                return False
        return True

    def __ne__(self, other):
        return not self.__eq__(other)

    def __gt__(self, other):
        for s_v, o_v in self._o_iter(other):
            if s_v == o_v:
                continue
            if s_v is None:
                return False
            if o_v is None:
                return True
            values = [s_v, o_v]
            values.sort()
            return values[0] == o_v
        return None

    def __lt__(self, other):
        for s_v, o_v in self._o_iter(other):
            if s_v == o_v:
                continue
            if s_v is None:
                return True
            if o_v is None:
                return False
            values = [s_v, o_v]
            values.sort()
            return values[0] == s_v
        return None

    def _o_iter(self, other):
        yield (
            self.instance.creator_identifier,
            other.instance.creator_identifier
        )
        yield self.instance.family, other.instance.family
        yield self.instance.label, other.instance.label
        yield self.instance.name, other.instance.name

    def __ge__(self, other):
        if self == other:
            return True
        return self.__gt__(other)

    def __le__(self, other):
        if self == other:
            return True
        return self.__lt__(other)


class FamilyGroupLabel(QtWidgets.QWidget):
    def __init__(self, family, parent):
        super().__init__(parent)

        self.setLayoutDirection(QtCore.Qt.LeftToRight)

        label_widget = AYLabel(
            family, parent=self, dim=True, rel_text_size=-1
        )

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setAlignment(QtCore.Qt.AlignVCenter)
        main_layout.setContentsMargins(2, 6, 0, 0)
        main_layout.addWidget(label_widget, 1)


class PublishInstanceCardWidget(CardFrame):
    selection_requested = QtCore.Signal(str)

    _warning_pix = None
    _error_pix = None
    _success_pix = None
    _in_progress_pix = None

    def __init__(
        self,
        instance_id: str,
        label: str,
        icon,
        logs_summary: LogsSummary,
        publish_can_continue: bool,
        parent: QtWidgets.QWidget,
    ):
        super().__init__(parent)

        icon_widget = IconValuePixmapLabel(icon, self)
        icon_widget.setObjectName("ProductTypeIconLabel")

        label_widget = QtWidgets.QLabel(label, self)

        if instance_id in logs_summary.errored_instance_ids:
            state_pix = self.get_error_pix()
        elif instance_id in logs_summary.warned_instance_ids:
            state_pix = self.get_warning_pix()
        elif publish_can_continue:
            state_pix = self.get_in_progress_pix()
        else:
            state_pix = self.get_success_pix()

        state_label = IconValuePixmapLabel(state_pix, self)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.addWidget(icon_widget, 0)
        layout.addWidget(label_widget, 1)
        layout.addWidget(state_label, 0)

        # Change direction -> parent is scroll area where scrolls are on
        #   left side
        self.setLayoutDirection(QtCore.Qt.LeftToRight)

        self._id = instance_id

        self._selected = False

        self._update_style_state()

    @classmethod
    def _prepare_pixes(cls):
        publisher_colors = get_objected_colors("publisher")
        # Warnings do not block publishing, they are worth a double check
        cls._warning_pix = paint_image_with_color(
            get_image("success"),
            publisher_colors["warning"].get_qcolor()
        )
        cls._error_pix = paint_image_with_color(
            get_image("error"),
            publisher_colors["crash"].get_qcolor()
        )
        cls._success_pix = paint_image_with_color(
            get_image("success"),
            publisher_colors["success"].get_qcolor()
        )
        cls._in_progress_pix = paint_image_with_color(
            get_image("success"),
            publisher_colors["progress"].get_qcolor()
        )

    @classmethod
    def get_warning_pix(cls):
        if cls._warning_pix is None:
            cls._prepare_pixes()
        return cls._warning_pix

    @classmethod
    def get_error_pix(cls):
        if cls._error_pix is None:
            cls._prepare_pixes()
        return cls._error_pix

    @classmethod
    def get_success_pix(cls):
        if cls._success_pix is None:
            cls._prepare_pixes()
        return cls._success_pix

    @classmethod
    def get_in_progress_pix(cls):
        if cls._in_progress_pix is None:
            cls._prepare_pixes()
        return cls._in_progress_pix

    @property
    def id(self):
        """Id of card.

        Returns:
            str: Id of item.
        """

        return self._id

    @property
    def is_selected(self):
        """Is card selected.

        Returns:
            bool: Item widget is marked as selected.
        """

        return self._selected

    def set_selected(self, selected):
        """Set card as selected.

        Args:
            selected (bool): Item should be marked as selected.
        """

        if selected == self._selected:
            return
        self._selected = selected
        self._update_style_state()

    def _update_style_state(self):
        super().set_selected(self._selected)

    def _mouse_release_callback(self):
        """Trigger selected signal."""

        self.selection_requested.emit(self.id)


class PublishInstancesViewWidget(QtWidgets.QWidget):
    # Sane minimum width of instance cards - size calulated using font metrics
    _min_width_measure_string = 24 * "O"
    selection_changed = QtCore.Signal()

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        scroll_area = VerticalScrollArea(self)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        scrollbar_bg = scroll_area.verticalScrollBar().parent()
        if scrollbar_bg:
            scrollbar_bg.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        scroll_area.setViewportMargins(0, 0, 0, 0)

        instance_view = QtWidgets.QWidget(scroll_area)

        scroll_area.setWidget(instance_view)

        instance_layout = QtWidgets.QVBoxLayout(instance_view)
        instance_layout.setSpacing(6)
        instance_layout.setContentsMargins(0, 0, 0, 0)
        instance_layout.addStretch(1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll_area, 1)

        self._controller: AbstractPublisherFrontend = controller
        self._scroll_area = scroll_area
        self._instance_view = instance_view
        self._instance_layout = instance_layout

        self._context_widget = None

        self._widgets_by_instance_id = {}
        self._group_widgets = []
        self._ordered_widgets = []

        self._explicitly_selected_instance_ids = []

        self.setSizePolicy(
            QtWidgets.QSizePolicy.Minimum,
            self.sizePolicy().verticalPolicy()
        )

    def sizeHint(self):
        """Modify sizeHint based on visibility of scroll bars."""
        # Calculate width hint by content widget and vertical scroll bar
        scroll_bar = self._scroll_area.verticalScrollBar()
        view_size = self._instance_view.sizeHint().width()
        fm = self._instance_view.fontMetrics()
        width = (
            max(view_size, fm.width(self._min_width_measure_string))
            + scroll_bar.sizeHint().width()
        )

        result = super().sizeHint()
        result.setWidth(width)
        return result

    def _get_selected_widgets(self):
        return [
            widget
            for widget in self._ordered_widgets
            if widget.is_selected
        ]

    def get_selected_instance_ids(self) -> set[str]:
        return {
            widget.id
            for widget in self._get_selected_widgets()
        }

    def clear(self):
        """Remove actions from widget."""
        while self._instance_layout.count():
            item = self._instance_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setVisible(False)
                widget.deleteLater()
        self._ordered_widgets = []
        self._group_widgets = []
        self._widgets_by_instance_id = {}

    def set_report(self, report: PublishReport):
        self.clear()
        identifiers = {
            instance_info.creator_identifier
            for instance_info in report.instances_by_id.values()
        }
        identifier_icons = {
            identifier: get_creator_qt_icon(
                self._controller.get_creator_icon(identifier)
            )
            for identifier in identifiers
        }
        identifier_icons[CONTEXT_ID] = {
            "type": "material-symbols",
            "name": "description",
            "color": get_ayon_style().model.palette()[
                "--md-sys-color-on-surface-variant-dark"
            ],
        }

        widgets: list[PublishInstanceCardWidget] = []
        group_widgets: list[FamilyGroupLabel] = []
        logs_summary: LogsSummary = report.get_logs_summary()

        publish_can_continue: bool = self._controller.publish_can_continue()
        instances_by_family = collections.defaultdict(list)
        for instance_info in report.instances_by_id.values():
            if not instance_info.exists:
                continue
            instances_by_family[instance_info.family].append(instance_info)

        context_widget = PublishInstanceCardWidget(
            CONTEXT_ID,
            report.context.label,
            identifier_icons[CONTEXT_ID],
            logs_summary,
            publish_can_continue,
            self._instance_view
        )
        context_widget.selection_requested.connect(self._on_selection_request)
        self._instance_layout.addWidget(context_widget, 0)

        widgets.append(context_widget)
        self._widgets_by_instance_id[context_widget.id] = context_widget

        sorted_by_family = sorted(
            instances_by_family.items(), key=lambda i: i[0]
        )
        for family, instance_infos in sorted_by_family:
            # Only instance without family is context
            if family:
                group_widget = FamilyGroupLabel(family, self._instance_view)
                self._instance_layout.addWidget(group_widget, 0)
                group_widgets.append(group_widget)

            instance_infos.sort(key=lambda i: i.label)
            for instance_info in instance_infos:
                icon = identifier_icons[instance_info.creator_identifier]

                widget = PublishInstanceCardWidget(
                    instance_info.id,
                    instance_info.label,
                    icon,
                    logs_summary,
                    publish_can_continue,
                    self._instance_view
                )
                widget.selection_requested.connect(self._on_selection_request)
                self._instance_layout.addWidget(widget, 0)

                widgets.append(widget)
                self._widgets_by_instance_id[widget.id] = widget
        self._instance_layout.addStretch(1)
        self._ordered_widgets = widgets
        self._group_widgets = group_widgets

    def _on_selection_request(self, instance_id):
        instance_widget = self._widgets_by_instance_id[instance_id]
        selected_widgets = self._get_selected_widgets()
        if instance_widget in selected_widgets:
            instance_widget.set_selected(False)
        else:
            instance_widget.set_selected(True)
            for widget in selected_widgets:
                widget.set_selected(False)
        self.selection_changed.emit()


def _get_status_color(name: str) -> str:
    """Color of the publish status bar, e.g. 'warning' or 'crash'."""
    return get_objected_colors("publisher", name).get_qcolor().name()


def _get_status_icon_pixmap(icon_name: str, color_name: str):
    color = _get_status_color(color_name)
    return get_icon(icon_name, color=color, fill=True).pixmap(64, 64)


def _get_log_info(log: ReportLog) -> tuple[int, int | None]:
    log_type = log.type
    if log_type == "error":
        return ERROR_VISIBLE, None

    if log_type != "record":
        return INFO_VISIBLE, None

    level_n = log.levelno
    if level_n is None:
        return ERROR_VISIBLE, None

    if level_n < 10:
        level_n = 10
    elif level_n % 10 != 0:
        level_n -= (level_n % 10) + 10

    flag = LOG_LEVEL_TO_FLAG.get(level_n, LOG_CRITICAL_VISIBLE)
    return flag, level_n


class LogsTextView(QtWidgets.QTextEdit):
    """Read-only text with logs of publish instances.

    Logs of all instances are in a single document, each log is one block
    with a left margin where its icon is painted. The widget does not
    scroll, its height follows the document height.
    """

    level_to_color = dict((
        (10, QtGui.QColor("#ff66e8")),
        (20, QtGui.QColor("#66abff")),
        (30, QtGui.QColor("#ffba66")),
        (40, QtGui.QColor("#ff4d58")),
        (50, QtGui.QColor("#ff4f75")),
    ))
    # Same size as knob of toggle checkbox
    dot_size = 13.5
    _error_pix = None
    _validation_error_pix = None

    def __init__(self, parent: QtWidgets.QWidget):
        super().__init__(parent)

        self.setObjectName("PublishLogMessage")
        self.setReadOnly(True)
        self.setFrameStyle(QtWidgets.QFrame.NoFrame)
        self.setLineWidth(0)
        self.setMidLineWidth(0)
        pal = self.palette()
        pal.setColor(QtGui.QPalette.Base, QtCore.Qt.transparent)
        self.setPalette(pal)
        self.setContentsMargins(0, 0, 0, 0)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        viewport = self.viewport()
        viewport.setContentsMargins(0, 0, 0, 0)
        viewport.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        self.setTextInteractionFlags(
            QtCore.Qt.TextBrowserInteraction)
        self.setCursor(QtGui.QCursor(QtCore.Qt.IBeamCursor))
        self.setLineWrapMode(QtWidgets.QTextEdit.WidgetWidth)
        self.setWordWrapMode(
            QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
        )
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Preferred,
            QtWidgets.QSizePolicy.Maximum
        )
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        document = self.document()
        document.setUndoRedoEnabled(False)
        document.documentLayout().documentSizeChanged.connect(
            self._adjust_minimum_size
        )
        document.setDocumentMargin(0.0)
        self._height = None
        self._icon_size: int = 0
        self._log_wraps: list[ReportLogWrap] = []

    @classmethod
    def get_validation_error_icon(cls):
        if cls._validation_error_pix is None:
            cls._validation_error_pix = _get_status_icon_pixmap(
                "warning", "warning"
            )
        return cls._validation_error_pix

    @classmethod
    def get_error_icon(cls):
        if cls._error_pix is None:
            cls._error_pix = _get_status_icon_pixmap("error", "crash")
        return cls._error_pix

    def set_logs(
        self, instance_logs: list[tuple[str, list[ReportLogWrap]]]
    ) -> None:
        """Show logs grouped by instance.

        Args:
            instance_logs (list[tuple[str, list[ReportLogWrap]]]): Instance
                label with logs to show under it.

        """
        self.ensurePolished()
        parent = self.parentWidget()
        label_font = QtGui.QFont(
            parent.font() if parent is not None else self.font()
        )
        self._icon_size = QtGui.QFontMetrics(label_font).height()
        label_font.setBold(True)
        label_char_format = QtGui.QTextCharFormat()
        label_char_format.setFont(label_font)
        log_char_format = QtGui.QTextCharFormat()

        label_block_format = QtGui.QTextBlockFormat()
        label_block_format.setTopMargin(15)
        log_block_format = QtGui.QTextBlockFormat()
        log_block_format.setLeftMargin(self._icon_size + 8)
        log_block_format.setTopMargin(4)
        first_log_block_format = QtGui.QTextBlockFormat(log_block_format)
        first_log_block_format.setTopMargin(6)

        self._log_wraps = []
        self.clear()
        cursor = QtGui.QTextCursor(self.document())
        cursor.beginEditBlock()
        for idx, (label, log_wraps) in enumerate(instance_logs):
            if idx == 0:
                cursor.setBlockCharFormat(label_char_format)
            else:
                cursor.insertBlock(label_block_format, label_char_format)
            cursor.insertText(label, label_char_format)

            block_format = first_log_block_format
            for log_wrap in log_wraps:
                cursor.insertBlock(block_format, log_char_format)
                block_format = log_block_format
                cursor.insertText(
                    "\u2028".join(log_wrap.log.message.rstrip().splitlines()),
                    log_char_format
                )
                cursor.block().setUserState(len(self._log_wraps))
                self._log_wraps.append(log_wrap)
        cursor.endEditBlock()

    def _adjust_minimum_size(self, size):
        self._height = size.height() + (2 * self.frameWidth())
        self.updateGeometry()

    def sizeHint(self):
        size = super().sizeHint()
        if self._height is not None:
            size.setHeight(self._height)
        return size

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._log_wraps:
            return

        rect = event.rect()
        offset_x = self.horizontalScrollBar().value()
        offset_y = self.verticalScrollBar().value()
        doc_layout = self.document().documentLayout()
        block = self.cursorForPosition(rect.topLeft()).block()
        if block.previous().isValid():
            block = block.previous()

        painter = QtGui.QPainter(self.viewport())
        painter.setRenderHints(
            QtGui.QPainter.Antialiasing
            | QtGui.QPainter.SmoothPixmapTransform
        )
        painter.setPen(QtCore.Qt.NoPen)
        icon_x = int(self.document().documentMargin()) + 1 - offset_x
        icon_size = self._icon_size - 2
        while block.isValid():
            top = int(doc_layout.blockBoundingRect(block).top()) - offset_y
            if top > rect.bottom():
                break
            log_idx = block.userState()
            if log_idx >= 0:
                self._paint_log_icon(
                    painter,
                    QtCore.QRect(icon_x, top + 1, icon_size, icon_size),
                    self._log_wraps[log_idx].log,
                )
            block = block.next()
        painter.end()

    def _paint_log_icon(
        self, painter: QtGui.QPainter, rect: QtCore.QRect, log: ReportLog
    ) -> None:
        if log.type == "error":
            if log.is_validation_error:
                error_icon = self.get_validation_error_icon()
            else:
                error_icon = self.get_error_icon()
            scaled_error_icon = error_icon.scaled(
                rect.size(),
                QtCore.Qt.KeepAspectRatio,
                QtCore.Qt.SmoothTransformation
            )
            painter.drawPixmap(rect, scaled_error_icon)
            return

        if log.type == "record":
            _, level_n = _get_log_info(log)
            color = self.level_to_color.get(level_n)
        else:
            color = QtGui.QColor(255, 255, 255)
        painter.setBrush(color)
        dot_size = min(self.dot_size, rect.width())
        dot_rect = QtCore.QRectF(0, 0, dot_size, dot_size)
        dot_rect.moveCenter(QtCore.QRectF(rect).center())
        painter.drawEllipse(dot_rect)


class InstancesLogsView(QtWidgets.QFrame):
    """Publish instances logs view widget."""

    def __init__(self, parent):
        super().__init__(parent)

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        scroll_area = QtWidgets.QScrollArea(self)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        scroll_area.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        scrollbar_bg = scroll_area.verticalScrollBar().parent()
        if scrollbar_bg:
            scrollbar_bg.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        content_wrap_widget = QtWidgets.QWidget(scroll_area)
        content_wrap_widget.setMinimumWidth(80)
        content_wrap_widget.setObjectName("InstancesLogsView")

        logs_text = LogsTextView(content_wrap_widget)

        scroll_area.setWidget(content_wrap_widget)

        content_wrap_layout = QtWidgets.QVBoxLayout(content_wrap_widget)
        content_wrap_layout.setSpacing(6)
        content_wrap_layout.setContentsMargins(8, 8, 8, 8)
        content_wrap_layout.addWidget(logs_text, 0)
        content_wrap_layout.addStretch(1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll_area, 1)

        self._visible_filters = (
            LOG_INFO_VISIBLE
            | LOG_WARNING_VISIBLE
            | LOG_ERROR_VISIBLE
            | LOG_CRITICAL_VISIBLE
            | ERROR_VISIBLE
            | INFO_VISIBLE
        )

        self._logs_text = logs_text

        self._instance_logs: list[tuple[str, str, list[ReportLogWrap]]] = []
        self._is_showed: bool = False
        self._update_needed: bool = False
        self._instance_ids_filter: set[str] = set()
        self._plugin_ids_filter: set[str] = set()

    def showEvent(self, event):
        super().showEvent(event)
        self._is_showed = True
        self._update_instances()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._is_showed = False

    def closeEvent(self, event):
        super().closeEvent(event)
        self._is_showed = False

    def update_report(self, report: PublishReport):
        """Update publish instance from report.

        Args:
            report (PublishReport): Instance data from report.

        """
        instances_h = [
            _SortHelper(i)
            for i in report.instances_by_id.values()
        ]
        instances_h.sort()
        instances = [i.instance for i in instances_h]

        logs_by_instance_id = collections.defaultdict(list)
        for plugin_id, instance_id, log in report.iter_logs():
            logs_by_instance_id[instance_id].append(
                ReportLogWrap(
                    log=log,
                    instance_id=instance_id,
                    plugin_id=plugin_id,
                )
            )

        instance_logs: list[tuple[str, str, list[ReportLogWrap]]] = [
            (
                instance.id,
                instance.label,
                logs_by_instance_id[instance.id]
            )
            for instance in instances
        ]
        instance_logs.insert(
            0,
            (
                CONTEXT_ID,
                report.context.label,
                logs_by_instance_id[CONTEXT_ID]
            )
        )

        self._instance_logs = instance_logs
        self._update_needed: bool = True
        self._instance_ids_filter: set[str] = set()
        self._plugin_ids_filter: set[str] = set()
        self._update_instances()

    def set_instances_filter(self, instance_ids: set[str]) -> None:
        """Set instance filter.

        Args:
            instance_ids (set[str] | None): Set of instance ids to keep
                visible. Pass empty set to hide all items.
        """
        if self._instance_ids_filter == instance_ids:
            return

        self._instance_ids_filter = instance_ids
        self._update_needed = True
        self._update_instances()

    def set_plugins_filter(self, plugin_ids: set[str]) -> None:
        if self._plugin_ids_filter == plugin_ids:
            return
        self._plugin_ids_filter = plugin_ids
        self._update_needed = True
        self._update_instances()

    def _update_instances(self) -> None:
        if not self._is_showed or not self._update_needed:
            return

        self._update_needed = False
        instance_logs: list[tuple[str, list[ReportLogWrap]]] = []
        for instance_id, instance_label, log_wraps in self._instance_logs:
            if (
                self._instance_ids_filter
                and instance_id not in self._instance_ids_filter
            ):
                continue
            instance_logs.append((
                instance_label,
                [
                    log_wrap
                    for log_wrap in log_wraps
                    if self._is_log_visible(log_wrap)
                ]
            ))
        self._logs_text.set_logs(instance_logs)

    def _is_log_visible(self, log_wrap: ReportLogWrap) -> bool:
        if (
            self._plugin_ids_filter
            and log_wrap.plugin_id not in self._plugin_ids_filter
        ):
            return False
        type_flag, _ = _get_log_info(log_wrap.log)
        return (self._visible_filters & type_flag) != 0


class ErrorDetailWidget(QtWidgets.QWidget):
    def __init__(self, parent):
        super().__init__(parent)

        error_detail_top = ClickableFrame(self)

        line_l_widget = SeparatorWidget(1, parent=error_detail_top)
        error_detail_expand_btn = ClassicExpandBtn(error_detail_top)
        error_detail_expand_label = QtWidgets.QLabel(
            "Details", error_detail_top)

        line_r_widget = SeparatorWidget(1, parent=error_detail_top)

        error_detail_top_l = QtWidgets.QHBoxLayout(error_detail_top)
        error_detail_top_l.setSpacing(6)
        error_detail_top_l.setContentsMargins(0, 0, 10, 0)
        error_detail_top_l.addWidget(line_l_widget, 1)
        error_detail_top_l.addWidget(error_detail_expand_btn, 0)
        error_detail_top_l.addWidget(error_detail_expand_label, 0)
        error_detail_top_l.addWidget(line_r_widget, 9)

        error_detail_input = ExpandingTextEdit(self)
        error_detail_input.setObjectName("InfoText")
        error_detail_input.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        error_detail_input.setTextInteractionFlags(
            QtCore.Qt.TextBrowserInteraction
        )

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(error_detail_top, 0)
        main_layout.addWidget(error_detail_input, 0)
        main_layout.addStretch(1)

        error_detail_input.setVisible(not error_detail_expand_btn.collapsed)

        error_detail_top.clicked.connect(self._on_detail_toggle)

        self._error_detail_top = error_detail_top
        self._error_detail_expand_btn = error_detail_expand_btn
        self._error_detail_input = error_detail_input

    def set_detail(self, detail):
        if not detail:
            self._set_visible_inputs(False)
            return

        if commonmark:
            self._error_detail_input.setHtml(
                commonmark.commonmark(detail)
            )

        elif hasattr(self._error_detail_input, "setMarkdown"):
            self._error_detail_input.setMarkdown(detail)

        else:
            self._error_detail_input.setText(detail)

        self._set_visible_inputs(True)

    def _set_visible_inputs(self, visible):
        self._error_detail_top.setVisible(visible)
        input_visible = visible
        if input_visible:
            input_visible = not self._error_detail_expand_btn.collapsed
        self._error_detail_input.setVisible(input_visible)

    def _on_detail_toggle(self):
        self._error_detail_expand_btn.set_collapsed()
        self._error_detail_input.setVisible(
            not self._error_detail_expand_btn.collapsed
        )


def _make_wrapped_label(
    parent: QtWidgets.QWidget, dim: bool, size_delta: int
) -> QtWidgets.QLabel:
    # 'AYLabel' does not paint rich text nor wraps to its height for width
    label = QtWidgets.QLabel(parent)
    label.setWordWrap(True)
    if dim:
        label.setForegroundRole(QtGui.QPalette.PlaceholderText)
    if size_delta:
        font = label.font()
        font.setPointSizeF(font.pointSizeF() + size_delta)
        label.setFont(font)
    return label


class CrashWidget(QtWidgets.QWidget):
    """Widget shown when publishing crashes.

    Says where publishing stopped and shows the error message when it is
        written for artists, with access to the error and the report.
    """

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        palette = get_ayon_style().model.palette()

        # Text is wrapped to the width of the content
        content_widget = QtWidgets.QWidget(self)
        content_widget.setMaximumWidth(640)

        icon_label = AYLabel(
            parent=content_widget,
            icon="error",
            icon_size=44,
            icon_color=_get_status_color("crash"),
        )
        title_label = AYLabel(
            "Publishing stopped",
            parent=content_widget,
            bold=True,
            rel_text_size=6,
        )
        source_label = _make_wrapped_label(content_widget, False, 1)
        source_label.setAlignment(QtCore.Qt.AlignCenter)

        message_frame = AYFrame(
            content_widget, variant=AYFrame.Variants.Popover
        )
        message_icon_label = AYLabel(
            parent=message_frame,
            icon="info",
            icon_size=22,
            icon_color=palette["--md-sys-color-primary-dark"],
        )
        message_label = _make_wrapped_label(message_frame, False, 1)
        message_label.setTextFormat(QtCore.Qt.PlainText)
        message_label.setTextInteractionFlags(
            QtCore.Qt.TextSelectableByMouse
        )
        message_layout = QtWidgets.QHBoxLayout(message_frame)
        message_layout.setContentsMargins(14, 12, 16, 12)
        message_layout.setSpacing(12)
        message_layout.addWidget(message_icon_label, 0, QtCore.Qt.AlignTop)
        message_layout.addWidget(message_label, 1)

        guide_label = _make_wrapped_label(content_widget, True, 0)
        guide_label.setAlignment(QtCore.Qt.AlignCenter)

        btns_widget = QtWidgets.QWidget(content_widget)
        go_to_error_btn = AYButton(
            "Go to error", btns_widget, icon="arrow_forward"
        )
        copy_clipboard_btn = AYButton(
            "Copy to clipboard", btns_widget, icon="content_copy"
        )
        export_report_btn = AYButton(
            "Export report",
            btns_widget,
            icon="download",
            variant=AYButton.Variants.Filled,
        )

        btns_layout = QtWidgets.QHBoxLayout(btns_widget)
        btns_layout.setContentsMargins(0, 0, 0, 0)
        btns_layout.setSpacing(8)
        btns_layout.addStretch(1)
        btns_layout.addWidget(go_to_error_btn, 0)
        btns_layout.addWidget(copy_clipboard_btn, 0)
        btns_layout.addWidget(export_report_btn, 0)
        btns_layout.addStretch(1)

        # Hidden source or message does not leave a gap
        text_layout = QtWidgets.QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(20)
        text_layout.addWidget(source_label, 0)
        text_layout.addWidget(message_frame, 0)
        text_layout.addWidget(guide_label, 0)

        content_layout = QtWidgets.QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(icon_label, 0, QtCore.Qt.AlignHCenter)
        content_layout.addSpacing(12)
        content_layout.addWidget(title_label, 0, QtCore.Qt.AlignHCenter)
        content_layout.addSpacing(8)
        content_layout.addLayout(text_layout, 0)
        content_layout.addSpacing(16)
        content_layout.addWidget(btns_widget, 0)

        content_row_layout = QtWidgets.QHBoxLayout()
        content_row_layout.addStretch(1)
        content_row_layout.addWidget(content_widget, 100)
        content_row_layout.addStretch(1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(0)
        layout.addStretch(1)
        layout.addLayout(content_row_layout, 0)
        layout.addStretch(2)

        go_to_error_btn.clicked.connect(self._on_go_to_error)
        copy_clipboard_btn.clicked.connect(self._on_copy_to_clipboard)
        export_report_btn.clicked.connect(self._on_export_report)

        self._source_label = source_label
        self._message_frame = message_frame
        self._message_label = message_label
        self._guide_label = guide_label

        self._controller: AbstractPublisherFrontend = controller

    def set_fail_info(self, fail_info: UIFailInfo | None) -> None:
        source = ""
        if fail_info is not None and fail_info.plugin_label:
            source = (
                f"It failed in <b>{html_escape(fail_info.plugin_label)}</b>"
            )
            if fail_info.instance_label:
                source += (
                    " while processing"
                    f" <b>{html_escape(fail_info.instance_label)}</b>"
                )
            source += "."
        self._source_label.setText(source)
        self._source_label.setVisible(bool(source))

        is_known_error = fail_info is not None and fail_info.is_known_error
        self._message_frame.setVisible(is_known_error)
        self._message_label.setText(
            fail_info.message if is_known_error else ""
        )
        if is_known_error:
            guide = (
                "If this doesn't help, export the report and send it to"
                " your pipeline support."
            )
        else:
            guide = (
                "Export the report and send it to your pipeline support.\n"
                "Then reset and try again."
            )
        self._guide_label.setText(guide)

    def _on_go_to_error(self):
        self._controller.emit_event(
            "go_to_error.request", {}, "report_page")

    def _on_copy_to_clipboard(self):
        self._controller.emit_event(
            "copy_report.request", {}, "report_page")

    def _on_export_report(self):
        self._controller.emit_event(
            "export_report.request", {}, "report_page")


def _strip_title_heading(description: str, title: str) -> str:
    """Remove first markdown heading when it repeats the issue title."""
    first_line, _, rest = description.lstrip().partition("\n")
    first_line = first_line.strip()
    if (
        first_line.startswith("#")
        and first_line.lstrip("#").strip().lower() == title.strip().lower()
    ):
        return rest
    return description


class PublishFailWidget(QtWidgets.QWidget):
    def __init__(self, parent):
        super().__init__(parent)

        inputs_widget = QtWidgets.QWidget(self)
        # Error 'Description' input
        error_description_input = ExpandingTextEdit(inputs_widget)
        error_description_input.setObjectName("InfoText")
        error_description_input.setAttribute(
            QtCore.Qt.WA_TranslucentBackground
        )
        error_description_input.setTextInteractionFlags(
            QtCore.Qt.TextBrowserInteraction
        )

        # Error 'Details' widget -> Collapsible
        error_details_widget = ErrorDetailWidget(inputs_widget)

        # Description and Details layout
        inputs_layout = QtWidgets.QVBoxLayout(inputs_widget)
        # Description starts on the same line as the logs next to it
        inputs_layout.setContentsMargins(0, 8, 0, 0)
        inputs_layout.setSpacing(10)
        inputs_layout.addWidget(error_description_input, 0)
        inputs_layout.addWidget(error_details_widget, 1)

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(inputs_widget, 1)

        self._error_description_input = error_description_input
        self._error_details_widget = error_details_widget

    def set_error_item(self, error_item, title=None):
        detail = ""
        description = ""
        if error_item:
            description = error_item.description or description
            detail = error_item.detail or detail

        if title:
            description = _strip_title_heading(description, title)

        self._error_details_widget.set_detail(detail)

        if commonmark:
            self._error_description_input.setHtml(
                commonmark.commonmark(description)
            )

        elif hasattr(self._error_description_input, "setMarkdown"):
            self._error_description_input.setMarkdown(description)

        else:
            self._error_description_input.setText(description)


class ReportsWidget(QtWidgets.QWidget):
    """
        # Crash layout
        ┌──────┬─────────┬─────────┐
        │Views │ Logs    │ Details │
        │      │         │         │
        │      │         │         │
        └──────┴─────────┴─────────┘
        # Success layout
        ┌──────┬───────────────────┐
        │View  │ Logs              │
        │      │                   │
        │      │                   │
        └──────┴───────────────────┘
        # Publish errors layout
        ┌──────┬─────────┬─────────┐
        │Views │ Actions │         │
        │      ├─────────┤ Details │
        │      │ Logs    │         │
        │      │         │         │
        └──────┴─────────┴─────────┘
    """

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        # Instances view on window background like products to publish
        views_widget = QtWidgets.QWidget(self)

        views_title_widget = QtWidgets.QWidget(views_widget)
        views_title_label = AYLabel(parent=views_title_widget, bold=True)
        views_count_label = AYLabel(parent=views_title_widget, dim=True)
        views_title_layout = QtWidgets.QHBoxLayout(views_title_widget)
        views_title_layout.setContentsMargins(0, 0, 0, 0)
        views_title_layout.setSpacing(6)
        views_title_layout.addWidget(views_title_label, 0)
        views_title_layout.addWidget(views_count_label, 0)
        views_title_layout.addStretch(1)

        # QStackedLayout ignores margins
        views_stack_widget = QtWidgets.QWidget(views_widget)

        instances_view = PublishInstancesViewWidget(
            controller, views_stack_widget
        )

        publish_error_view = PublishErrorsView(views_stack_widget)

        views_layout = QtWidgets.QStackedLayout(views_stack_widget)
        views_layout.setContentsMargins(0, 0, 0, 0)
        views_layout.addWidget(instances_view)
        views_layout.addWidget(publish_error_view)

        views_wrap_layout = QtWidgets.QVBoxLayout(views_widget)
        views_wrap_layout.setContentsMargins(0, 0, 0, 0)
        views_wrap_layout.setSpacing(8)
        views_wrap_layout.addWidget(views_title_widget, 0)
        views_wrap_layout.addWidget(views_stack_widget, 1)

        views_layout.setCurrentWidget(instances_view)

        # Error description with actions and optional detail
        details_widget = QtWidgets.QWidget(self)

        # Issue title with actions on the right
        issue_header = QtWidgets.QWidget(details_widget)
        issue_title_label = AYLabel(
            parent=issue_header,
            bold=True,
            rel_text_size=3,
            elide_mode=QtCore.Qt.ElideRight,
        )
        # Title is elided before actions are collapsed into one button
        issue_title_label.setSizePolicy(
            QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred
        )
        issue_title_label.setMinimumWidth(120)
        actions_widget = PublishActionsWidget(controller, issue_header)
        action_result_widget = ActionResultWidget(details_widget)

        issue_header_layout = QtWidgets.QHBoxLayout(issue_header)
        issue_header_layout.setContentsMargins(0, 0, 0, 0)
        issue_header_layout.setSpacing(8)
        issue_header_layout.addWidget(issue_title_label, 1)
        issue_header_layout.addWidget(actions_widget, 0)

        pages_widget = QtWidgets.QWidget(details_widget)

        # Crash information
        crash_widget = CrashWidget(controller, details_widget)

        # Logs view on dark background, rest is on window background
        logs_frame = AYFrame(pages_widget, variant=AYFrame.Variants.Low)
        logs_view = InstancesLogsView(logs_frame)
        logs_frame_layout = QtWidgets.QVBoxLayout(logs_frame)
        logs_frame_layout.setContentsMargins(4, 4, 4, 4)
        logs_frame_layout.addWidget(logs_view, 1)

        # Validation details
        # Description and details inputs are in scroll
        # - single scroll for both inputs, they are forced to not use theirs
        detail_inputs_spacer = QtWidgets.QWidget(pages_widget)
        detail_inputs_spacer.setMinimumWidth(6)
        detail_inputs_spacer.setMaximumWidth(6)

        detail_input_scroll = QtWidgets.QScrollArea(pages_widget)
        detail_input_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        detail_input_scroll.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        detail_input_scroll.viewport().setAttribute(
            QtCore.Qt.WA_TranslucentBackground
        )

        detail_inputs_widget = PublishFailWidget(detail_input_scroll)
        detail_inputs_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        detail_input_scroll.setWidget(detail_inputs_widget)
        detail_input_scroll.setWidgetResizable(True)
        detail_input_scroll.setViewportMargins(0, 0, 0, 0)

        # Layout pages
        pages_layout = QtWidgets.QHBoxLayout(pages_widget)
        pages_layout.setSpacing(6)
        pages_layout.setContentsMargins(0, 0, 0, 0)
        pages_layout.addWidget(crash_widget, 1)
        pages_layout.addWidget(logs_frame, 1)
        pages_layout.addWidget(detail_inputs_spacer, 0)
        pages_layout.addWidget(detail_input_scroll, 1)

        details_layout = QtWidgets.QVBoxLayout(details_widget)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(8)
        details_layout.addWidget(issue_header, 0)
        details_layout.addWidget(action_result_widget, 0)
        details_layout.addWidget(pages_widget, 1)

        content_layout = QtWidgets.QHBoxLayout(self)
        content_layout.setSpacing(8)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(views_widget, 0)
        content_layout.addWidget(details_widget, 1)

        instances_view.selection_changed.connect(self._on_instance_selection)
        publish_error_view.selection_changed.connect(
            self._on_error_selection)
        publish_error_view.actions_menu_requested.connect(
            actions_widget.show_actions_menu
        )
        actions_widget.action_started.connect(self._on_action_started)
        action_result_widget.close_requested.connect(
            self._on_action_result_close
        )
        controller.register_event_callback(
            "publish.action.finished", self._on_action_finished
        )
        controller.register_event_callback(
            "publish.process.started", self._clear_action_results
        )
        controller.register_event_callback(
            "publish.reset.finished", self._clear_action_results
        )

        self._views_layout = views_layout
        self._views_title_label = views_title_label
        self._views_count_label = views_count_label
        self._instances_view = instances_view
        self._publish_error_view = publish_error_view

        issue_header.installEventFilter(self)

        self._issue_header = issue_header
        self._issue_title_label = issue_title_label
        self._actions_widget = actions_widget
        self._action_result_widget = action_result_widget
        self._detail_inputs_widget = detail_inputs_widget
        self._logs_view = logs_view
        self._logs_frame = logs_frame
        self._detail_inputs_spacer = detail_inputs_spacer
        self._detail_input_scroll = detail_input_scroll
        self._crash_widget = crash_widget

        self._controller: AbstractPublisherFrontend = controller

        self._publish_errors_by_id: dict[str, UIPublishErrorReport] = {}
        self._action_results_by_plugin_id: dict[str, dict[str, Any]] = {}
        self._current_plugin_id: str | None = None

    def update_data(self):
        has_validation_error = self._controller.publish_has_validation_errors()
        has_finished = self._controller.publish_has_finished()
        has_crashed = self._controller.publish_has_crashed()
        fail_info: UIFailInfo | None = None
        if has_crashed:
            fail_info = self._controller.get_publish_fail_info()

        publish_error_mode = False
        if fail_info is not None:
            publish_error_mode = fail_info.is_publish_error
        elif has_validation_error:
            publish_error_mode = True

        if publish_error_mode:
            view = self._publish_error_view
        else:
            view = self._instances_view

        self._views_layout.setCurrentWidget(view)

        self._issue_header.setVisible(publish_error_mode)
        self._actions_widget.set_visible_mode(publish_error_mode)
        self._detail_inputs_spacer.setVisible(publish_error_mode)
        self._detail_input_scroll.setVisible(publish_error_mode)

        logs_visible = publish_error_mode or has_finished or not has_crashed
        self._logs_frame.setVisible(logs_visible)
        self._crash_widget.setVisible(not logs_visible)
        if not logs_visible:
            self._crash_widget.set_fail_info(fail_info)

        # Instance view & logs update
        report = self._controller.get_publish_report()
        self._instances_view.set_report(report)
        self._logs_view.update_report(report)

        # Publish errors
        publish_errors_reports: list[UIPublishErrorReport] = (
            self._controller.get_publish_errors_reports()
        )

        publish_errors_by_id = {
            title_item.id: title_item
            for title_item in publish_errors_reports
        }

        self._publish_errors_by_id = publish_errors_by_id
        icons_by_identifier = {}
        icons_by_instance_id = {}
        for instance_id, instance_info in report.instances_by_id.items():
            identifier = instance_info.creator_identifier
            if identifier not in icons_by_identifier:
                icons_by_identifier[identifier] = get_creator_qt_icon(
                    self._controller.get_creator_icon(identifier)
                )
            icons_by_instance_id[instance_id] = (
                icons_by_identifier[identifier]
            )
        self._publish_error_view.set_errors(
            publish_errors_reports, icons_by_instance_id
        )

        title = "Products"
        count = ""
        if publish_error_mode:
            title = "Publish errors"
            if has_validation_error:
                title = "Validation issues"
            count = str(len(publish_errors_reports))
        self._views_title_label.setText(title)
        self._views_count_label.setText(count)

    def _on_instance_selection(self):
        instance_ids = self._instances_view.get_selected_instance_ids()
        self._logs_view.set_instances_filter(instance_ids)

    def _on_error_selection(self):
        title_id, instance_ids = (
            self._publish_error_view.get_selected_items())
        error_info = self._publish_errors_by_id.get(title_id)
        self._update_issue_header(error_info)
        self._current_plugin_id = None
        if error_info is not None:
            self._current_plugin_id = error_info.plugin_id
        self._action_result_widget.set_result(
            self._action_results_by_plugin_id.get(self._current_plugin_id)
        )
        if error_info is None:
            self._actions_widget.set_error_info(None)
            self._detail_inputs_widget.set_error_item(None)
            return

        self._logs_view.set_instances_filter(instance_ids)
        self._logs_view.set_plugins_filter({error_info.plugin_id})

        match_error_item = None
        for error_item in error_info.error_items:
            instance_id = error_item.instance_id or CONTEXT_ID
            if instance_id in instance_ids:
                match_error_item = error_item
                break

        self._actions_widget.set_error_info(error_info)
        self._update_actions_collapsed()
        self._detail_inputs_widget.set_error_item(
            match_error_item, error_info.title
        )

    def _on_action_started(self, label: str) -> None:
        self._action_result_widget.set_running(label)
        # Paint the running state before the action blocks the UI
        QtWidgets.QApplication.processEvents(
            QtCore.QEventLoop.ExcludeUserInputEvents
        )

    def _on_action_finished(self, event) -> None:
        plugin_id = event["plugin_id"]
        self._action_results_by_plugin_id[plugin_id] = event.data
        if plugin_id == self._current_plugin_id:
            self._action_result_widget.set_result(event.data)

    def _on_action_result_close(self) -> None:
        self._action_results_by_plugin_id.pop(self._current_plugin_id, None)
        self._action_result_widget.set_result(None)

    def _clear_action_results(self) -> None:
        self._action_results_by_plugin_id = {}
        self._action_result_widget.set_result(None)

    def eventFilter(self, obj, event):
        if obj is self._issue_header and event.type() == QtCore.QEvent.Resize:
            self._update_actions_collapsed()
        return super().eventFilter(obj, event)

    def _update_actions_collapsed(self) -> None:
        spacing = self._issue_header.layout().spacing()
        available_width = (
            self._issue_header.width()
            - self._issue_title_label.minimumWidth()
            - spacing
        )
        self._actions_widget.set_collapsed(
            available_width < self._actions_widget.full_width()
        )

    def _update_issue_header(
        self, error_info: UIPublishErrorReport | None
    ) -> None:
        title = error_info.title if error_info is not None else ""
        self._issue_title_label.setText(title)
        self._issue_title_label.setToolTip(title)


class ReportPageWidget(QtWidgets.QFrame):
    """Widgets showing report for artis.

    There are 5 possible states:
    1. Publishing did not start yet.         > Only label.
    2. Publishing is paused.                ┐
    3. Publishing successfully finished.    │> Instances with logs.
    4. Publishing crashed.                  ┘
    5. Crashed because of publish error.     > Errors with logs.

    This widget is shown if publish errors happened.

    Shows publish error titles with instances on which they happened
    and publish error detail with possible actions (repair).
    """

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        # Shown until publishing starts
        empty_widget = QtWidgets.QWidget(self)
        empty_icon_label = AYLabel(
            parent=empty_widget,
            icon="info",
            icon_size=48,
            icon_color=get_ayon_style().model.palette()[
                "--md-sys-color-on-surface-variant-dark"
            ],
        )
        header_label = AYLabel(
            parent=empty_widget, bold=True, rel_text_size=2
        )

        empty_layout = QtWidgets.QVBoxLayout(empty_widget)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_layout.setSpacing(12)
        empty_layout.addStretch(1)
        empty_layout.addWidget(empty_icon_label, 0, QtCore.Qt.AlignHCenter)
        empty_layout.addWidget(header_label, 0, QtCore.Qt.AlignHCenter)
        empty_layout.addStretch(1)

        publish_instances_widget = ReportsWidget(controller, self)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(empty_widget, 1)
        layout.addWidget(publish_instances_widget, 1)

        controller.register_event_callback(
            "publish.process.started", self._on_publish_start
        )
        controller.register_event_callback(
            "publish.reset.finished", self._on_publish_reset
        )
        controller.register_event_callback(
            "publish.process.stopped", self._on_publish_stop
        )

        self._empty_widget = empty_widget
        self._header_label = header_label
        self._publish_instances_widget = publish_instances_widget

        self._controller: AbstractPublisherFrontend = controller

    def _update_label(self):
        if not self._controller.publish_has_started():
            # This probably never happen when this widget is visible
            header_label = "Nothing to report until you run publish"
        elif self._controller.publish_has_crashed():
            header_label = "Publish error report"
        elif self._controller.publish_has_validation_errors():
            header_label = "Publish validation report"
        elif self._controller.publish_has_finished():
            header_label = "Publish success report"
        else:
            header_label = "Publish report"
        self._header_label.setText(header_label)

    def _update_state(self):
        self._update_label()
        publish_started = self._controller.publish_has_started()
        self._empty_widget.setVisible(not publish_started)
        self._publish_instances_widget.setVisible(publish_started)
        if publish_started:
            self._publish_instances_widget.update_data()

        self.updateGeometry()

    def _on_publish_start(self):
        self._update_state()

    def _on_publish_reset(self):
        self._update_state()

    def _on_publish_stop(self):
        self._update_state()
