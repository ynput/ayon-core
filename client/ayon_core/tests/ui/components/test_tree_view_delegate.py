"""Painting of AYTreeView items."""

from unittest.mock import Mock

import pytest
from qtpy.QtCore import QRect
from qtpy.QtGui import QColor, QFont, QStandardItem, QStandardItemModel
from qtpy.QtWidgets import (
    QStyle,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ayon_core.ui.components.tree_view import AYTreeView


def test_disabled_rows_keep_view_background(qapp):
    parent = QWidget()
    parent.setStyleSheet("QTreeView::item:!enabled { background: #ff0000; }")
    layout = QVBoxLayout(parent)
    view = AYTreeView(parent, variant=AYTreeView.Variants.Low)
    layout.addWidget(view)
    model = QStandardItemModel()
    model.appendRow([QStandardItem("sh010"), QStandardItem("")])
    view.setModel(model)
    view.setHeaderHidden(True)
    view.setEnabled(False)
    parent.resize(200, 100)
    parent.show()
    qapp.processEvents()

    image = view.grab().toImage()

    assert {
        QColor(image.pixel(x, y)).name()
        for x in range(image.width())
        for y in (1, 26)
    } == {QColor(image.pixel(5, image.height() - 2)).name()}


def _paint_item(
    item: QStandardItem,
    variant: AYTreeView.Variants = AYTreeView.Variants.Default,
    selected: bool = False,
) -> tuple[Mock, list[QFont]]:
    view = AYTreeView(variant=variant)
    model = QStandardItemModel()
    model.appendRow(item)
    view.setModel(model)

    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, 200, 28)
    option.state = QStyle.StateFlag.State_Enabled
    if selected:
        option.state |= QStyle.StateFlag.State_Selected
    painter = Mock()
    fonts = []
    painter.setFont.side_effect = lambda font: fonts.append(QFont(font))
    view.itemDelegate().paint(painter, option, model.index(0, 0))
    return painter, fonts


@pytest.mark.parametrize(
    ("variant", "selected", "weight"),
    [
        (AYTreeView.Variants.Low, True, QFont.Weight.DemiBold),
        (AYTreeView.Variants.Low, False, QFont.Weight.Normal),
        (AYTreeView.Variants.Default, True, QFont.Weight.Normal),
    ],
)
def test_selected_text_weight_follows_variant(
    qapp, variant, selected, weight
):
    _, fonts = _paint_item(QStandardItem("sh010"), variant, selected)

    assert fonts[-1].weight() == weight


def test_item_font_role_is_painted(qapp):
    item = QStandardItem("No Task")
    font = QFont()
    font.setItalic(True)
    item.setFont(font)

    _, fonts = _paint_item(item)

    assert fonts[-1].italic()


@pytest.mark.parametrize("selected", [False, True])
def test_item_foreground_role_yields_to_selection(qapp, selected):
    item = QStandardItem("No Task")
    item.setForeground(QColor("#123456"))

    painter, _ = _paint_item(item, selected=selected)

    pen_color = QColor(painter.setPen.call_args.args[0])
    assert (pen_color == QColor("#123456")) is not selected
