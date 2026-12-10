"""Colors of attribute labels in create and publish settings."""

from __future__ import annotations

from qtpy import QtGui, QtWidgets

from ayon_core.style import get_objected_colors, load_stylesheet
from ayon_core.tools.attribute_defs import AttributeDefinitionsLabel
from ayon_core.tools.publisher.widgets.product_attributes import (
    align_attr_label,
)


def _text_color(label: QtWidgets.QLabel) -> str:
    return label.palette().color(QtGui.QPalette.WindowText).name()


def _show_parent(qtbot) -> QtWidgets.QWidget:
    parent = QtWidgets.QWidget()
    parent.setStyleSheet(load_stylesheet())
    qtbot.addWidget(parent)
    parent.show()
    qtbot.waitExposed(parent)
    return parent


def test_label_is_dim_when_already_shown(qtbot):
    """Label shown before alignment is dimmed too."""
    parent = _show_parent(qtbot)
    label = QtWidgets.QLabel("Use selection", parent)
    label.setVisible(True)

    align_attr_label(label)

    dim_color = get_objected_colors("font-dim").get_qcolor().name()
    assert _text_color(label) == dim_color


def test_overridden_label_is_not_dim(qtbot):
    parent = _show_parent(qtbot)
    label = AttributeDefinitionsLabel("attr", "Priority", parent)
    align_attr_label(label)
    label.setVisible(True)

    label.set_overridden(True)
    overridden_color = get_objected_colors("font-overridden").get_qcolor()
    assert _text_color(label) == overridden_color.name()

    label.set_overridden(False)
    dim_color = get_objected_colors("font-dim").get_qcolor().name()
    assert _text_color(label) == dim_color
