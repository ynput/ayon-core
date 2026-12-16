"""The branch area of tree rows takes the colour of the rest of the row."""

import pytest
from qtpy.QtCore import QRect
from qtpy.QtGui import QColor, QImage, QPainter
from qtpy.QtWidgets import QStyle, QStyleOption

from ayon_core.ui.components import AYTreeView
from ayon_core.ui.components.table_view import AYTableView
from ayon_core.ui.drawers._utils import enum_to_str
from ayon_core.ui.style_types import get_ayon_style


@pytest.mark.parametrize(
    ("view_cls", "widget_class"),
    [(AYTreeView, "QTreeView"), (AYTableView, "AYTableView")],
)
def test_hovered_selected_branch_area_uses_selected_hover(
    qapp, view_cls, widget_class
):
    view = view_cls()
    style = get_ayon_style()
    expected = QColor(
        style.model.get_style(
            widget_class, view._variant_str, state="selected-hover"
        )["background-color"]
    )

    option = QStyleOption()
    option.rect = QRect(0, 0, 16, 24)
    option.state = (
        QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver
    )
    image = QImage(16, 24, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    style.drawers[
        enum_to_str(
            QStyle.PrimitiveElement,
            QStyle.PrimitiveElement.PE_IndicatorBranch,
            "QTreeView",
        )
    ](option, painter, view)
    painter.end()

    assert image.pixelColor(8, 4) == expected
