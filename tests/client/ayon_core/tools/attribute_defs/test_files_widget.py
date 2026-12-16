"""Tests for extension filtering of the attribute definitions files widget."""

from __future__ import annotations

import os

from qtpy import QtWidgets

from ayon_core import style
from ayon_core.tools.attribute_defs.files_widget import FilesWidget

FILENAMES = [
    "cache.1001.bgeo.sc",
    "cache.1002.bgeo.sc",
    "mesh.BGEO.SC",
    "points.sc",
    "model.abc",
    "beauty.exr",
]


def _create_files(tmp_path):
    paths = []
    for filename in FILENAMES:
        path = tmp_path / filename
        path.write_text("")
        paths.append(str(path))
    return paths


def _create_widget(qtbot, extensions):
    widget = FilesWidget(False, True, None, None)
    qtbot.addWidget(widget)
    widget.set_filters(False, extensions)
    return widget


def test_multi_dot_extensions_are_accepted(qtbot, tmp_path):
    paths = _create_files(tmp_path)
    widget = _create_widget(qtbot, [".bgeo.sc", ".abc"])

    valid_paths = widget._files_proxy_model.filter_valid_files(paths)
    assert [os.path.basename(path) for path in valid_paths] == [
        "cache.1001.bgeo.sc",
        "cache.1002.bgeo.sc",
        "mesh.BGEO.SC",
        "model.abc",
    ]

    widget.set_value(paths, False)
    value = sorted(widget.current_value(), key=lambda item: item["filenames"])
    assert [item["filenames"] for item in value] == [
        ["cache.1001.bgeo.sc", "cache.1002.bgeo.sc"],
        ["mesh.BGEO.SC"],
        ["model.abc"],
    ]
    assert value[0]["is_sequence"]
    assert value[0]["frames"] == [1001, 1002]


def test_single_dot_extensions_match_last_suffix(qtbot, tmp_path):
    paths = _create_files(tmp_path)
    widget = _create_widget(qtbot, [".sc", ".exr"])

    valid_paths = widget._files_proxy_model.filter_valid_files(paths)
    assert [os.path.basename(path) for path in valid_paths] == [
        "cache.1001.bgeo.sc",
        "cache.1002.bgeo.sc",
        "mesh.BGEO.SC",
        "points.sc",
        "beauty.exr",
    ]


def test_empty_label_keeps_dots_inside_extensions(qtbot):
    widget = _create_widget(qtbot, [".bgeo.sc", ".abc"])

    label = widget._empty_widget._items_label_widget.text()
    assert label.endswith("abc, bgeo.sc")


LONG_EXTENSIONS = [
    ".avi", ".dng", ".dpx", ".exr", ".jpeg", ".jpg",
    ".mov", ".mp4", ".png", ".sxr", ".tif", ".tiff",
]


def _one_line_width(drop_widget):
    """Width in which drop row and label fit on one line, font independent."""
    label = drop_widget._items_label_widget
    margins = label.contentsMargins()
    label_width = (
        label.fontMetrics().horizontalAdvance(label.text())
        + margins.left()
        + margins.right()
    )
    row_width = drop_widget._drop_layout.sizeHint().width()
    return max(label_width, row_width) + 40


def _show_widget(qtbot, widget, width=None):
    widget.show()
    if width is None:
        width = _one_line_width(widget._empty_widget)
    widget.resize(width, 300)
    qtbot.waitUntil(lambda: widget._empty_widget.width() > width - 20)


def _assert_one_line_label(qtbot, widget):
    label = widget._empty_widget._items_label_widget
    line_height = label.fontMetrics().lineSpacing()
    qtbot.waitUntil(lambda: label.height() < line_height * 2)


def test_drop_label_uses_full_width(qtbot):
    """Centered word wrapped label wrapped at its narrow size hint."""
    widget = FilesWidget(True, True, "Single reviewable item", None)
    qtbot.addWidget(widget)
    widget.set_filters(False, [".mov"])
    _show_widget(qtbot, widget)

    drop_widget = widget._empty_widget
    label = drop_widget._items_label_widget
    assert label.width() == drop_widget.width()
    _assert_one_line_label(qtbot, widget)


def test_drop_label_shrinks_after_hidden_creation(qtbot):
    """Label laid out while hidden at default narrow width kept its height.

    Happens when settings are created while their tab is not visible.
    """
    widget = _create_widget(qtbot, LONG_EXTENSIONS)
    qtbot.wait(50)
    _show_widget(qtbot, widget)
    _assert_one_line_label(qtbot, widget)


def test_drop_row_is_stacked_when_narrow(qtbot):
    widget = _create_widget(qtbot, [".mov"])
    _show_widget(qtbot, widget)
    drop_layout = widget._empty_widget._drop_layout
    assert drop_layout.direction() == QtWidgets.QBoxLayout.LeftToRight

    widget.setFixedWidth(120)
    qtbot.waitUntil(
        lambda: drop_layout.direction() == QtWidgets.QBoxLayout.TopToBottom
    )


def test_files_view_grows_up_to_max_rows(qtbot, tmp_path):
    paths = []
    for name in ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot"):
        path = tmp_path / f"{name}.mov"
        path.write_text("")
        paths.append(str(path))

    widget = _create_widget(qtbot, [".mov"])
    _show_widget(qtbot, widget, 360)
    view = widget._files_view
    max_rows = view.max_visible_rows

    heights = []
    for count in (1, max_rows, len(paths)):
        widget.set_value(paths[:count], False)
        qtbot.wait(10)
        heights.append(widget.sizeHint().height())

    assert heights[0] < heights[1]
    assert heights[1] == heights[2]


def test_files_view_is_empty_without_files(qtbot, tmp_path):
    """Stylesheet hides border of empty view under the dashed drop outline."""
    path = tmp_path / "review.mov"
    path.write_text("")
    widget = _create_widget(qtbot, [".mov"])
    view = widget._files_view
    assert view.property("empty") is True

    widget.set_value([str(path)], False)
    assert view.property("empty") is False

    widget.set_value([], False)
    assert view.property("empty") is True


def test_styled_files_view_fits_max_rows(qtbot, tmp_path):
    """Border and padding of the view do not hide rows behind a scrollbar."""
    paths = []
    for name in ("alpha", "bravo", "charlie", "delta"):
        path = tmp_path / f"{name}.mov"
        path.write_text("")
        paths.append(str(path))

    widget = _create_widget(qtbot, [".mov"])
    widget.setStyleSheet(style.load_stylesheet())
    view = widget._files_view
    assert len(paths) == view.max_visible_rows

    widget.set_value(paths, False)
    _show_widget(qtbot, widget, 360)
    widget.resize(360, widget.sizeHint().height())
    qtbot.wait(10)
    assert view.frameWidth() > 0
    assert view.verticalScrollBar().maximum() == 0
