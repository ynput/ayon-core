"""Bar with the opened workfile and the context used to test it."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.utils import get_qt_icon
from ayon_core.ui.components import AYButton, AYContainer, AYLabel

from ..abstract import BuildContextItem
from .constants import PLACEHOLDERS_VIEW_PAGE, TEMPLATE_BUILD_VIEW_PAGE
from .placeholder_icons import RUN_ICON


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


class ContextBarWidget(AYContainer):
    """Opened workfile, the context to preview and test it in and a test
    build.

    Signals:
        context_change_requested: User wants to choose a different context.
        context_reset_requested: User wants to use the context of the scene.
        execute_build_requested: User wants to populate all placeholders.
        page_changed: User switched between Placeholders and Template Build.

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
        super().__init__(
            parent,
            layout=AYContainer.Layout.HBox,
            layout_margin=margin,
            layout_spacing=6,
        )

        icon_label = AYLabel(parent=self, icon="layers", icon_size=20)
        workfile_label = AYLabel(
            parent=self, bold=True, elide_mode=QtCore.Qt.ElideMiddle
        )
        host_label = AYLabel(parent=self, dim=True)

        context_label = AYLabel("Context", parent=self, dim=True)
        context_btn = _MenuButton(
            "",
            parent=self,
            variant=AYButton.Variants.Surface,
            icon="folder",
            tooltip=(
                "Context: previews and executions use this folder and"
                " task.\n"
                "Click to choose a different context."
            ),
        )
        # Icon only, so the bar still fits a narrow window
        reset_btn = AYButton(
            parent=self,
            variant=AYButton.Variants.Surface,
            icon="undo",
            tooltip=(
                "Reset: preview and run in the context of the scene again"
            ),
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
        placeholders_page_btn = AYButton(
            "Placeholders",
            parent=self,
            variant=AYButton.Variants.Filled,
            icon="layers",
            tooltip="Manage and execute placeholders in the current scene.",
        )
        template_page_btn = AYButton(
            "Workfile Template",
            parent=self,
            variant=AYButton.Variants.Surface,
            icon="build",
            tooltip=(
                "Open or build the scene from the configured workfile"
                " template."
            ),
        )

        # Actions are grouped as: page switcher, context, then execute
        #   placeholders for the active context.
        controls_widget = AYContainer(
            self,
            layout=AYContainer.Layout.HBox,
            layout_spacing=6,
        )
        controls_widget.add_widget(placeholders_page_btn)
        controls_widget.add_widget(template_page_btn)
        controls_widget.layout().addSpacing(6)
        controls_widget.add_widget(context_label)
        controls_widget.add_widget(context_btn)
        controls_widget.add_widget(reset_btn)
        controls_widget.layout().addSpacing(6)
        controls_widget.add_widget(execute_build_btn)

        self.add_widget(icon_label)
        self.add_widget(workfile_label)
        self.add_widget(host_label)
        self.addStretch(1)
        self.add_widget(controls_widget)

        context_btn.clicked.connect(self.context_change_requested)
        reset_btn.clicked.connect(self.context_reset_requested)
        execute_build_btn.clicked.connect(self.execute_build_requested)
        placeholders_page_btn.clicked.connect(
            lambda: self.page_changed.emit(PLACEHOLDERS_VIEW_PAGE)
        )
        template_page_btn.clicked.connect(
            lambda: self.page_changed.emit(TEMPLATE_BUILD_VIEW_PAGE)
        )

        self._workfile_label = workfile_label
        self._host_label = host_label
        self._context_label = context_label
        self._context_btn = context_btn
        self._reset_btn = reset_btn
        self._controls_widget = controls_widget
        self._execute_build_btn = execute_build_btn
        self._execute_build_tooltip = execute_build_btn.toolTip()
        self._placeholders_page_btn = placeholders_page_btn
        self._template_page_btn = template_page_btn

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_responsive_state()

    def _update_responsive_state(self) -> None:
        """Drop secondary labels when the bar is narrow at this font scale."""
        scale = max(1.0, self.fontMetrics().height() / 14.0)
        width = self.width()
        self._host_label.setVisible(width >= int(520 * scale))
        self._context_label.setVisible(width >= int(640 * scale))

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
        """Show the context placeholders are previewed and built in.

        Args:
            context_item (BuildContextItem): The context.

        """
        self._context_btn.setText(context_item.label)
        # A different context changes what all previews and runs do, so
        #   it uses the accent color until it is reset.
        self._context_btn.set_variant(
            AYButton.Variants.Filled
            if context_item.is_override
            else AYButton.Variants.Surface
        )
        self._reset_btn.setVisible(context_item.is_override)

    def set_context_enabled(self, enabled: bool) -> None:
        """Allow to choose a different context.

        Args:
            enabled (bool): Context can be changed.

        """
        self._context_btn.setEnabled(enabled)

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
        """Update switcher button highlights and page-specific actions."""
        is_placeholders = page_index == PLACEHOLDERS_VIEW_PAGE
        self._placeholders_page_btn.set_variant(
            AYButton.Variants.Filled
            if is_placeholders
            else AYButton.Variants.Surface
        )
        self._template_page_btn.set_variant(
            AYButton.Variants.Surface
            if is_placeholders
            else AYButton.Variants.Filled
        )
        self._execute_build_btn.setVisible(is_placeholders)
