"""Tests for the section lines of AYHeaderView and AYTableHeader."""

from __future__ import annotations

import pytest
from qtpy import QtGui

from ayon_core.ui.components import AYTreeView
from ayon_core.ui.components.table_view import AYTableView
from ayon_core.ui.style_types import get_ayon_style_data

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


def _is_separator(header, x: int) -> bool:
    """Pixel has the separator colour, not the softer edge."""
    separator = get_ayon_style_data("AYHeaderView", "default")["border-color"]
    image = header.grab().toImage()
    return image.pixelColor(x, 2) == QtGui.QColor(separator)


def _has_separator(header, logical_index: int) -> bool:
    """Section ends with a separator on its right side."""
    return _is_separator(
        header,
        header.sectionViewportPosition(logical_index)
        + header.sectionSize(logical_index)
        - 1
    )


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


@VIEWS
def test_header_starts_with_separator(qtbot, view_cls):
    view = _make_view(qtbot, view_cls)
    header = view.header()

    assert _is_separator(header, 0)
    assert not _is_separator(header, header.sectionViewportPosition(1))

    header.setSectionHidden(0, True)
    assert _is_separator(header, 0)


@VIEWS
def test_header_has_edge_around_it(qtbot, view_cls):
    view = _make_view(qtbot, view_cls)
    header = view.header()
    image = header.grab().toImage()
    right = sum(header.sectionSize(idx) for idx in range(3)) - 1
    bottom = header.height() - 1
    background = image.pixelColor(50, 2)
    edge = image.pixelColor(50, 0)

    assert edge != background
    for point in ((50, bottom), (right, 2)):
        assert image.pixelColor(*point) == edge
    for point in ((50, 1), (50, bottom - 1), (1, 2), (right - 1, 2)):
        assert image.pixelColor(*point) == background


@VIEWS
def test_scrollbar_track_continues_view_background(qtbot, view_cls):
    view = _make_view(qtbot, view_cls)
    background = view.viewport().palette().color(QtGui.QPalette.Base)

    assert view.horizontalScrollBar().track_color == background
    assert view.verticalScrollBar().track_color == background
