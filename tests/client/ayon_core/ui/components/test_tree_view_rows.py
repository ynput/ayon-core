"""Content of AYTreeView rows stays inside the rounded row shape."""

from __future__ import annotations

from qtpy import QtGui

from ayon_core.ui.components.tree_view import AYTreeView


def test_flat_row_content_inside_selected_row(qtbot):
    model = QtGui.QStandardItemModel()
    model.appendRow(QtGui.QStandardItem("Render"))
    view = AYTreeView()
    qtbot.addWidget(view)
    view.setHeaderHidden(True)
    view.setIndentation(0)
    view.setModel(model)
    view.resize(200, 80)
    view.show()
    qtbot.waitExposed(view)
    index = model.index(0, 0)
    view.setCurrentIndex(index)

    image = view.viewport().grab().toImage()
    row_rect = view.visualRect(index)
    center_y = row_rect.center().y()
    background = image.pixelColor(0, center_y)
    highlight = image.pixelColor(image.width() // 2, center_y)
    assert highlight != background

    highlight_left = next(
        x for x in range(image.width())
        if image.pixelColor(x, center_y) == highlight
    )
    # Skip the rounded corners at the top and bottom of the row
    text_left = min(
        x
        for y in range(row_rect.top() + 6, row_rect.bottom() - 5)
        for x in range(image.width() // 2)
        if image.pixelColor(x, y) not in (background, highlight)
    )
    assert highlight_left > 0
    assert text_left >= highlight_left + 4


def test_scrollbar_track_has_view_background(qtbot):
    model = QtGui.QStandardItemModel()
    for idx in range(50):
        model.appendRow(QtGui.QStandardItem(f"Item {idx}"))
    view = AYTreeView()
    qtbot.addWidget(view)
    view.setHeaderHidden(True)
    view.setModel(model)
    view.resize(200, 120)
    view.show()
    qtbot.waitExposed(view)

    scrollbar = view.verticalScrollBar()
    assert scrollbar.isVisible()
    image = scrollbar.grab().toImage()
    # Bottom end of the track, the slider is at the top
    track = image.pixelColor(image.width() // 2, image.height() - 2)
    background = view.viewport().palette().color(QtGui.QPalette.Base)
    assert track == background
