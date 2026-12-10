"""Value-page behavior of the table filter dropdown.

Covers mutually exclusive (single-select) filters, their preselected
default, and the "No/Has {label}" options for fields that can be empty.
"""

from unittest.mock import Mock

import pytest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QWidget

from ayon_core.ui.components.table_filter import (
    AYTableFilterProxyModel,
    FilterCriterion,
    _FilterDropdown,
    HAS_VALUE,
    NO_VALUE,
)
from ayon_core.ui.components.table_model import (
    FilterEntry,
    ValueOption,
)


def _dropdown(qtbot, entries: list[FilterEntry]) -> _FilterDropdown:
    model = Mock()
    model.get_distinct_values.return_value = []
    table_filter = Mock()
    table_filter.width.return_value = 300
    dropdown = _FilterDropdown(model, table_filter, entries)
    qtbot.addWidget(dropdown)
    return dropdown


def _checked(dropdown: _FilterDropdown) -> list[str]:
    return [
        value
        for value, button in dropdown._value_buttons.items()
        if button.isChecked()
    ]


@pytest.fixture
def boolean_entry() -> FilterEntry:
    return FilterEntry(
        "hasReviewables", "Has Reviewables",
        options=["Yes", "No"], single_select=True,
    )


def test_single_select_preselects_first_value(qtbot, boolean_entry):
    dropdown = _dropdown(qtbot, [boolean_entry])
    ready = []
    dropdown.criterion_ready.connect(lambda *args: ready.append(args))

    dropdown._on_attr_selected("hasReviewables", "Has Reviewables")

    assert _checked(dropdown) == ["Yes"]
    dropdown._on_apply()
    assert ready == [("hasReviewables", ["Yes"], False, False)]


def test_untouched_preselection_is_not_applied_on_dismiss(
    qtbot, boolean_entry,
):
    dropdown = _dropdown(qtbot, [boolean_entry])
    ready = []
    dropdown.criterion_ready.connect(lambda *args: ready.append(args))
    dropdown._on_attr_selected("hasReviewables", "Has Reviewables")
    dropdown._stack.setCurrentIndex(1)

    dropdown.close()

    assert ready == []


def test_single_select_values_are_exclusive(qtbot, boolean_entry):
    dropdown = _dropdown(qtbot, [boolean_entry])
    dropdown._on_attr_selected("hasReviewables", "Has Reviewables")

    dropdown._value_buttons["No"].click()
    assert _checked(dropdown) == ["No"]

    # Clicking the selected value keeps it selected, like a radio button.
    dropdown._value_buttons["No"].click()
    assert _checked(dropdown) == ["No"]


def test_empty_options_combine_with_other_values(qtbot):
    entry = FilterEntry(
        "tags", "Tags", options=["a", "b"], show_has_value_filters=True,
    )
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("tags", "Tags")

    assert list(dropdown._value_buttons) == [NO_VALUE, HAS_VALUE, "a", "b"]
    assert dropdown._value_buttons[NO_VALUE].text().strip() == "No Tags"
    assert _checked(dropdown) == []

    dropdown._value_buttons["a"].click()
    dropdown._value_buttons[NO_VALUE].click()
    assert _checked(dropdown) == [NO_VALUE, "a"]

    # "No" and "Has" together would match everything.
    dropdown._value_buttons[HAS_VALUE].click()
    assert _checked(dropdown) == [HAS_VALUE, "a"]

    dropdown._value_buttons["b"].click()
    assert _checked(dropdown) == [HAS_VALUE, "a", "b"]


def test_text_filter_combines_empty_option_with_typed_text(qtbot):
    entry = FilterEntry(
        "attr:version:comment", "Comment",
        text_search=True, show_has_value_filters=True,
    )
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("attr:version:comment", "Comment")
    dropdown._stack.setCurrentIndex(1)

    assert list(dropdown._value_buttons) == [NO_VALUE, HAS_VALUE]
    dropdown._value_buttons[NO_VALUE].click()
    assert dropdown._current_values() == ([NO_VALUE], False)

    dropdown._attr_search.setText("final")
    assert _checked(dropdown) == [NO_VALUE]
    assert dropdown._current_values() == ([NO_VALUE, "final"], True)


