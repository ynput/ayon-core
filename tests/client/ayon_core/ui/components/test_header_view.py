"""Tests for the column separators of AYHeaderView."""

from __future__ import annotations

from qtpy import QtGui

from ayon_core.ui.components import AYTreeView


def _make_view(qtbot) -> AYTreeView:
    view = AYTreeView()
    model = QtGui.QStandardItemModel(0, 3, view)
    model.setHorizontalHeaderLabels(["Name", "Status", "Author"])
    view.setModel(model)
    view.setHeaderHidden(False)
    header = view.header()
    header.setStretchLastSection(False)
    for logical_index in range(3):
        header.resizeSection(logical_index, 100)
    qtbot.addWidget(view)
    view.resize(400, 200)
    view.show()
    qtbot.waitExposed(view)
    return view


def _has_separator(header, logical_index: int) -> bool:
    """Right edge pixel differs from the cell background next to it."""
    image = header.grab().toImage()
    right = (
        header.sectionViewportPosition(logical_index)
        + header.sectionSize(logical_index)
        - 1
    )
    edge = image.pixelColor(right, 2)
    background = image.pixelColor(right - 4, 2)
    return edge != background


def test_last_column_has_no_separator(qtbot):
    view = _make_view(qtbot)
    header = view.header()

    assert _has_separator(header, 0)
    assert _has_separator(header, 1)
    assert not _has_separator(header, 2)


def test_separator_follows_visual_order(qtbot):
    view = _make_view(qtbot)
    header = view.header()
    header.moveSection(2, 0)

    assert _has_separator(header, 2)
    assert _has_separator(header, 0)
    assert not _has_separator(header, 1)


def test_hidden_last_column_moves_the_end(qtbot):
    view = _make_view(qtbot)
    header = view.header()
    header.setSectionHidden(2, True)

    assert _has_separator(header, 0)
    assert not _has_separator(header, 1)
