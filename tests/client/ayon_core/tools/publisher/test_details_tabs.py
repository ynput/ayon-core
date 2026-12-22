"""Tabs of the Details tab and their popup."""

from __future__ import annotations

import pytest
from qtpy import QtCore

from ayon_core.pipeline.publish.report import PublishReport
from ayon_core.tools.publisher.publish_report_viewer.widgets import (
    PublishReportViewerWidget,
)


@pytest.fixture
def viewer(qtbot):
    widget = PublishReportViewerWidget()
    qtbot.addWidget(widget)
    widget.show()
    return widget


def _visible_page(viewer):
    pages = [
        page
        for page in (
            viewer._logs_text_widget,
            viewer._plugins_details_widget,
            viewer._plugin_load_report_widget,
        )
        if page.isVisible()
    ]
    assert len(pages) == 1
    return pages[0]


def _click_tab(qtbot, viewer, tab):
    button = viewer._details_tabs._buttons_by_identifier[tab]
    qtbot.mouseClick(button, QtCore.Qt.LeftButton)


def test_tabs_show_their_page(qtbot, viewer):
    assert _visible_page(viewer) is viewer._logs_text_widget

    _click_tab(qtbot, viewer, "plugins")
    assert _visible_page(viewer) is viewer._plugins_details_widget

    _click_tab(qtbot, viewer, "crashed")
    assert _visible_page(viewer) is viewer._plugin_load_report_widget

    _click_tab(qtbot, viewer, "logs")
    assert _visible_page(viewer) is viewer._logs_text_widget


def test_popup_takes_tabs_and_returns_them(qtbot, viewer):
    popup = viewer._details_popup
    page = viewer._plugins_details_widget
    qtbot.mouseClick(viewer._details_popup_btn, QtCore.Qt.LeftButton)
    _click_tab(qtbot, viewer, "plugins")
    # Layouts show moved widgets with a delay
    qtbot.waitUntil(page.isVisible)
    assert page.window() is popup

    popup.close()
    qtbot.waitUntil(page.isVisible)
    assert _visible_page(viewer) is page
    assert page.window() is viewer
    assert viewer._details_popup_btn.isVisible()


def test_blocking_crashed_plugin_opens_its_tab(viewer):
    path = "/plugins/publish/validate_broken.py"
    viewer.set_report(
        PublishReport(
            crashed_filepaths={path: "Traceback"},
            blocking_crashed_paths=[path],
        )
    )
    assert _visible_page(viewer) is viewer._plugin_load_report_widget
