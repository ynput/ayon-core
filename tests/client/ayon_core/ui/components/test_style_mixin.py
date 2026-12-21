"""AY widgets keep their own size when the host application has a
stylesheet with size rules, like Substance Painter has."""

from __future__ import annotations

import pytest
from qtpy import QtWidgets

from ayon_core.ui.components import (
    AYButton,
    AYCheckBox,
    AYComboBox,
    AYLineEdit,
)
from ayon_core.ui.style_types import get_ayon_style

HOST_STYLESHEET = """
QCheckBox { height: 14px; min-height: 14px; max-height: 14px; }
QComboBox { height: 18px; min-height: 18px; max-height: 18px; }
QLineEdit { height: 14px; min-height: 14px; max-height: 14px; }
QLineEdit:focus { color: red; }
QPushButton { min-width: 100px; min-height: 20px; }
"""


@pytest.fixture
def set_host_stylesheet(qapp):
    previous = qapp.styleSheet()

    def _set():
        qapp.setStyleSheet(HOST_STYLESHEET)

    yield _set
    qapp.setStyleSheet(previous)


@pytest.mark.parametrize(
    "widget_cls", [AYCheckBox, AYComboBox, AYLineEdit, AYButton]
)
def test_host_stylesheet_size_is_ignored(
    qtbot, set_host_stylesheet, widget_cls
):
    reference = widget_cls()
    qtbot.addWidget(reference)
    reference.ensurePolished()
    expected = (reference.minimumSize(), reference.maximumSize())

    set_host_stylesheet()
    dialog = QtWidgets.QDialog()
    qtbot.addWidget(dialog)
    dialog.setStyle(get_ayon_style())
    layout = QtWidgets.QVBoxLayout(dialog)
    widget = widget_cls()
    # Reparenting repolishes widgets that have their own stylesheet.
    layout.addWidget(widget)
    dialog.show()
    widget.setFocus()

    assert (widget.minimumSize(), widget.maximumSize()) == expected


def test_host_stylesheet_does_not_clip_checkbox(qtbot, set_host_stylesheet):
    set_host_stylesheet()
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    layout = QtWidgets.QVBoxLayout(parent)
    checkbox = AYCheckBox("Import Cameras")
    layout.addWidget(checkbox)
    parent.show()
    qtbot.waitExposed(parent)

    assert checkbox.height() == checkbox.sizeHint().height()


def test_own_fixed_size_is_kept(qtbot, set_host_stylesheet):
    set_host_stylesheet()
    checkbox = AYCheckBox()
    qtbot.addWidget(checkbox)
    checkbox.setFixedHeight(30)
    checkbox.show()

    assert checkbox.minimumHeight() == 30
    assert checkbox.maximumHeight() == 30
