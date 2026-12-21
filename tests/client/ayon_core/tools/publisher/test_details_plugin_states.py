"""Status dots of plugins in the Details tab."""

from __future__ import annotations

import logging
from types import SimpleNamespace

from qtpy import QtGui, QtWidgets

from ayon_core.pipeline.publish.report import (
    PublishPluginReportInfo,
    PublishReport,
)
from ayon_core.style import get_objected_colors
from ayon_core.tools.publisher.publish_report_viewer.delegates import (
    GroupItemDelegate,
    colors,
)
from ayon_core.tools.publisher.publish_report_viewer.model import (
    PluginsModel,
)
from ayon_core.ui.style_types import get_ayon_style


def _process(*logs: tuple[str, int | None]) -> SimpleNamespace:
    return SimpleNamespace(
        instance_id="modelMain",
        logs=[
            SimpleNamespace(type=log_type, levelno=levelno)
            for log_type, levelno in logs
        ],
    )


def _plugin(name: str, *logs: tuple[str, int | None]):
    plugin = PublishPluginReportInfo(
        id=name,
        name=name,
        label=name,
        order=0.0,
        filepath="",
        docstring=None,
        plugin_type="instance",
        families=[],
        targets=[],
    )
    plugin.passed = True
    plugin.process_reports.append(_process(*logs))
    return plugin


def _plugins() -> list[PublishPluginReportInfo]:
    return [
        _plugin("Info", ("record", logging.INFO)),
        _plugin("Warned", ("record", logging.WARNING)),
        _plugin("Errored", ("record", logging.WARNING), ("error", None)),
    ]


def test_logs_summary_has_plugins_with_warnings():
    report = SimpleNamespace(plugins_info=_plugins())

    logs_summary = PublishReport.get_logs_summary(report)

    assert logs_summary.warned_plugin_ids == {"Warned", "Errored"}
    assert logs_summary.errored_plugin_ids == {"Errored"}


def _dot_color(view: QtWidgets.QTreeView, row: int) -> QtGui.QColor:
    model = view.model()
    index = model.index(row, 0, model.index(0, 0))
    rect = view.visualRect(index)
    image = view.viewport().grab().toImage()
    x = rect.x() + GroupItemDelegate.content_x + rect.height() // 2
    return image.pixelColor(x, rect.center().y())


def test_warned_plugin_has_warning_dot_unless_errored(qtbot):
    plugins = _plugins()
    report = SimpleNamespace(plugins_info=plugins)
    logs_summary = PublishReport.get_logs_summary(report)
    view = QtWidgets.QTreeView()
    qtbot.addWidget(view)
    model = PluginsModel(view)
    model.set_report(
        report,
        logs_summary.errored_plugin_ids,
        logs_summary.warned_plugin_ids,
    )
    view.setModel(model)
    view.setItemDelegate(GroupItemDelegate(view))
    view.expandAll()
    view.resize(300, 200)
    view.show()
    qtbot.waitExposed(view)

    warning_color = get_objected_colors("publisher", "warning").get_qcolor()
    error_color = get_ayon_style().model.palette()["--md-ref-palette-error60"]
    assert _dot_color(view, 0).name() == colors["ok"].name()
    assert _dot_color(view, 1).name() == warning_color.name()
    assert _dot_color(view, 2).name() == error_color
