"""Labels of active criteria in the filter bar."""

from qtpy.QtGui import QStandardItemModel

from ayon_core.ui.components.table_filter import (
    AYTableFilter,
    FilterCriterion,
    criterion_text,
)
from ayon_core.ui.components.table_model import FilterEntry


def _filter_bar(qtbot) -> AYTableFilter:
    model = QStandardItemModel()
    model.columns = []
    model.get_distinct_values = lambda _key: []
    bar = AYTableFilter(
        model=model,
        filters=[
            FilterEntry("version", "Version", entity="Version"),
            FilterEntry("status", "Status", entity="Version"),
        ],
    )
    qtbot.addWidget(bar)
    return bar


def test_label_names_its_entity_once(qtbot):
    bar = _filter_bar(qtbot)

    bar.set_active_criteria([
        FilterCriterion("version", "Version Version", ["Latest"]),
        FilterCriterion("status", "Status", ["Approved"]),
    ])

    assert [criterion_text(c) for c in bar.get_criteria()] == [
        "Version: Latest",
        "Version Status: Approved",
    ]
