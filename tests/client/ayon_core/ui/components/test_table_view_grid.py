"""Cell borders of AYTableView follow its grid setting."""

import pytest
from qtpy.QtCore import QItemSelectionModel, QRect
from qtpy.QtGui import QImage, QPainter, QStandardItem, QStandardItemModel

from ayon_core.ui.components.table_view import AYTableView


def _paint_branch_area(show_grid: bool) -> set[int]:
    view = AYTableView()
    model = QStandardItemModel()
    model.appendRow(QStandardItem("leaf"))
    view.setModel(model)
    view.setShowGrid(show_grid)
    view.selectionModel().select(
        model.index(0, 0), QItemSelectionModel.SelectionFlag.Select
    )

    image = QImage(16, 28, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    view.drawBranches(painter, QRect(0, 0, 16, 28), model.index(0, 0))
    painter.end()
    return {
        image.pixel(x, y)
        for x in range(image.width())
        for y in range(image.height())
    }


@pytest.mark.parametrize(
    ("show_grid", "colors"), [(True, 2), (False, 1)]
)
def test_branch_area_draws_borders_only_with_grid(qapp, show_grid, colors):
    assert len(_paint_branch_area(show_grid)) == colors