def test_editing_text_criterion_restores_text_and_empty_option(qtbot):
    entry = FilterEntry(
        "attr:version:comment", "Comment",
        text_search=True, show_has_value_filters=True,
    )
    dropdown = _dropdown(qtbot, [entry])
    dropdown._populate_value_page(
        "attr:version:comment", "Comment", [NO_VALUE, "final"]
    )

    assert _checked(dropdown) == [NO_VALUE]
    assert dropdown._attr_search.text() == "final"


def test_entries_without_flags_are_unchanged(qtbot):
    entry = FilterEntry("productType", "Type", options=["render", "model"])
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("productType", "Type")

    assert list(dropdown._value_buttons) == ["render", "model"]
    assert _checked(dropdown) == []
    dropdown._value_buttons["render"].click()
    dropdown._value_buttons["model"].click()
    assert _checked(dropdown) == ["render", "model"]


@pytest.fixture
def task_type_entry() -> FilterEntry:
    return FilterEntry(
        "taskType", "Type",
        options=["animation", "anim_fx", "compositing", "layout"],
        allows_custom_values=True,
    )


def test_typed_text_is_offered_as_custom_value(qtbot, task_type_entry):
    dropdown = _dropdown(qtbot, [task_type_entry])
    dropdown._on_attr_selected("taskType", "Type")
    dropdown._stack.setCurrentIndex(1)
    custom_btn = dropdown._custom_value_btn
    assert custom_btn is not None and custom_btn.isHidden()

    dropdown._attr_search.setText("anim, comp")

    assert not custom_btn.isHidden()
    assert custom_btn.text().strip() == 'Contains "anim" or "comp"'
    listed = [
        value
        for value, button in dropdown._value_buttons.items()
        if not button.isHidden()
    ]
    assert listed == ["animation", "anim_fx", "compositing"]
    # Typing alone only searches the list.
    assert dropdown._current_values() == ([], False)


def test_enter_applies_typed_text_as_substrings(qtbot, task_type_entry):
    dropdown = _dropdown(qtbot, [task_type_entry])
    ready = []
    dropdown.criterion_ready.connect(lambda *args: ready.append(args))
    dropdown._on_attr_selected("taskType", "Type")
    dropdown._stack.setCurrentIndex(1)
    dropdown._attr_search.setText("anim, comp")

    qtbot.keyClick(dropdown._attr_search, Qt.Key.Key_Return)

    assert ready == [("taskType", ["anim", "comp"], True, False)]


def test_picked_values_stay_exact_without_custom_value(
    qtbot, task_type_entry,
):
    dropdown = _dropdown(qtbot, [task_type_entry])
    dropdown._on_attr_selected("taskType", "Type")
    dropdown._stack.setCurrentIndex(1)
    dropdown._attr_search.setText("anim")
    dropdown._value_buttons["animation"].click()

    assert dropdown._current_values() == (["animation"], False)

    dropdown._custom_value_btn.click()
    assert dropdown._current_values() == (["animation", "anim"], True)


def test_editing_custom_value_criterion_restores_text(
    qtbot, task_type_entry,
):
    dropdown = _dropdown(qtbot, [task_type_entry])
    anchor = QWidget()
    qtbot.addWidget(anchor)
    dropdown.open_for_edit(
        FilterCriterion(
            "taskType", "Type", ["anim", "comp"], use_substring=True,
        ),
        anchor,
    )

    assert dropdown._attr_search.text() == "anim, comp"
    assert dropdown._custom_value_btn.isChecked()
    # Typed text is not listed as a value of its own.
    assert "anim" not in dropdown._value_buttons
    assert _checked(dropdown) == []
    assert dropdown._current_values() == (["anim", "comp"], True)


