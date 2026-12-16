"""AYTreeView scrollbar track matches the view background."""

from __future__ import annotations

from qtpy import QtGui

from ayon_core.ui.components.tree_view import AYTreeView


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
