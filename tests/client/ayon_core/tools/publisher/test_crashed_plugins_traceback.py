"""Traceback of a plugin file which crashed on import in Details."""

from __future__ import annotations

from types import SimpleNamespace

from ayon_core.tools.publisher.publish_report_viewer.widgets import (
    PluginLoadReportWidget,
)

FILEPATH = "C:/plugins/<studio>/collect_broken.py"
TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "<frozen importlib._bootstrap>", line 241, in _call\n'
    '    CONFIG = load("Z:/<missing>/config.json")\n'
    "FileNotFoundError: Z:/<missing>/config.json"
)


def test_traceback_keeps_indentation_and_brackets(qtbot):
    widget = PluginLoadReportWidget(None)
    qtbot.addWidget(widget)
    widget.set_report(SimpleNamespace(
        crashed_filepaths={FILEPATH: TRACEBACK},
        blocking_crashed_paths=[],
    ))
    view = widget._view
    file_index = view.model().index(0, 0)
    view.expand(file_index)

    detail_widget = view.indexWidget(view.model().index(0, 0, file_index))
    text = detail_widget.toPlainText()

    assert FILEPATH in text
    for line in TRACEBACK.splitlines():
        assert line in text.splitlines()