def test_editing_keeps_listed_values_next_to_typed_text(
    qtbot, task_type_entry,
):
    dropdown = _dropdown(qtbot, [task_type_entry])
    dropdown._populate_value_page(
        "taskType", "Type", ["layout", "anim"], use_substring=True,
    )

    assert dropdown._attr_search.text() == "anim"
    assert _checked(dropdown) == ["layout"]
    assert dropdown._current_values() == (["layout", "anim"], True)


def test_substring_values_stay_listed_without_custom_values(qtbot):
    entry = FilterEntry("tags", "Tags", options=["a"])
    dropdown = _dropdown(qtbot, [entry])
    dropdown._populate_value_page(
        "tags", "Tags", ["foo"], use_substring=True,
    )

    assert dropdown._custom_value_btn is None
    assert _checked(dropdown) == ["foo"]
    assert dropdown._current_values() == (["foo"], False)


def test_clearing_typed_text_unchecks_custom_value(qtbot, task_type_entry):
    dropdown = _dropdown(qtbot, [task_type_entry])
    dropdown._on_attr_selected("taskType", "Type")
    dropdown._stack.setCurrentIndex(1)
    dropdown._attr_search.setText("anim")
    dropdown._custom_value_btn.click()

    dropdown._attr_search.setText("")
    dropdown._attr_search.setText("lay")

    assert not dropdown._custom_value_btn.isChecked()
    assert dropdown._current_values() == ([], False)


def test_enter_picks_first_match_without_custom_values(qtbot):
    entry = FilterEntry("tags", "Tags", options=["apple", "kiwi"])
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("tags", "Tags")
    dropdown._stack.setCurrentIndex(1)
    dropdown._attr_search.setText("kiw")

    qtbot.keyClick(dropdown._attr_search, Qt.Key.Key_Return)

    assert _checked(dropdown) == ["kiwi"]


def test_text_filter_splits_typed_text_at_commas(qtbot):
    entry = FilterEntry("productName", "Name", text_search=True)
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("productName", "Name")
    dropdown._stack.setCurrentIndex(1)

    dropdown._attr_search.setText("main, render ,")

    assert dropdown._current_values() == (["main", "render"], True)


def test_value_options_accept_mixed_str_and_valueoption(qtbot):
    entry = FilterEntry(
        "status", "Status",
        options=[
            ValueOption("in_progress", "In Progress", icon="autorenew"),
            "done",
        ],
        single_select=True,
    )
    dropdown = _dropdown(qtbot, [entry])
    # The model reports the same raw values back (e.g. from loaded rows);
    # they must not duplicate the configured ValueOption entries.
    dropdown._model.get_distinct_values.return_value = ["in_progress", "done"]

    dropdown._on_attr_selected("status", "Status")

    assert list(dropdown._value_buttons) == ["in_progress", "done"]
    assert dropdown._value_buttons["in_progress"].text().strip() == (
        "In Progress"
    )
    # The configured ValueOption is preselected like a plain string would
    # be for a single-select filter.
    assert _checked(dropdown) == ["in_progress"]


@pytest.mark.parametrize(
    ("values", "cell", "expected"),
    [
        ([NO_VALUE], "", True),
        ([NO_VALUE], None, True),
        ([NO_VALUE], [], True),
        ([NO_VALUE], ["a"], False),
        # Text that merely looks like an empty list is a value.
        ([NO_VALUE], "[]", False),
        ([HAS_VALUE], "[]", True),
        ([NO_VALUE], "x", False),
        ([HAS_VALUE], "x", True),
        ([HAS_VALUE], None, False),
        ([NO_VALUE, "fin"], "", True),
        ([NO_VALUE, "fin"], "final", True),
        ([NO_VALUE, "fin"], "wip", False),
    ],
)
def test_proxy_matches_empty_options(qapp, values, cell, expected):
    proxy = AYTableFilterProxyModel()
    proxy.set_row_value_getter(lambda _index, _key: cell)
    source = Mock()
    proxy.sourceModel = lambda: source
    proxy.set_criteria(
        [FilterCriterion("comment", "Comment", values, use_substring=True)],
        [],
        [FilterEntry("comment", "Comment")],
    )

    assert proxy._direct_match(0, Mock()) is expected


