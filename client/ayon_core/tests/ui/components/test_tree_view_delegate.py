"""Painting of AYTreeView items."""

from qtpy.QtGui import QColor, QStandardItem, QStandardItemModel
from qtpy.QtWidgets import QVBoxLayout, QWidget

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
