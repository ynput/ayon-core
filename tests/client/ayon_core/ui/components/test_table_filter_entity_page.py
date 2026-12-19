"""The filter dropdown lists filters per entity, or flat without entities."""

from qtpy.QtGui import QStandardItemModel

from ayon_core.ui.components.table_filter import AYTableFilter
from ayon_core.ui.components.table_model import FilterEntry


def _open_dropdown(qtbot, filters):
    model = QStandardItemModel()
    model.columns = []
    bar = AYTableFilter(model=model, filters=filters)
    qtbot.addWidget(bar)
    bar._open_filter_dropdown()
    return bar._dropdown


def test_filters_without_entity_are_listed_flat(qtbot):
    dropdown = _open_dropdown(qtbot, [
        FilterEntry("productName", "Product"),
        FilterEntry("folderPath", "Folder"),
    ])

    assert list(dropdown._attr_buttons) == ["productName", "folderPath"]
    assert dropdown._attr_back_btn.isHidden()


def test_entity_page_goes_back_from_entity_filters(qtbot):
    dropdown = _open_dropdown(qtbot, [
        FilterEntry("version", "Version", entity="Version"),
        FilterEntry("name", "Name", entity="Product"),
    ])

    assert dropdown._attr_back_btn.isHidden()
    dropdown._show_entity_filters("Version")
    assert list(dropdown._attr_buttons) == ["version"]
    assert not dropdown._attr_back_btn.isHidden()