def test_bulk_selection_actions(qtbot):
    entry = FilterEntry(
        "tags", "Tags", options=["a", "b", "c"], show_has_value_filters=True,
    )
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("tags", "Tags")
    assert all(not btn.isHidden() for btn in dropdown._multiselect_btns)

    dropdown._value_buttons[NO_VALUE].click()
    dropdown._on_select_all()
    # "No/Has value" options are left alone by bulk actions.
    assert _checked(dropdown) == [NO_VALUE, "a", "b", "c"]

    dropdown._value_buttons["b"].click()
    dropdown._on_toggle_selection()
    assert _checked(dropdown) == [NO_VALUE, "b"]

    dropdown._on_clear_selection()
    assert _checked(dropdown) == []


def test_bulk_selection_respects_value_search(qtbot):
    entry = FilterEntry("tags", "Tags", options=["apple", "avocado", "kiwi"])
    dropdown = _dropdown(qtbot, [entry])
    dropdown._on_attr_selected("tags", "Tags")
    dropdown._stack.setCurrentIndex(1)
    dropdown._attr_search.setText("a")

    dropdown._on_select_all()
    assert _checked(dropdown) == ["apple", "avocado"]


def test_bulk_selection_hidden_for_single_select(qtbot, boolean_entry):
    dropdown = _dropdown(qtbot, [boolean_entry])
    dropdown._on_attr_selected("hasReviewables", "Has Reviewables")
    assert all(btn.isHidden() for btn in dropdown._multiselect_btns)


@pytest.mark.parametrize(
    ("cell", "expected"),
    [("model", False), ("rig", False), ("render", True), (None, True)],
)
def test_proxy_exclude_inverts_match(qapp, cell, expected):
    proxy = AYTableFilterProxyModel()
    proxy.set_row_value_getter(lambda _index, _key: cell)
    source = Mock()
    proxy.sourceModel = lambda: source
    proxy.set_criteria(
        [
            FilterCriterion(
                "productType", "Product type", ["model", "rig"],
                exclude=True,
            )
        ],
        [],
        [FilterEntry("productType", "Product type")],
    )

    assert proxy._direct_match(0, Mock()) is expected


def test_exclude_is_emitted_and_restored_on_edit(qtbot):
    entry = FilterEntry("tags", "Tags", options=["a", "b"])
    dropdown = _dropdown(qtbot, [entry])
    ready = []
    dropdown.criterion_ready.connect(lambda *args: ready.append(args))

    dropdown._on_attr_selected("tags", "Tags")
    assert not dropdown._exclude_checkbox.isChecked()
    dropdown._value_buttons["a"].click()
    dropdown._exclude_checkbox.setChecked(True)
    dropdown._on_apply()
    assert ready == [("tags", ["a"], False, True)]

    anchor = QWidget()
    qtbot.addWidget(anchor)
    dropdown.open_for_edit(
        FilterCriterion("tags", "Tags", ["a"], exclude=True), anchor
    )
    assert dropdown._exclude_checkbox.isChecked()

    # Picking a filter afresh starts out including again.
    dropdown._on_attr_selected("tags", "Tags")
    assert not dropdown._exclude_checkbox.isChecked()


def test_exclude_roundtrips_through_view_payload():
    criterion = FilterCriterion("tags", "Tags", ["a"], exclude=True)
    assert FilterCriterion.from_def(criterion.to_def()) == criterion
    assert FilterCriterion.from_def({"key": "tags"}).exclude is False


def test_exclude_hidden_for_single_select(qtbot, boolean_entry):
    entry = FilterEntry("tags", "Tags", options=["a", "b"])
    dropdown = _dropdown(qtbot, [boolean_entry, entry])

    dropdown._on_attr_selected("hasReviewables", "Has Reviewables")
    assert dropdown._exclude_checkbox.isHidden()

    dropdown._on_attr_selected("tags", "Tags")
    assert not dropdown._exclude_checkbox.isHidden()


def test_colored_options_show_as_pills_and_stay_searchable(qtbot):
    from ayon_core.ui.components.table_filter import _ValuePillButton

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
