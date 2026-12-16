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


def _selected_tree_table(qtbot) -> AYTableView:
    """Three columns, tree in the middle one, first row selected."""
    view = AYTableView()
    model = QStandardItemModel(0, 3, view)
    group = [QStandardItem(text) for text in ("", "product", "")]
    group[0].appendRow([QStandardItem(text) for text in ("", "v001", "")])
    model.appendRow(group)
    model.appendRow([QStandardItem(text) for text in ("", "leaf", "")])
    view.setModel(model)
    view.setRootIsDecorated(True)
    view.setIndentation(16)
    view.setTreePosition(1)
    header = view.header()
    header.setStretchLastSection(False)
    for logical_index in range(3):
        header.resizeSection(logical_index, 100)
    qtbot.addWidget(view)
    view.resize(400, 200)
    view.show()
    qtbot.waitExposed(view)
    view.selectionModel().select(
        model.index(0, 0),
        QItemSelectionModel.SelectionFlag.Select
        | QItemSelectionModel.SelectionFlag.Rows,
    )
    return view


def test_grid_lines_are_single_pixels_on_selected_rows(qtbot):
    view = _selected_tree_table(qtbot)
    header = view.header()
    row = view.visualRect(view.model().index(0, 2))
    image = view.viewport().grab().toImage()
    selected = image.pixel(row.center())
    unselected = image.pixel(row.center().x(), row.bottom() + 8)

    y = row.top() + 2
    for logical_index in (1, 2):
        x = header.sectionViewportPosition(logical_index) - 1
        assert image.pixel(x - 1, y) == selected
        assert image.pixel(x, y) != selected
        assert image.pixel(x + 1, y) == selected

    branch_x = header.sectionViewportPosition(1) + 1
    for x in (branch_x, row.center().x()):
        assert image.pixel(x, row.bottom() - 1) == selected
        assert image.pixel(x, row.bottom()) != selected
        assert image.pixel(x, row.bottom() + 1) == unselected
