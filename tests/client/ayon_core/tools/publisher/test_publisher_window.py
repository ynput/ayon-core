"""Tests for the publisher window."""

from __future__ import annotations

from ayon_core.tools.publisher.control_qt import QtPublisherController
from ayon_core.tools.publisher.window import PublisherWindow


def test_creator_help_only_on_create_tab(qtbot):
    """Creator help button and dialog are hidden outside the Create tab."""
    window = PublisherWindow(
        controller=QtPublisherController(), reset_on_show=False
    )
    qtbot.addWidget(window)
    help_btn = window._help_btn
    help_dialog = window._help_dialog

    assert not help_btn.isHidden()
    help_dialog.show()

    window.set_current_tab("publish")
    assert help_btn.isHidden()
    assert not help_dialog.isVisible()

    window.set_current_tab("report")
    assert help_btn.isHidden()

    window.set_current_tab("create")
    assert not help_btn.isHidden()
