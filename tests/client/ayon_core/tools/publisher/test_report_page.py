"""Tests for the publisher report page logs view."""

from __future__ import annotations

from qtpy import QtWidgets

from ayon_core.pipeline.publish.report import (
    CONTEXT_ID,
    PublishInstanceInfo,
    PublishPluginReportInfo,
    PublishProcessReport,
    PublishReport,
    ReportLog,
)
from ayon_core.tools.publisher.widgets.report_page import InstancesLogsView

PLUGIN_LEVELS = {
    "debug_plugin": 10,
    "info_plugin": 20,
    "warning_plugin": 30,
}


def _record(message: str, level: int) -> ReportLog:
    return ReportLog(
        type="record",
        message=message,
        filename="plugin.py",
        lineno=1,
        levelno=level,
    )


def _make_report(instance_count: int) -> PublishReport:
    instances = {
        f"instance{idx}": PublishInstanceInfo(
            id=f"instance{idx}",
            name=f"product{idx}",
            label=f"Product {idx}",
            product_type="model",
            product_base_type="model",
            family="model",
            families=[],
            creator_identifier="test.creator",
            create_instance_id=f"instance{idx}",
            exists=True,
        )
        for idx in range(instance_count)
    }
    instance_ids = [CONTEXT_ID, *instances]
    plugins = []
    for plugin_id, level in PLUGIN_LEVELS.items():
        plugin = PublishPluginReportInfo(
            id=plugin_id,
            name=plugin_id,
            label=plugin_id,
            order=0.0,
            filepath="plugin.py",
            docstring=None,
            plugin_type="instance",
            families=["*"],
            targets=["default"],
            passed=True,
        )
        for instance_id in instance_ids:
            plugin.process_reports.append(PublishProcessReport(
                instance_id,
                [_record(f"{plugin_id} {instance_id}\nsecond line", level)],
                0.0,
            ))
        plugins.append(plugin)

    validator = PublishPluginReportInfo(
        id="validator",
        name="validator",
        label="validator",
        order=1.0,
        filepath="validator.py",
        docstring=None,
        plugin_type="instance",
        families=["*"],
        targets=["default"],
    )
    for instance_id, is_validation_error in (
        ("instance0", True),
        ("instance1", False),
    ):
        validator.process_reports.append(PublishProcessReport(
            instance_id,
            [ReportLog(
                type="error",
                message=f"validator {instance_id}",
                filename="validator.py",
                lineno=1,
                is_validation_error=is_validation_error,
            )],
            0.0,
        ))
    plugins.append(validator)
    return PublishReport(plugins_info=plugins, instances_by_id=instances)


def _create_view(qtbot, report: PublishReport) -> InstancesLogsView:
    view = InstancesLogsView(None)
    qtbot.addWidget(view)
    view.resize(600, 400)
    view.show()
    view.update_report(report)
    view.grab()
    return view


def _get_text_edit(view: InstancesLogsView) -> QtWidgets.QTextEdit:
    text_edits = view.findChildren(QtWidgets.QTextEdit)
    assert len(text_edits) == 1
    return text_edits[0]


def test_logs_view_widgets_do_not_scale_with_logs(qtbot):
    """Logs are shown in one text widget, not one widget per log."""
    small_view = _create_view(qtbot, _make_report(2))
    big_view = _create_view(qtbot, _make_report(50))

    assert (
        len(big_view.findChildren(QtWidgets.QWidget))
        == len(small_view.findChildren(QtWidgets.QWidget))
    )
    text = _get_text_edit(big_view).toPlainText()
    assert "Product 49" in text
    assert "info_plugin instance49\nsecond line" in text
    assert "validator instance0" in text
    assert "debug_plugin" not in text

    document = _get_text_edit(big_view).document()
    with qtbot.assertNotEmitted(document.contentsChanged):
        big_view.hide()
        big_view.show()


def test_logs_view_filters(qtbot):
    """Instance and plugin filters limit the shown logs."""
    view = _create_view(qtbot, _make_report(3))
    text_edit = _get_text_edit(view)

    view.set_instances_filter({"instance1"})
    text = text_edit.toPlainText()
    assert "Product 1" in text
    assert "Product 0" not in text
    assert "Context" not in text
    assert "warning_plugin instance1" in text

    view.set_plugins_filter({"validator"})
    assert text_edit.toPlainText().splitlines() == [
        "Product 1",
        "validator instance1",
    ]

    view.set_instances_filter(set())
    view.set_plugins_filter(set())
    text = text_edit.toPlainText()
    assert "Context" in text
    assert "Product 2" in text
    assert "info_plugin context" in text
