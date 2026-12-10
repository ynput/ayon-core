"""Description row of the selected creator on the Create tab."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from qtpy import QtWidgets

from ayon_core.tools.publisher.widgets.create_widget import (
    CreatorShortDescWidget,
)


@pytest.mark.parametrize(
    "description,allow_thumbnail,row,label,thumbnail",
    [
        ("", False, False, False, False),
        ("", True, True, False, True),
        ("Short description", False, True, True, False),
        ("Short description", True, True, True, True),
    ],
)
def test_row_hidden_when_empty(
    qtbot, description, allow_thumbnail, row, label, thumbnail
):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    widget = CreatorShortDescWidget(parent)
    thumbnail_widget = QtWidgets.QWidget(widget)
    widget.set_thumbnail_widget(thumbnail_widget)

    widget.set_creator_item(SimpleNamespace(
        description=description,
        create_allow_thumbnail=allow_thumbnail,
    ))

    assert widget.isVisibleTo(parent) is row
    assert widget._description_label.isVisibleTo(widget) is label
    assert thumbnail_widget.isVisibleTo(widget) is thumbnail


def test_row_hidden_without_creator(qtbot):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    widget = CreatorShortDescWidget(parent)

    widget.set_creator_item(None)

    assert not widget.isVisibleTo(parent)
