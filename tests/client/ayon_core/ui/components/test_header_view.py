"""Tests for the column separators of AYHeaderView and AYTableHeader."""

from __future__ import annotations

import pytest
from qtpy import QtGui

from ayon_core.ui.components import AYTreeView
from ayon_core.ui.components.table_view import AYTableView

VIEWS = pytest.mark.parametrize("view_cls", [AYTreeView, AYTableView])


def _make_view(qtbot, view_cls) -> AYTreeView:
    view = view_cls()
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


@VIEWS
def test_last_column_has_no_separator(qtbot, view_cls):
    view = _make_view(qtbot, view_cls)
    header = view.header()

    assert _has_separator(header, 0)
    assert _has_separator(header, 1)
    assert not _has_separator(header, 2)


@VIEWS
def test_separator_follows_visual_order(qtbot, view_cls):
    view = _make_view(qtbot, view_cls)
    header = view.header()
    header.moveSection(2, 0)

    assert _has_separator(header, 2)
    assert _has_separator(header, 0)
    assert not _has_separator(header, 1)


@VIEWS
def test_hidden_last_column_moves_the_end(qtbot, view_cls):
    view = _make_view(qtbot, view_cls)
    header = view.header()
    header.setSectionHidden(2, True)

    assert _has_separator(header, 0)
    assert not _has_separator(header, 1)
