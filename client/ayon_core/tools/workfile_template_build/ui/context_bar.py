"""Bar with navigation tabs, opened workfile, context, and execute build."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.utils import get_qt_icon
from ayon_core.ui.components import AYButton, AYLabel, AYTabBar

from ..abstract import BuildContextItem
from .constants import (
    BUILD_VIEW_PAGE,
    CREATE_VIEW_PAGE,
    SETTINGS_VIEW_PAGE,
)
from .utils import DIVIDER_COLOR, RUN_ICON, get_palette_color

_CREATE_TAB_ID = "create"
_SETTINGS_TAB_ID = "settings"
_BUILD_TAB_ID = "build"
_TAB_ID_BY_PAGE = {
    CREATE_VIEW_PAGE: _CREATE_TAB_ID,
    SETTINGS_VIEW_PAGE: _SETTINGS_TAB_ID,
    BUILD_VIEW_PAGE: _BUILD_TAB_ID,
}
_PAGE_BY_TAB_ID = {tab_id: page for page, tab_id in _TAB_ID_BY_PAGE.items()}


MENU_ARROW_SIZE = 16
MENU_ARROW_GAP = 2
# Space between the arrow and the right edge of the menu button
MENU_ARROW_MARGIN = 6


class _MenuButton(AYButton):
    """Button with an arrow after its label, so it reads as a menu."""

    def __init__(self, *args, **kwargs):
        base_tooltip = kwargs.get("tooltip", "")
        super().__init__(*args, **kwargs)
        scale = max(1.0, self.fontMetrics().height() / 14.0)
        self._arrow_size = int(MENU_ARROW_SIZE * scale)
        self._arrow_gap = int(MENU_ARROW_GAP * scale)
        self._arrow_margin = int(MENU_ARROW_MARGIN * scale)
        self._full_text = super().text()
        self._base_tooltip = base_tooltip or self.toolTip()
        self._apply_elide()

    def sizeHint(self) -> QtCore.QSize:
        size = super().sizeHint()
        font_metrics = self.fontMetrics()
        extra_width = max(
            0,
            font_metrics.horizontalAdvance(self._full_text)
            - font_metrics.horizontalAdvance(self.text()),
        )
        # The arrow is painted inside the button but is not part of the
        #   base button size hint; reserve its space as well.
        arrow_width = (
            self._arrow_size + self._arrow_gap + self._arrow_margin
        )
        return QtCore.QSize(
            size.width() + extra_width + arrow_width,
            size.height(),
        )

    def minimumSizeHint(self) -> QtCore.QSize:
        size = super().minimumSizeHint()
        return QtCore.QSize(
            self._arrow_size + self._arrow_gap + self._arrow_margin + 24,
            size.height(),
        )

    def setText(self, text: str) -> None:
        self._full_text = text
        self._apply_elide()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        full_text = getattr(self, "_full_text", "")
        icon_width = 0
        if not self.icon().isNull():
            icon_width = self.iconSize().width() + 8
        available_width = (
            self.width()
            - icon_width
            - self._arrow_size
            - self._arrow_gap
            - self._arrow_margin
        )
        if available_width > 24:
            text = self.fontMetrics().elidedText(
                full_text,
                QtCore.Qt.ElideMiddle,
                available_width,
            )
        else:
            text = full_text
        QtWidgets.QPushButton.setText(self, text)

        tooltip = full_text
        base_tooltip = getattr(self, "_base_tooltip", "")
        if base_tooltip:
            tooltip = "{}\n\n{}".format(full_text, base_tooltip)
        self.setToolTip(tooltip)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        super().paintEvent(event)
        color = self._icon_color.name()
        icon = get_qt_icon({
            "type": "material-symbols",
            "name": "expand_more",
            "color": color,
        })
        # The label is drawn from the left, the arrow takes the space
        #   added in 'sizeHint' at the right.
        rect = self.rect()
        arrow_rect = QtCore.QRect(
            rect.right() - self._arrow_margin - self._arrow_size,
            rect.center().y() - (self._arrow_size // 2) + 1,
            self._arrow_size,
            self._arrow_size,
        )
        painter = QtGui.QPainter(self)
        mode = (
            QtGui.QIcon.Mode.Normal
            if self.isEnabled()
            else QtGui.QIcon.Mode.Disabled
        )
        icon.paint(painter, arrow_rect, QtCore.Qt.AlignCenter, mode)
        painter.end()


class ContextBarWidget(AYTabBar):
    """Navigation tabs, opened workfile info, context pill, and execute.

    Signals:
        context_change_requested: User wants to choose a different context.
        context_reset_requested: User wants to use the context of the scene.
        execute_build_requested: User wants to populate all placeholders.
        page_changed: User switched between Create, Settings, and Build.

    """
    context_change_requested = QtCore.Signal()
    context_reset_requested = QtCore.Signal()
    execute_build_requested = QtCore.Signal()
    page_changed = QtCore.Signal(int)

    def __init__(
        self,
        margin: int,
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(parent, variant=AYTabBar.Variants.Underline)

        # Add tabs first: AYTabBar.add_tab inserts at the tab count index.
        create_page_btn = self.add_tab("Create", _CREATE_TAB_ID)
        create_page_btn.setToolTip(
            "Create placeholders from categories and default presets."
        )
        settings_page_btn = self.add_tab("Settings", _SETTINGS_TAB_ID)
        settings_page_btn.setToolTip(
            "Adjust settings of created placeholders."
        )
        build_page_btn = self.add_tab("Build", _BUILD_TAB_ID)
        build_page_btn.setToolTip(
            "Switch context, build from template, or clean loaded assets."
        )

        icon_label = AYLabel(parent=self, icon="layers", icon_size=20)
        workfile_label = AYLabel(
            parent=self, dim=True, elide_mode=QtCore.Qt.ElideMiddle
        )
        workfile_label.setMaximumWidth(260)
        workfile_label.setSizePolicy(
            QtWidgets.QSizePolicy.Preferred,
            QtWidgets.QSizePolicy.Preferred,
        )
        host_label = AYLabel(parent=self, dim=True)
        workfile_divider = QtWidgets.QWidget(self)
        workfile_divider.setFixedSize(1, 16)
        workfile_divider.setStyleSheet(
            f"background: {get_palette_color(DIVIDER_COLOR)};"
        )

        context_btn = _MenuButton(
            "",
            parent=self,
            variant=AYButton.Variants.Surface,
            icon="folder",
            tooltip="Context used for presets, previews, and execution.",
        )
        reset_btn = AYButton(
            parent=self,
            variant=AYButton.Variants.Surface,
            icon="undo",
            tooltip="Reset to the context of the opened scene.",
        )
        reset_btn.setVisible(False)

        execute_build_btn = AYButton(
            "Execute",
            parent=self,
            variant=AYButton.Variants.Surface,
            icon=RUN_ICON,
            tooltip=(
                "Execute: run every placeholder already in the open"
                " scene for the context."
            ),
        )
        execute_build_btn.setEnabled(False)

        # Match Publisher header: icon before tabs, everything inside the
        # tab bar so its bottom underline spans the full window width.
        header_layout = self.layout()
        header_layout.setContentsMargins(margin + 2, 8, margin, 4)
        header_layout.insertWidget(0, icon_label, 0)
        header_layout.insertSpacing(1, 8)
        self.add_corner_widget(workfile_label)
        self.add_corner_widget(host_label)
        header_layout.addSpacing(2)
        self.add_corner_widget(workfile_divider)
        header_layout.addSpacing(2)
        self.add_corner_widget(context_btn)
        self.add_corner_widget(reset_btn)
        self.add_corner_widget(execute_build_btn)

        context_btn.clicked.connect(self.context_change_requested)
        reset_btn.clicked.connect(self.context_reset_requested)
        execute_build_btn.clicked.connect(self.execute_build_requested)
        self.tab_changed.connect(self._on_tab_changed)

        self._workfile_label = workfile_label
        self._host_label = host_label
        self._workfile_divider = workfile_divider
        self._context_btn = context_btn
        self._reset_btn = reset_btn
        self._execute_build_btn = execute_build_btn
        self._execute_build_tooltip = execute_build_btn.toolTip()
        self._create_page_btn = create_page_btn
        self._settings_page_btn = settings_page_btn
        self._build_page_btn = build_page_btn
        self._placeholders_page_btn = settings_page_btn
        self._template_page_btn = build_page_btn
        self._current_page = CREATE_VIEW_PAGE
        self._is_context_override = False
        self._updating_page = False

    def _on_tab_changed(self, _old_id: str, new_id: str) -> None:
        if self._updating_page:
            return
        page_index = _PAGE_BY_TAB_ID.get(new_id)
        if page_index is not None:
            self.page_changed.emit(page_index)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_responsive_state()

    def _update_responsive_state(self) -> None:
        """Drop secondary labels when the bar is narrow at this font scale."""
        scale = max(1.0, self.fontMetrics().height() / 14.0)
        self._host_label.setVisible(self.width() >= int(520 * scale))
        show_workfile = self.width() >= int(460 * scale)
        self._workfile_label.setVisible(show_workfile)
        self._workfile_divider.setVisible(show_workfile)

    def set_workfile(
        self, workfile_name: Optional[str], host_name: str
    ) -> None:
        """Show the opened workfile.

        Args:
            workfile_name (Optional[str]): File name of the workfile. None
                when the scene is not saved.
            host_name (str): Name of the host.

        """
        text = workfile_name or "Unsaved scene"
        self._workfile_label.setText(text)
        self._workfile_label.setToolTip(text)
        self._host_label.setText(host_name)

    def set_build_context(self, context_item: BuildContextItem) -> None:
        """Show the context used for presets, previews, and execution.

        Args:
            context_item (BuildContextItem): The active context.

        """
        self._is_context_override = context_item.is_override
        self._context_btn.setText(context_item.label)
        # Highlight overridden context so users immediately notice presets,
        # previews, and runs are not targeting the opened scene context.
        self._context_btn.set_variant(
            AYButton.Variants.Filled
            if context_item.is_override
            else AYButton.Variants.Surface
        )
        self._update_context_visibility()

    def set_context_enabled(self, enabled: bool) -> None:
        """Allow choosing a different context.

        Args:
            enabled (bool): Context can be changed.

        """
        self._context_btn.setEnabled(enabled)

    def _update_context_visibility(self) -> None:
        self._context_btn.setVisible(True)
        self._reset_btn.setVisible(self._is_context_override)

    def set_execute_build_enabled(
        self, enabled: bool, reason: Optional[str] = None
    ) -> None:
        """Allow populating all placeholders.

        Args:
            enabled (bool): All placeholders can be run.
            reason (Optional[str]): Tooltip explaining why running is not
                possible.

        """
        self._execute_build_btn.setEnabled(enabled)
        self._execute_build_btn.setToolTip(
            reason or self._execute_build_tooltip
        )

    def set_current_page(self, page_index: int) -> None:
        """Update switcher tab highlights and page-specific actions."""
        self._current_page = page_index
        tab_id = _TAB_ID_BY_PAGE.get(page_index)
        if tab_id is not None:
            self._updating_page = True
            try:
                self.set_current_tab(tab_id)
            finally:
                self._updating_page = False
        self._execute_build_btn.setVisible(page_index != BUILD_VIEW_PAGE)
        self._update_context_visibility()
