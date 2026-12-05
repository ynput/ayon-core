"""Filtering of 'RecursiveSortFilterProxyModel' by fixed string."""
from __future__ import annotations

import pytest
from qtpy import QtGui

from ayon_core.tools.utils.models import RecursiveSortFilterProxyModel

NAMES = ("modelMain", "renderMain (v2)", "lookDefault")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("main", ["modelMain", "renderMain (v2)"]),
        ("(v2", ["renderMain (v2)"]),
        ("render.*", []),
        ("[", []),
        ("*", []),
    ],
)
def test_fixed_string_filter_is_not_a_regex(qapp, text, expected):
    model = QtGui.QStandardItemModel()
    for name in NAMES:
        model.appendRow(QtGui.QStandardItem(name))
    proxy = RecursiveSortFilterProxyModel()
    proxy.setSourceModel(model)

    proxy.setFilterFixedString(text)

    rows = [proxy.index(row, 0).data() for row in range(proxy.rowCount())]
    assert rows == expected
