from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from qtmaterialsymbols import get_icon
from qtpy.QtCore import (
    QRect,
    Qt,
)
from qtpy.QtGui import (
    QColor,
    QPainter,
)
from qtpy.QtWidgets import (
    QHeaderView,
    QWidget,
)

from ..style_types import StyleData
from .style_mixin import StyleMixin
from .table_model import PaginatedTableModel


@dataclass
class AYHeaderStyleOption:
    color: QColor
    bg_color: QColor
    border_color: QColor
    border_width: int
    edge_color: QColor
    padding: tuple[int, int]
    sort_indicator_icon: str | None
    sort_indicator_color: QColor
    sort_indicator_icon_size: int

    @classmethod
    def from_style(cls, style_dict: dict[str, Any]) -> AYHeaderStyleOption:
        """Create a AYHeaderStyleOption instance from a style dictionary.

        Args:
            style_dict: Dictionary containing style properties.

        """
        padding = style_dict.get("padding", [4, 8])
        v_pad = h_pad = int(padding[0])
        if len(padding) > 1:
            h_pad = int(padding[1])
        return cls(
            color=QColor(style_dict.get("color", "#c1c7ce")),
            bg_color=QColor(style_dict.get("background-color", "#272d35")),
            border_color=QColor(style_dict.get("border-color", "#41474d")),
            border_width=style_dict.get("border-width", 1),
            edge_color=QColor(style_dict.get("edge-color", "#8041474d")),
            padding=(v_pad, h_pad),
            sort_indicator_icon=style_dict.get("sort-indicator-icon"),
            sort_indicator_color=QColor(
                style_dict.get("sort-indicator-color", "#ffffff")
            ),
            sort_indicator_icon_size=style_dict.get(
                "sort-indicator-size", 16
            ),
        )


def is_last_visible_section(header: QHeaderView, logical_index: int) -> bool:
    """Whether ``logical_index`` is the right-most visible section."""
    for visual_index in range(header.count() - 1, -1, -1):
        visible_index = header.logicalIndex(visual_index)
        if not header.isSectionHidden(visible_index):
            return visible_index == logical_index
    return False


def paint_section_background(
    header: QHeaderView,
    painter: QPainter,
    rect: QRect,
    logical_index: int,
    bg_color: QColor,
    border_color: QColor,
    border_width: int,
    edge_color: QColor,
) -> None:
    """Paint background, edge and column separators of a header section.

    The edge is a soft line around each section. It lifts the header off
    the panel around it, as the blurred inset shadow does in the frontend.
    The header starts with a separator on its left side, also like there.

    Call it before antialiasing is enabled on the painter, which would blend
    the lines with what is below them at fractional display scaling.

    Args:
        header: The header the section belongs to.
        painter: The painter to draw with.
        rect: The bounding rectangle of the section.
        logical_index: The logical index of the section.
        bg_color: Fill colour of the section.
        border_color: Colour of the separators. The last visible section
            has none on its right side, there is no column to separate from.
        border_width: Width of the separator.
        edge_color: Colour of the line around the section.
    """
    painter.fillRect(rect, bg_color)

    inner = rect.adjusted(1, 1, -1, -1)
    for edge_rect in (
        QRect(rect.left(), rect.top(), rect.width(), 1),
        QRect(rect.left(), rect.bottom(), rect.width(), 1),
        QRect(rect.left(), inner.top(), 1, inner.height()),
        QRect(rect.right(), inner.top(), 1, inner.height()),
    ):
        painter.fillRect(edge_rect, edge_color)

    if header.sectionPosition(logical_index) == 0:
        painter.fillRect(
            rect.left(), rect.top(), border_width, rect.height(), border_color
        )

    if not is_last_visible_section(header, logical_index):
        painter.fillRect(
            rect.right() + 1 - border_width,
            rect.top(),
            border_width,
            rect.height(),
            border_color,
        )


