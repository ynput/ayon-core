"""Icon and message shown in place of an empty view."""

from __future__ import annotations

from qtmaterialsymbols import get_icon
from qtpy import QtWidgets
from qtpy.QtCore import QRect, QSize, Qt
from qtpy.QtGui import QColor, QFontInfo, QPainter, QPaintEvent

from ..style_types import get_ayon_style
from ..variants import AYEmptyPlaceholderVariants
from .label import AYLabel


class _PlaceholderIcon(QtWidgets.QWidget):
    """Icon on a circle, the circle is not drawn when transparent."""

    def __init__(
        self,
        icon_name: str,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_size = 64
        self._padding = 8
        self._icon_color = QColor()
        self._bg_color = QColor()
        self._icon = None

    def set_style(self, style) -> None:
        self._icon_size = style.get("icon-size", 32)
        self._padding = style.get("icon-padding", 8)
        self._icon_color = QColor(style.get("icon-color", "#d3e5f6"))
        self._bg_color = QColor(
            style.get("icon-background-color", "transparent")
        )
        size = self._icon_size + 2 * self._padding
        self.setFixedSize(QSize(size, size))
        self._update_icon()

    def set_icon(self, icon_name: str) -> None:
        if icon_name != self._icon_name:
            self._icon_name = icon_name
            self._update_icon()

    def _update_icon(self) -> None:
        self._icon = get_icon(
            self._icon_name, color=self._icon_color.name(), fill=False
        )
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._bg_color.alpha():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._bg_color)
            painter.drawEllipse(self.rect())
        if self._icon is not None:
            self._icon.paint(
                painter,
                QRect(
                    self._padding,
                    self._padding,
                    self._icon_size,
                    self._icon_size,
                ),
            )
        painter.end()


class AYEmptyPlaceholder(QtWidgets.QWidget):
    """Icon and message centred in the widget, for a view without items.

    Desktop counterpart of the frontend 'EmptyPlaceholder', at the size of
    its compact variant to suit smaller tool windows. Use the 'Muted'
    variant for a prompt that waits for something else, e.g. a selection
    elsewhere.

    Args:
        text: Message.
        icon: Material Symbols icon name.
        parent: Parent widget.
        variant: Style variant.
    """

    Variants = AYEmptyPlaceholderVariants

    def __init__(
        self,
        text: str = "",
        icon: str = "info",
        parent: QtWidgets.QWidget | None = None,
        variant: Variants = Variants.Default,
    ) -> None:
        super().__init__(parent)

        icon_widget = _PlaceholderIcon(icon, self)

        label = AYLabel(text, flexible=True, parent=self)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Label without alignment gets the full width to wrap the text
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.addStretch(1)
        layout.addWidget(icon_widget, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(label, 0)
        layout.addStretch(1)

        self._layout = layout
        self._icon_widget = icon_widget
        self._label = label
        self._variant = None
        self.set_variant(variant)

    def text(self) -> str:
        return self._label.text()

    def set_text(self, text: str) -> None:
        self._label.setText(text)

    def set_icon(self, icon: str) -> None:
        self._icon_widget.set_icon(icon)

    def variant(self) -> Variants:
        return self._variant

    def set_variant(self, variant: Variants) -> None:
        if variant == self._variant:
            return
        self._variant = variant
        style = get_ayon_style().model.get_style(
            "AYEmptyPlaceholder", variant.value
        )
        self._icon_widget.set_style(style)
        self._label.set_text_color(style.get("color", "#f4f5f5"))
        # Size is in pixels like on the frontend, label takes points
        base_size = QFontInfo(
            get_ayon_style().model.base_font
        ).pointSizeF()
        self._label.set_rel_text_size(
            style.get("font-size", 16) * 0.75 - base_size
        )
        self._layout.setSpacing(style.get("spacing", 12))
