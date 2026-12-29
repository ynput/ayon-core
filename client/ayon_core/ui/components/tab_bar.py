from __future__ import annotations

from qtpy import QtCore, QtGui, QtWidgets

from ..style_types import get_ayon_style, get_ayon_style_data
from ..variants import AYTabBarVariants, QPushButtonVariants
from .buttons import AYButton
from .layouts import AYHBoxLayout

# Space between icon and label drawn by the button drawer
_ICON_GAP = 3
_BADGE_GAP = 6


class _TabButton(AYButton):
    tab_clicked = QtCore.Signal(str)

    def __init__(
        self,
        identifier: str,
        label: str,
        icon: str | None,
        variant: QPushButtonVariants,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(
            label, parent, variant=variant, icon=icon, checkable=True
        )
        self._identifier = identifier
        self._active = False
        self._badge_text = ""
        self._badge_color: QtGui.QColor | None = None
        self._badge_text_color: QtGui.QColor | None = None

        self.clicked.connect(self._on_click)

    def set_active(self, active: bool) -> None:
        self._active = active
        self.setChecked(active)

    def set_badge(
        self,
        text: str,
        color: str | None = None,
        text_color: str | None = None,
    ) -> None:
        """Show small count badge after the label."""
        self._badge_text = text
        self._badge_color = QtGui.QColor(color) if color else None
        self._badge_text_color = (
            QtGui.QColor(text_color) if text_color else None
        )
        # Label is drawn on the left to leave room for the badge
        self._label_alignment = QtCore.Qt.AlignLeft if text else None
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QtCore.QSize:
        size = super().sizeHint()
        if self._badge_text:
            size.setWidth(
                size.width() + self._get_badge_rect().width() + _BADGE_GAP
            )
        return size

    def _get_badge_font(self) -> QtGui.QFont:
        font = QtGui.QFont(self.font())
        font.setPointSizeF(max(font.pointSizeF() - 2, 6))
        font.setBold(True)
        return font

    def _get_badge_rect(self) -> QtCore.QRect:
        metrics = QtGui.QFontMetrics(self._get_badge_font())
        height = metrics.height() + 2
        width = max(height, metrics.horizontalAdvance(self._badge_text) + 8)
        return QtCore.QRect(0, 0, width, height)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        super().paintEvent(event)
        if not self._badge_text or self._badge_color is None:
            return

        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        # With QSS 'self.style()' does not know paddings of the variant
        content_rect = get_ayon_style().subElementRect(
            QtWidgets.QStyle.SE_PushButtonContents, option, self
        )
        label_width = self.fontMetrics().horizontalAdvance(self.text())
        if self._icon:
            label_width += self._icon_size + _ICON_GAP
        rect = self._get_badge_rect()
        left = content_rect.left() + label_width + _BADGE_GAP
        rect.moveTopLeft(
            QtCore.QPoint(left, (self.height() - rect.height()) // 2)
        )

        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(self._badge_color)
        radius = rect.height() / 2
        painter.drawRoundedRect(rect, radius, radius)
        painter.setFont(self._get_badge_font())
        painter.setPen(self._badge_text_color or QtGui.QColor("black"))
        painter.drawText(rect, QtCore.Qt.AlignCenter, self._badge_text)

    def _on_click(self) -> None:
        # Only 'AYTabBar.set_current_tab' changes the checked state
        self.setChecked(self._active)
        self.tab_clicked.emit(self._identifier)


class AYTabBar(QtWidgets.QWidget):
    """Row of tabs with one current tab.

    The bar does not hold the pages, connect 'tab_changed' to show the page
        of the current tab.
    """

    Variants = AYTabBarVariants
    # Previous and current tab identifier
    tab_changed = QtCore.Signal(str, str)

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        variant: AYTabBarVariants = AYTabBarVariants.Default,
    ) -> None:
        super().__init__(parent)

        style_data = get_ayon_style_data("AYTabBar", variant.value)

        layout = AYHBoxLayout(self, margin=0, spacing=style_data["spacing"])
        layout.setContentsMargins(*style_data["padding"])
        layout.addStretch(1)

        self._style_data = style_data
        self._layout = layout
        self._current_identifier: str | None = None
        self._buttons_by_identifier: dict[str, _TabButton] = {}

    def add_tab(
        self,
        label: str,
        identifier: str,
        icon: str | None = None,
    ) -> AYButton:
        button = _TabButton(
            identifier,
            label,
            icon,
            QPushButtonVariants(self._style_data["tab-variant"]),
            self,
        )
        button.tab_clicked.connect(self.set_current_tab)
        self._layout.insertWidget(len(self._buttons_by_identifier), button, 0)
        self._buttons_by_identifier[identifier] = button

        if self._current_identifier is None:
            self.set_current_tab(identifier)
        return button

    def add_corner_widget(self, widget: QtWidgets.QWidget) -> None:
        """Add a widget to the right end of the bar."""
        self._layout.addWidget(widget, 0)

    def current_tab(self) -> str | None:
        return self._current_identifier

    def is_current_tab(self, identifier: str) -> bool:
        return self._current_identifier == identifier

    def set_current_tab(self, identifier: str) -> None:
        if identifier == self._current_identifier:
            return

        new_btn = self._buttons_by_identifier.get(identifier)
        if new_btn is None:
            return

        old_identifier = self._current_identifier
        old_btn = self._buttons_by_identifier.get(old_identifier)
        self._current_identifier = identifier

        if old_btn is not None:
            old_btn.set_active(False)
        new_btn.set_active(True)
        self.update()
        self.tab_changed.emit(old_identifier, identifier)

    def set_tab_badge(
        self,
        identifier: str,
        text: str,
        color: str | None = None,
        text_color: str | None = None,
    ) -> None:
        button = self._buttons_by_identifier.get(identifier)
        if button is not None:
            button.set_badge(text, color, text_color)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        line_width = self._style_data["line-width"]
        if not line_width:
            return
        painter = QtGui.QPainter(self)
        width = self.width()
        height = self.height()
        painter.fillRect(
            QtCore.QRect(0, height - line_width, width, line_width),
            QtGui.QColor(self._style_data["line-color"]),
        )
        button = self._buttons_by_identifier.get(self._current_identifier)
        current_width = self._style_data["current-line-width"]
        if button is None or not current_width:
            return
        # Drawn over the line of the bar
        painter.fillRect(
            QtCore.QRect(
                button.x(),
                height - current_width,
                button.width(),
                current_width,
            ),
            QtGui.QColor(self._style_data["current-line-color"]),
        )
