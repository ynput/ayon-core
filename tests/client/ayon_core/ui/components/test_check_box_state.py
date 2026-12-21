"""Check states of AYCheckBox set by code and by clicks."""

from __future__ import annotations

from qtpy import QtCore

from ayon_core.ui.components.check_box import AYCheckBox


def test_partial_state_is_kept(qtbot):
    checkbox = AYCheckBox()
    qtbot.addWidget(checkbox)

    checkbox.setCheckState(QtCore.Qt.CheckState.PartiallyChecked)

    assert checkbox.checkState() == QtCore.Qt.CheckState.PartiallyChecked
    assert checkbox.toggle_progress == 0.5


def test_click_never_sets_partial_state(qtbot):
    checkbox = AYCheckBox()
    qtbot.addWidget(checkbox)
    checkbox.setCheckState(QtCore.Qt.CheckState.PartiallyChecked)

    states = []
    for _ in range(3):
        checkbox.click()
        states.append(checkbox.checkState())

    assert states == [
        QtCore.Qt.CheckState.Checked,
        QtCore.Qt.CheckState.Unchecked,
        QtCore.Qt.CheckState.Checked,
    ]
