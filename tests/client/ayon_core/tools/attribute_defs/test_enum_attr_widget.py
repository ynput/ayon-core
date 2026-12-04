"""Enum attribute widgets fit a narrow panel no matter their item labels."""

from __future__ import annotations

import pytest
from qtpy import QtWidgets

from ayon_core.lib import EnumDef
from ayon_core.tools.attribute_defs import AttributeDefinitionsWidget

LONG_LABEL = "/".join(["a_very_long_export_preset_folder"] * 10)


def _show_in_narrow_scroll_area(qtbot, multiselection):
    attr_def = EnumDef(
        "preset",
        items=[
            {"value": "short", "label": "Short"},
            {"value": "long", "label": LONG_LABEL},
        ],
        default=[] if multiselection else "short",
        multiselection=multiselection,
        label="Preset",
    )
    scroll_area = QtWidgets.QScrollArea()
    qtbot.addWidget(scroll_area)
    scroll_area.setWidgetResizable(True)
    attrs_widget = AttributeDefinitionsWidget([attr_def])
    scroll_area.setWidget(attrs_widget)
    scroll_area.resize(300, 200)
    with qtbot.waitExposed(scroll_area):
        scroll_area.show()
    return scroll_area, attrs_widget.findChild(QtWidgets.QComboBox)


@pytest.mark.parametrize("multiselection", [False, True])
def test_long_enum_items_do_not_widen_scroll_area(qtbot, multiselection):
    scroll_area, combobox = _show_in_narrow_scroll_area(
        qtbot, multiselection
    )

    long_text_width = combobox.fontMetrics().horizontalAdvance(LONG_LABEL)
    assert combobox.sizeHint().width() > long_text_width
    assert scroll_area.horizontalScrollBar().maximum() == 0
    combobox_right = combobox.mapTo(
        scroll_area.viewport(), combobox.rect().topRight()
    ).x()
    assert combobox_right < scroll_area.viewport().width()


@pytest.mark.parametrize("multiselection", [False, True])
def test_long_enum_items_fit_in_popup(qtbot, multiselection):
    _scroll_area, combobox = _show_in_narrow_scroll_area(
        qtbot, multiselection
    )
    # Style that makes the popup only as wide as the combobox
    style = QtWidgets.QStyleFactory.create("Windows")
    combobox.setStyle(style)

    view = combobox.view()
    assert combobox.width() < view.sizeHintForColumn(0)

    combobox.showPopup()
    try:
        assert view.viewport().width() >= view.sizeHintForColumn(0)
    finally:
        combobox.hidePopup()
