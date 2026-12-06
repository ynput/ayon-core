from __future__ import annotations

import math

from qtmaterialsymbols import get_icon
from qtpy import QtCore, QtGui, QtWidgets

from ..color_utils import PillColors, compute_color_for_contrast
from ..style_types import get_ayon_style
from ..variants import QFrameVariants
from .buttons import AYButton
from .frame import AYFrame
from .label import AYLabel


PILL_RADIUS = 4
PILL_PADDING = 6
PILL_ICON_PADDING = 4
PILL_ICON_SIZE = 16
PILL_GAP = 4


def value_pill_width(
    metrics: QtGui.QFontMetricsF, text: str, icon: str | None = None
) -> int:
    """Width a value pill needs to show ``text`` in full.

    Args:
        metrics: Metrics of the font the pill is painted with.
        text: Pill label.
        icon: Material Symbol shown before the label.
    """
    if icon:
        left = PILL_ICON_PADDING + PILL_ICON_SIZE + PILL_GAP
    else:
        left = PILL_PADDING
    return left + math.ceil(metrics.horizontalAdvance(text)) + PILL_PADDING


def paint_value_pill(
    painter: QtGui.QPainter,
    rect: QtCore.QRect,
    text: str,
    colors: PillColors,
    icon: str | None = None,
) -> None:
    """Paint a coloured value (status, tag) as a pill filling ``rect``.

    The label elides when ``rect`` is narrower than
    :func:`value_pill_width`.

    Args:
        painter: Painter with the font to use.
        rect: Pill geometry.
        text: Pill label.
        colors: Pill colours, see :func:`get_pill_colors`.
        icon: Material Symbol shown before the label.
    """
    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    pill = QtCore.QRectF(rect)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor(colors.background))
    painter.drawRoundedRect(pill, PILL_RADIUS, PILL_RADIUS)
    if colors.border:
        painter.setPen(QtGui.QPen(QtGui.QColor(colors.border), 1))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(
            pill.adjusted(0.5, 0.5, -0.5, -0.5),
            PILL_RADIUS - 0.5,
            PILL_RADIUS - 0.5,
        )

    x = rect.left()
    if icon:
        x += PILL_ICON_PADDING
        icon_rect = QtCore.QRect(
            x,
            rect.top() + (rect.height() - PILL_ICON_SIZE) // 2,
            PILL_ICON_SIZE,
            PILL_ICON_SIZE,
        )
        get_icon(icon, color=colors.text).paint(
            painter, icon_rect, QtCore.Qt.AlignmentFlag.AlignCenter
        )
        x += PILL_ICON_SIZE + PILL_GAP
    else:
        x += PILL_PADDING
    text_rect = QtCore.QRect(
        x, rect.top(), rect.right() + 1 - PILL_PADDING - x, rect.height()
    )
    painter.setPen(QtGui.QColor(colors.text))
    painter.drawText(
        text_rect,
        QtCore.Qt.AlignmentFlag.AlignVCenter
        | QtCore.Qt.AlignmentFlag.AlignLeft,
        painter.fontMetrics().elidedText(
            text, QtCore.Qt.TextElideMode.ElideRight, text_rect.width()
        ),
    )
    painter.restore()


