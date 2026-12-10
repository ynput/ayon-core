"""Feedback of publish plugin actions."""

from __future__ import annotations

import logging

from qtpy import QtWidgets

from ayon_core.pipeline.publish.logic import PublishActionResult
from ayon_core.pipeline.publish.report import ReportLog
from ayon_core.tools.publisher.models.publish import PublishModel
from ayon_core.tools.publisher.widgets.report_page import (
    ActionResultWidget,
    ReportsWidget,
)


class RepairAction:
    id = "repair-id"
    label = "Repair"


class FakeLogic:
    def run_action(self, plugin_id, action_id):
        return PublishActionResult(
            False,
            RepairAction,
            RuntimeError("Locked"),
            [
                ReportLog(
                    type="record",
                    message="Reading frame range",
                    filename="repair.py",
                    lineno=1,
                    levelno=logging.INFO,
                ),
                ReportLog(
                    type="error",
                    message="Locked",
                    filename="repair.py",
                    lineno=2,
                ),
            ],
        )


class FakeController:
    def __init__(self):
        self.events = []

    def emit_event(self, topic, data=None, source=None):
        self.events.append((topic, data))

    def emit_card_message(self, *args, **kwargs):
        pass


def test_run_action_emits_result_with_logs():
    controller = FakeController()
    model = PublishModel(controller)
    model._logic = FakeLogic()

    model.run_action("plugin-id", "repair-id")

    data_by_topic = dict(controller.events)
    assert "publish.action.failed" in data_by_topic
    result = data_by_topic["publish.action.finished"]
    assert result["plugin_id"] == "plugin-id"
    assert result["label"] == "Repair"
    assert result["success"] is False
    assert result["logs"] == [
        {"levelno": logging.INFO, "message": "Reading frame range"},
        {"levelno": logging.ERROR, "message": "Locked"},
    ]


def test_action_result_widget_states(qtbot):
    widget = ActionResultWidget(None)
    qtbot.addWidget(widget)
    assert widget.isHidden()

    widget.set_running("Repair")

    assert not widget.isHidden()
    assert widget._status_label.text() == "running..."

    widget.set_result({
        "label": "Repair",
        "success": True,
        "duration": 0.25,
        "logs": [
            {"levelno": logging.INFO, "message": "Set range <1001-1100>"},
        ],
    })

    assert widget._status_label.text() == "finished \u00b7 250 ms"
    assert "Set range &lt;1001-1100&gt;" in widget._logs_label.text()

    widget.set_result(None)

    assert widget.isHidden()


def _result(messages):
    return {
        "label": "Repair",
        "success": True,
        "duration": 0.25,
        "logs": [
            {"levelno": logging.INFO, "message": message}
            for message in messages
        ],
    }


def test_action_result_logs_fit_content_up_to_max(qtbot):
    widget = ActionResultWidget(None)
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    widget.show()
    qtbot.waitExposed(widget)
    line_height = widget._logs_label.fontMetrics().lineSpacing()

    widget.set_result(_result(["Set range"]))

    assert widget._logs_scroll.height() < line_height * 2

    widget.set_result(_result([f"Fixed node {idx}" for idx in range(20)]))

    assert widget._logs_scroll.height() == (
        line_height * widget.max_log_lines
    )


def test_action_result_copy_and_close(qtbot):
    widget = ActionResultWidget(None)
    qtbot.addWidget(widget)
    widget.set_result(_result(["Set range", "Set fps"]))

    widget._copy_btn.click()

    clipboard = QtWidgets.QApplication.clipboard()
    assert clipboard.text() == "Set range\nSet fps"
    with qtbot.waitSignal(widget.close_requested, timeout=1000):
        widget._close_btn.click()


class ReportsController:
    def register_event_callback(self, topic, callback):
        pass


def test_closed_action_result_is_not_shown_again(qtbot):
    widget = ReportsWidget(ReportsController(), None)
    qtbot.addWidget(widget)
    result = _result(["Set range"])
    widget._current_plugin_id = "plugin-id"
    widget._action_results_by_plugin_id["plugin-id"] = result
    widget._action_result_widget.set_result(result)

    widget._action_result_widget._close_btn.click()

    assert widget._action_result_widget.isHidden()
    assert "plugin-id" not in widget._action_results_by_plugin_id
