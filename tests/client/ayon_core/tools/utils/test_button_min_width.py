"""Buttons in AYON tools are never narrower than their text and ignore the
button width of a host stylesheet, like Substance Painter has."""

from __future__ import annotations

import pytest
from qtpy import QtWidgets

from ayon_core.style import load_stylesheet, load_tool_stylesheet
from ayon_core.tools.publisher.constants import PUBLISHER_STYLE_PATH
from ayon_core.tools.utils import SimplePopup

HOST_STYLESHEET = "QPushButton { min-width: 100px; padding: 2px 4px; }"


@pytest.fixture(params=["", HOST_STYLESHEET], ids=["no_host", "host"])
def host_stylesheet(request, qapp):
    previous = qapp.styleSheet()
    qapp.setStyleSheet(request.param)
    yield
    qapp.setStyleSheet(previous)


@pytest.mark.parametrize("publisher", [False, True])
def test_button_minimum_width(qtbot, host_stylesheet, publisher):
    dialog = QtWidgets.QDialog()
    qtbot.addWidget(dialog)
    dialog.setStyleSheet(
        load_tool_stylesheet(PUBLISHER_STYLE_PATH)
        if publisher
        else load_stylesheet()
    )
    text_btn = QtWidgets.QPushButton("Repair", dialog)
    wide_btn = QtWidgets.QPushButton("Ok", dialog)
    wide_btn.setMinimumWidth(80)
    layout = QtWidgets.QHBoxLayout(dialog)
    layout.addWidget(text_btn)
    layout.addWidget(wide_btn)
    dialog.show()
    dialog.resize(1, 1)

    assert text_btn.width() == text_btn.sizeHint().width() < 100
    assert wide_btn.width() == 80


def test_simple_popup_long_message(qtbot, host_stylesheet):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    parent.setStyleSheet(load_stylesheet())
    popup = SimplePopup(parent=parent)
    popup.set_message("Comp preferences mismatch " + "/shots/sh010" * 6)
    popup.set_button_text("Repair")
    popup.show()

    button = popup.findChild(QtWidgets.QPushButton)
    assert button.width() >= button.sizeHint().width()
