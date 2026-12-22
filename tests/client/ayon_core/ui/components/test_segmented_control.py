"""Tests for AYSegmentedControl."""

from __future__ import annotations

import pytest
from qtpy import QtCore, QtTest

from ayon_core.ui.components import AYSegmentedControl


@pytest.fixture
def control(qtbot):
    control = AYSegmentedControl([("a", "Option A"), ("b", "Option B")])
    qtbot.addWidget(control)
    control.show()
    return control


@pytest.fixture
def changes(control):
    changes = []
    control.value_changed.connect(changes.append)
    return changes


def _click(control, value):
    QtTest.QTest.mouseClick(control._buttons[value], QtCore.Qt.LeftButton)


def test_first_option_is_selected(control):
    assert control.value() == "a"


def test_click_selects_option(control, changes):
    _click(control, "b")
    assert control.value() == "b"
    # Click on the selected option does not deselect it
    _click(control, "b")
    assert control.value() == "b"
    _click(control, "a")
    assert control.value() == "a"
    assert changes == ["b", "a"]


@pytest.mark.parametrize(
    "hovered, selected_color, other_color",
    [(False, "#1c4154", "#353b46"), (True, "#204a60", "#4d5560")],
)
def test_colors_match_frontend(control, hovered, selected_color, other_color):
    def _background(value):
        button = control._buttons[value]
        # Do not depend on position of the mouse
        button.setAttribute(QtCore.Qt.WA_UnderMouse, hovered)
        pos = button.mapTo(control, QtCore.QPoint(3, button.height() // 2))
        return control.grab().toImage().pixelColor(pos).name()

    assert _background("a") == selected_color
    assert _background("b") == other_color
    control.set_value("b")
    assert _background("a") == other_color
    assert _background("b") == selected_color


def test_set_value(control, changes):
    control.set_value("b")
    control.set_value("b")
    assert control.value() == "b"
    assert changes == ["b"]
