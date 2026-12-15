"""Coloured values in the table filter dropdown show as pills."""

from unittest.mock import Mock

from ayon_core.ui.components.table_filter import (
    _FilterDropdown,
    _ValuePillButton,
)
from ayon_core.ui.components.table_model import FilterEntry, ValueOption


def _dropdown(qtbot, entries: list[FilterEntry]) -> _FilterDropdown:
    model = Mock()
    model.get_distinct_values.return_value = []
    table_filter = Mock()
    table_filter.width.return_value = 300
    dropdown = _FilterDropdown(
        model.get_distinct_values, table_filter, entries
    )
    qtbot.addWidget(dropdown)
    return dropdown


def test_colored_options_show_as_pills_and_stay_searchable(qtbot):
    approved = ValueOption(
        "Approved", "Approved", icon="task_alt", color="#08f094", filled=True
    )
    entry = FilterEntry("status", "Status", options=[approved, "Draft"])
    dropdown = _dropdown(qtbot, [entry])

    dropdown._on_attr_selected("status", "Status")

    assert isinstance(dropdown._value_buttons["Approved"], _ValuePillButton)
    assert not isinstance(dropdown._value_buttons["Draft"], _ValuePillButton)
    dropdown._on_value_search_changed("appr")
    assert not dropdown._value_buttons["Approved"].isHidden()
    assert dropdown._value_buttons["Draft"].isHidden()
    assert dropdown.get_value_options() == {"status": {"Approved": approved}}
