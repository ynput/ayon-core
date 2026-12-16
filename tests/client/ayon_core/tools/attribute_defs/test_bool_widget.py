from __future__ import annotations

from qtpy import QtCore

from ayon_core.lib.attribute_definitions import BoolDef
from ayon_core.tools.attribute_defs import create_widget_for_attr_def


def test_different_values_show_partial_state(qtbot):
    widget = create_widget_for_attr_def(BoolDef("enabled", default=False))
    qtbot.addWidget(widget)

    widget.set_value([True, False], multivalue=True)

    checkbox = widget._input_widget
    assert checkbox.checkState() == QtCore.Qt.CheckState.PartiallyChecked

    checkbox.click()

    assert widget.current_value() is True