class AYValuePill(QtWidgets.QWidget):
    """A coloured value (status, tag) shown as a pill.

    Args:
        text: Pill label.
        colors: Pill colours, see :func:`get_pill_colors`.
        icon: Material Symbol shown before the label.
        parent: Parent widget.
    """

    PILL_HEIGHT = 20

    def __init__(
        self,
        text: str,
        colors: PillColors,
        icon: str | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._colors = colors
        self._icon = icon
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(
            value_pill_width(
                QtGui.QFontMetricsF(self.font()), self._text, self._icon
            ),
            self.PILL_HEIGHT,
        )

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setFont(self.font())
        paint_value_pill(
            painter, self.rect(), self._text, self._colors, self._icon
        )


class AYTag(AYFrame):
    """A widget used to display a tag as a pill with a color and text,
    a delete and an expand button."""

    tag_removed = QtCore.Signal(str)
    tag_expanded = QtCore.Signal(str)

    def __init__(
        self,
        name: str,
        color: QtGui.QColor,
        label: str | None = None,
        parent=None,
    ):
        super().__init__(parent, variant=QFrameVariants.Tag, margin=0)
        self._tag_name = name
        self._tag_label = label
        self._bg_color = color
        self._fg_color = None
        self.setStyle(get_ayon_style())
        self.init_ui()

    @property
    def background_color(self) -> QtGui.QColor:
        return self._bg_color

    @property
    def foreground_color(self) -> QtGui.QColor:
        if self._fg_color is None:
            self._fg_color = compute_color_for_contrast(
                self._bg_color.toTuple(),
                (0, 0, 0, 255),
            )
        return self._fg_color

    def init_ui(self):
        self.lyt = QtWidgets.QHBoxLayout(self)
        self.lyt.setContentsMargins(2, 2, 2, 2)
        self.lyt.setSpacing(4)
        self.lyt.setSizeConstraint(
            QtWidgets.QLayout.SizeConstraint.SetMinimumSize
        )

        self.delete_button = AYButton(
            icon="close",
            icon_color=self.foreground_color.name(),
            icon_size=16,
            variant=AYButton.Variants.Tag,
            contrast_color=self.background_color,
            tooltip=f"Remove tag {self._tag_name!r}",
        )

        self.label = AYLabel(
            self._tag_label or self._tag_name,
            variant=AYLabel.Variants.Tag,
            text_color=self.foreground_color.name(),
            contrast_color=self.background_color,
        )
        self.label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Minimum,
            QtWidgets.QSizePolicy.Policy.Minimum,
        )

        self.expand_button = AYButton(
            icon="arrow_drop_down",
            icon_color=self.foreground_color.name(),
            icon_size=16,
            variant=AYButton.Variants.Tag,
            contrast_color=self.background_color,
            tooltip=f"Expand tag {self._tag_name!r}",
        )

        self.lyt.addWidget(self.delete_button)
        self.lyt.addWidget(self.label)
        self.lyt.addWidget(self.expand_button)

        self.delete_button.clicked.connect(self._delete_tag)
        self.expand_button.clicked.connect(self._expand_tag)

    def _delete_tag(self):
        self.tag_removed.emit(self._tag_name)

    def _expand_tag(self):
        self.tag_expanded.emit(self._tag_name)


if __name__ == "__main__":
    from ..tester import Style, test
    from .container import AYContainer

    def _connect_signals(w: QtWidgets.QWidget):
        w.tag_removed.connect(lambda x: print(f"Tag removed: {x!r}"))
        w.tag_expanded.connect(lambda x: print(f"Tag expanded: {x!r}"))

    def _build():
        w = AYContainer(
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Low,
            layout_margin=10,
            layout_spacing=4,
        )
        wlyt = w.layout()
        if wlyt:
            wlyt.setSizeConstraint(
                QtWidgets.QLayout.SizeConstraint.SetFixedSize,
            )

        w.add_widget(AYTag("red", QtGui.QColor("#ff4444")))
        w.add_widget(AYTag("green", QtGui.QColor("#44ff44")))
        w.add_widget(AYTag("blue", QtGui.QColor("#4444ff")))
        w.add_widget(AYTag("red_desat", QtGui.QColor("#ff9999")))
        w.add_widget(AYTag("green_desat", QtGui.QColor("#99ff99")))
        w.add_widget(
            AYTag(
                "blue_desat", QtGui.QColor("#9999ff"), label="Desaturated Blue"
            )
        )
        w.add_widget(AYTag("redDark", QtGui.QColor("#553333")))
        w.add_widget(AYTag("greenDark", QtGui.QColor("#335533")))
        w.add_widget(
            AYTag("blueDark", QtGui.QColor("#333355"), label="Dark Blue")
        )

        for child in w.children():
            if isinstance(child, AYTag):
                _connect_signals(child)

        return w

    test(_build, style=Style.AYONStyleOverCSS)
