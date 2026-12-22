"""Details logs scroll to the error after 'Go to error'."""

from __future__ import annotations

from types import SimpleNamespace

from ayon_core.pipeline.publish.report import ReportLog
from ayon_core.tools.publisher.publish_report_viewer.widgets import (
    DetailsWidget,
)


def _record(message: str) -> ReportLog:
    return ReportLog(
        type="record",
        message=message,
        filename="plugin.py",
        lineno=1,
        levelno=20,
        levelname="INFO",
    )


class _Report:
    """Report with an extractor that failed on its last log."""

    def __init__(self):
        error = ReportLog(
            type="error",
            message="Disk is full",
            filename="plugin.py",
            lineno=2,
            traceback="Traceback (most recent call last):\nDisk is full",
        )
        self.plugins_info = [
            SimpleNamespace(id="collect", label="Collect"),
            SimpleNamespace(id="extract", label="Extract"),
        ]
        self.instances_by_id = {
            "cache": SimpleNamespace(label="pointcacheMain"),
        }
        self._logs = [
            ("collect", "cache", _record(f"Collected {idx}"))
            for idx in range(50)
        ]
        self._logs.extend(
            ("extract", "cache", _record(f"Wrote frame {idx}"))
            for idx in range(200)
        )
        self._logs.append(("extract", "cache", error))

    def iter_logs(self, plugin_ids_filter=None, instance_ids_filter=None):
        for plugin_id, instance_id, log in self._logs:
            if plugin_ids_filter and plugin_id not in plugin_ids_filter:
                continue
            if instance_ids_filter and instance_id not in instance_ids_filter:
                continue
            yield plugin_id, instance_id, log


def test_go_to_error_after_details_were_shown(qtbot):
    """Logs refreshed when the tab opens do not undo the error scroll."""
    widget = DetailsWidget(None)
    qtbot.addWidget(widget)
    widget.resize(500, 200)
    widget.show()
    report = _Report()
    widget.set_active(True)
    widget.set_plugin_filter({"collect"})
    widget.set_report(report)
    qtbot.waitUntil(
        lambda: widget._logs_job is None and bool(widget._log_keys)
    )

    # Details tab opens with updated report, then the error is selected
    widget.set_active(False)
    widget.set_report(report)
    widget.set_active(True)
    widget.set_plugin_filter({"extract"})
    widget.set_instance_filter({"cache"})
    widget.show_traceback()
    qtbot.waitUntil(
        lambda: (
            widget._logs_job is None
            and not widget._need_refresh
            and not widget._scroll_to_traceback
        )
    )

    scroll_bar = widget._output_widget.verticalScrollBar()
    assert scroll_bar.maximum() > 0
    assert scroll_bar.value() == scroll_bar.maximum()
