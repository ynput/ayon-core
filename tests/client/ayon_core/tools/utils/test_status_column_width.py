"""Status icon column of folders and tasks widgets keeps its fixed width."""

from __future__ import annotations

import pytest
from qtpy import QtWidgets

from ayon_core.tools.utils.folders_widget import FoldersWidget
from ayon_core.tools.utils.tasks_widget import TasksWidget


class _Controller:
    def register_event_callback(self, topic, callback) -> None:
        pass


@pytest.mark.parametrize(
    ("widget_cls", "view_attr"),
    [
        (FoldersWidget, "_folders_view"),
        (TasksWidget, "_tasks_view"),
    ],
)
def test_status_column_width(qtbot, widget_cls, view_attr):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    widget = widget_cls(_Controller(), parent)
    widget.set_status_column_visible(True)
    parent.resize(300, 200)
    parent.show()

    header = getattr(widget, view_attr).header()
    assert header.sectionSize(1) == 28
