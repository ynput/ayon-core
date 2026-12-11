"""Scroll position of the Details logs after they are filled."""

from __future__ import annotations

from qtpy import QtWidgets

from ayon_core.pipeline.publish.report import ReportLog
from ayon_core.tools.publisher.publish_report_viewer.widgets import (
    _LogFiller,
)


def _fill_empty_logs(qtbot, follow: bool) -> QtWidgets.QPlainTextEdit:
    output_widget = QtWidgets.QPlainTextEdit()
    qtbot.addWidget(output_widget)
    output_widget.resize(300, 100)
    output_widget.show()
    logs = [
        (
            "Collect Frame Range",
            ReportLog(
                type="record",
                message=f"Line {idx}",
                filename="plugin.py",
                lineno=1,
                levelno=20,
                levelname="INFO",
            ),
        )
        for idx in range(200)
    ]
    filler = _LogFiller(output_widget, logs, show_timestamp=False)
    for _ in filler.iter_fill(keep_scroll=True, follow=follow):
        pass
    return output_widget


def test_logs_filled_while_publishing_show_newest(qtbot):
    output_widget = _fill_empty_logs(qtbot, follow=True)
    scroll_bar = output_widget.verticalScrollBar()

    assert scroll_bar.maximum() > 0
    assert scroll_bar.value() == scroll_bar.maximum()


def test_logs_of_finished_publish_open_at_top(qtbot):
    output_widget = _fill_empty_logs(qtbot, follow=False)
    scroll_bar = output_widget.verticalScrollBar()

    assert scroll_bar.maximum() > 0
    assert scroll_bar.value() == 0
