"""Tests for 'HintedLineEdit' widget."""
from __future__ import annotations

from qtpy import QtWidgets

from ayon_core.tools.utils import HintedLineEdit


def test_button_follows_focus_of_input(qtbot):
    """Button is marked while input has focus, so it can be styled."""
    widget = HintedLineEdit(["Main"])
    other = QtWidgets.QLineEdit()
    container = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(container)
    layout.addWidget(widget)
    layout.addWidget(other)
    qtbot.addWidget(container)
    container.show()
    container.activateWindow()
    qtbot.waitUntil(container.isActiveWindow)
    button = widget._options_button

    widget._text_input.setFocus()
    qtbot.waitUntil(lambda: button.property("inputFocus") == "1")

    other.setFocus()
    qtbot.waitUntil(lambda: button.property("inputFocus") == "")