class AYHeaderView(StyleMixin, QHeaderView):
    def __init__(
        self,
        orientation: Qt.Orientation,
        parent: QWidget | None = None,
        style_model: StyleData | None = None,
        variant: str = "default",
    ) -> None:
        super().__init__(orientation, parent)

        self.setStretchLastSection(True)

        self._style_model = style_model
        self._variant_str = variant
        # Keys of columns the user has flagged as *pinned* (kept at the
        # left in the visual order).  Phase 1 only roundtrips this set;
        # visual freeze rendering is added in Phase 3.
        self._pinned_keys: set[str] = set()

        # Set default height
        header_style = self._style_model.get_style(
            "AYHeaderView", self._variant_str
        )
        height = header_style.get("height", 36)
        self.setFixedHeight(height)

    def pinned_keys(self) -> set[str]:
        """Return a copy of the set of pinned column keys.

        Returns:
            A new ``set[str]`` so callers can mutate the result freely.
        """
        return set(self._pinned_keys)

    def set_pinned_keys(self, keys: set[str]) -> None:
        """Replace the set of pinned column keys.

        Args:
            keys: New set of pinned keys.  A defensive copy is taken.
        """
        self._pinned_keys = set(keys)

    def paintSection(
        self,
        painter: QPainter,
        rect: QRect,
        logical_index: int,
    ) -> None:
        """Paint a single header section directly with QPainter.

        Falls back to the base implementation when no style model is
        available.

        Args:
            painter: The painter to draw with.
            rect: The bounding rectangle for this section.
            logical_index: The logical index of the section.
        """
        if self._style_model is None:
            super().paintSection(painter, rect, logical_index)
            return

        header_style = self._style_model.get_style(
            "AYHeaderView", self._variant_str
        )
        option = AYHeaderStyleOption.from_style(header_style)

        painter.save()
        painter.setClipRect(rect)

        paint_section_background(
            self,
            painter,
            rect,
            logical_index,
            bg_color=option.bg_color,
            border_color=option.border_color,
            border_width=option.border_width,
            edge_color=option.edge_color,
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Label text
        font = self.font()
        painter.setPen(option.color)
        painter.setFont(font)

        model = self.model()
        if model is not None:
            label = model.headerData(
                logical_index,
                self.orientation(),
                Qt.ItemDataRole.DisplayRole,
            )
            if label is not None:
                content_rect = self._get_content_rect(rect, option)
                painter.drawText(
                    content_rect,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    str(label),
                )

        # Sort indicator
        if (
            self.isSortIndicatorShown()
            and self.sortIndicatorSection() == logical_index
        ):
            self._paint_sort_indicator(
                painter,
                rect,
                logical_index,
                option
            )

        painter.restore()

    def _get_content_rect(
        self, rect: QRect, option: AYHeaderStyleOption
    ) -> QRect:
        v_pad, h_pad = option.padding
        return rect.adjusted(h_pad, v_pad, -h_pad, -v_pad)

    def _paint_sort_indicator(
        self,
        painter: QPainter,
        rect: QRect,
        logical_index: int,
        option: AYHeaderStyleOption,
    ) -> None:
        content_rect = self._get_content_rect(rect, option)
        is_sortable = True
        model = self.model()
        if (
            isinstance(model, PaginatedTableModel)
            and 0 <= logical_index < len(model.columns)
        ):
            is_sortable = model.columns[logical_index].sortable

        if not is_sortable:
            painter.restore()
            return

        _v_pad, h_pad = option.padding
        order = self.sortIndicatorOrder()
        icon_name = option.sort_indicator_icon
        if not icon_name:
            arrow = "▲" if order == Qt.SortOrder.AscendingOrder else "▼"
            painter.drawText(
                content_rect,
                Qt.AlignmentFlag.AlignVCenter
                | Qt.AlignmentFlag.AlignRight,
                arrow,
            )
            return

        icon = get_icon(
            icon_name,
            color=option.sort_indicator_color,
        )
        size = option.sort_indicator_icon_size
        margin = int((rect.height() - size) * 0.5)
        pixmap = icon.pixmap(size, size)
        target = rect.adjusted(
            max(rect.width() - (size + h_pad), 0),
            margin,
            -h_pad,
            -margin,
        )

        if order == Qt.SortOrder.AscendingOrder:
            painter.save()
            center = target.center()
            painter.translate(center)
            painter.rotate(180)
            painter.translate(-center)
            painter.drawPixmap(target, pixmap)
            painter.restore()
        else:
            painter.drawPixmap(target, pixmap)
