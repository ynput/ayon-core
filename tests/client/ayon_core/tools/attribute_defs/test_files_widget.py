"""Tests for extension filtering of the attribute definitions files widget."""

from __future__ import annotations

import os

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
