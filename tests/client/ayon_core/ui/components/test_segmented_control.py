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


def test_set_value(control, changes):
    control.set_value("b")
    control.set_value("b")
    assert control.value() == "b"
    assert changes == ["b"]
