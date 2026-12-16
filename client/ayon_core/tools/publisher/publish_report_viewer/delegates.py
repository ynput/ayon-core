from __future__ import annotations

import collections

from qtmaterialsymbols import get_icon
from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.style import get_objected_colors
from ayon_core.ui.style_types import get_ayon_style

from .constants import (
    ITEM_IS_GROUP_ROLE,
    ITEM_ERRORED_ROLE,
    PLUGIN_SKIPPED_ROLE,
    PLUGIN_PASSED_ROLE,
    PLUGIN_WARNED_ROLE,
    INSTANCE_REMOVED_ROLE
)

colors = {
    "ok": QtGui.QColor("#77AE24"),
}


class GroupItemDelegate(QtWidgets.QStyledItemDelegate):
    """Delegate painting items with status icon and sections as cards."""

    _item_icons_by_name_and_size = collections.defaultdict(dict)

    _chevron_icons = {}
    radius = 4
    # Left padding of status dots and chevrons, and start of the text
    content_x = 3
    text_x = 22

    _item_pix_offset_ratio = 1.0 / 5.0
    _item_border_size = 1.0 / 7.0

    def __init__(self, parent):
        super().__init__(parent)
        palette = get_ayon_style().model.palette()
        self._card_colors = (
            QtGui.QColor(palette["--md-sys-color-surface-container-high-dark"]),
            QtGui.QColor(
                palette["--md-sys-color-surface-container-high-dark-hover"]
            ),
        )
        self._text_color = QtGui.QColor(
            palette["--md-sys-color-on-surface-dark"]
        )
        self._count_color = QtGui.QColor(
            palette["--md-ref-palette-neutral-variant50"]
        )
        self._icon_color = palette["--md-sys-color-on-surface-variant-dark"]

    def _get_chevron_icon(self, expanded: bool) -> QtGui.QIcon:
        name = "expand_more" if expanded else "chevron_right"
        icon = self._chevron_icons.get(name)
        if icon is None:
            icon = get_icon(name, color=self._icon_color)
            self._chevron_icons[name] = icon
        return icon

    @classmethod
    def _get_icon(cls, name, size):
        icons_by_size = cls._item_icons_by_name_and_size[name]
        if icons_by_size and size in icons_by_size:
            return icons_by_size[size]

        offset = int(size * cls._item_pix_offset_ratio)
        offset_size = size - (2 * offset)
        pix = QtGui.QPixmap(size, size)
        pix.fill(QtCore.Qt.transparent)

        painter = QtGui.QPainter(pix)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)

        draw_ellipse = True
        if name == "error":
            color = QtGui.QColor(
                get_ayon_style().model.palette()["--md-ref-palette-error60"]
            )
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(color)

        elif name == "skipped":
            color = QtGui.QColor(QtCore.Qt.white)
            pen = QtGui.QPen(color)
            pen.setWidth(int(size * cls._item_border_size))
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.transparent)

        elif name == "warning":
            color = get_objected_colors("publisher", "warning").get_qcolor()
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(color)

        elif name == "passed":
            color = QtGui.QColor(colors["ok"])
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(color)

        elif name == "removed":
            draw_ellipse = False

            offset = offset * 1.5
            p1 = QtCore.QPoint(offset, offset)
            p2 = QtCore.QPoint(size - offset, size - offset)
            p3 = QtCore.QPoint(offset, size - offset)
            p4 = QtCore.QPoint(size - offset, offset)

            pen = QtGui.QPen(QtCore.Qt.white)
            pen.setWidth(offset_size / 4)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.transparent)
            painter.drawLine(p1, p2)
            painter.drawLine(p3, p4)

        else:
            color = QtGui.QColor(QtCore.Qt.white)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(color)

        if draw_ellipse:
            painter.drawEllipse(offset, offset, offset_size, offset_size)

        painter.end()

        cls._item_icons_by_name_and_size[name][size] = pix

        return pix

    def _paint_card(self, painter, option, color) -> QtCore.QRectF:
        rect = QtCore.QRectF(option.rect).adjusted(0, 1, 0, -1)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, self.radius, self.radius)
        painter.restore()
        return rect

    def paint(self, painter, option, index):
        if index.data(ITEM_IS_GROUP_ROLE):
            self.group_item_paint(painter, option, index)
        else:
            self.item_paint(painter, option, index)

    def item_paint(self, painter, option, index):
        self.initStyleOption(option, index)

        widget = option.widget
        if widget:
            style = widget.style()
        else:
            style = QtWidgets.QApplicaion.style()

        style.proxy().drawPrimitive(
            QtWidgets.QStyle.PE_PanelItemViewItem, option, painter, widget
        )
        if (
            option.state & QtWidgets.QStyle.State_MouseOver
            and not option.state & QtWidgets.QStyle.State_Selected
        ):
            self._paint_card(painter, option, self._card_colors[0])
        _rect = style.proxy().subElementRect(
            QtWidgets.QStyle.SE_ItemViewItemText, option, widget
        )
        bg_rect = QtCore.QRectF(option.rect)
        bg_rect.setY(_rect.y())
        bg_rect.setHeight(_rect.height())

        icon_size = int(bg_rect.height())
        icon_offset = int(icon_size * self._item_pix_offset_ratio)
        label_rect = QtCore.QRectF(
            bg_rect.x() + self.text_x,
            bg_rect.y(),
            bg_rect.width() - self.text_x,
            bg_rect.height()
        )

        if index.data(ITEM_ERRORED_ROLE):
            expander_icon = self._get_icon("error", icon_size)
        elif index.data(PLUGIN_SKIPPED_ROLE):
            expander_icon = self._get_icon("skipped", icon_size)
        elif index.data(PLUGIN_WARNED_ROLE):
            expander_icon = self._get_icon("warning", icon_size)
        elif index.data(PLUGIN_PASSED_ROLE):
            expander_icon = self._get_icon("passed", icon_size)
        elif index.data(INSTANCE_REMOVED_ROLE):
            expander_icon = self._get_icon("removed", icon_size)
        else:
            expander_icon = self._get_icon("", icon_size)

        label = index.data(QtCore.Qt.DisplayRole)
        label = option.fontMetrics.elidedText(
            label, QtCore.Qt.ElideMiddle, label_rect.width()
        )

        painter.save()
        # Draw icon
        pix_point = QtCore.QPoint(
            int(bg_rect.x()) + self.content_x - icon_offset,
            int(bg_rect.y())
        )
        painter.drawPixmap(pix_point, expander_icon)

        # Draw label
        painter.setFont(option.font)
        painter.drawText(label_rect, QtCore.Qt.AlignVCenter, label)

        # Ok, we're done, tidy up.
        painter.restore()

    def group_item_paint(self, painter, option, index):
        """Paint section header as card with expand icon, label and count."""
        self.initStyleOption(option, index)

        hovered = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        rect = self._paint_card(painter, option, self._card_colors[hovered])

        painter.save()
        icon_size = 16
        icon_rect = QtCore.QRect(
            int(rect.x()) + self.content_x,
            int(rect.center().y() - icon_size / 2),
            icon_size,
            icon_size,
        )
        expanded = self.parent().isExpanded(index)
        self._get_chevron_icon(expanded).paint(painter, icon_rect)

        count_text = str(index.model().rowCount(index))
        font_metrics = option.fontMetrics
        count_width = font_metrics.horizontalAdvance(count_text)
        text_x = rect.x() + self.text_x
        label = font_metrics.elidedText(
            index.data(QtCore.Qt.DisplayRole),
            QtCore.Qt.ElideRight,
            max(0, int(rect.right() - 8 - text_x - count_width - 6)),
        )
        label_width = font_metrics.horizontalAdvance(label)

        painter.setFont(option.font)
        painter.setPen(self._text_color)
        painter.drawText(
            QtCore.QRectF(text_x, rect.y(), label_width + 1, rect.height()),
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
            label,
        )
        painter.setPen(self._count_color)
        painter.drawText(
            QtCore.QRectF(
                text_x + label_width + 6,
                rect.y(),
                count_width + 1,
                rect.height(),
            ),
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
            count_text,
        )
        painter.restore()
