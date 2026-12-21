"""'RecursiveSortFilterProxyModel' filters by fixed string in Qt 5 and 6."""

from __future__ import annotations

import pytest
from qtpy import QtGui

from ayon_core.tools.utils.models import RecursiveSortFilterProxyModel

NAMES = ("modelMain", "renderMain (v2)", "lookDefault")


class _FilterRegExpProxy(RecursiveSortFilterProxyModel):
    """Proxy where 'filterRegExp' returns a 'QRegularExpression'.

    Seen in hosts that add 'filterRegExp' to PySide6 proxy models.
    """

    def filterRegExp(self):
        return self.filterRegularExpression()


def _filtered_names(proxy_cls, text):
    model = QtGui.QStandardItemModel()
    for name in NAMES:
        model.appendRow(QtGui.QStandardItem(name))
    proxy = proxy_cls()
    proxy.setSourceModel(model)
    proxy.setFilterFixedString(text)
    return [proxy.index(row, 0).data() for row in range(proxy.rowCount())]


@pytest.mark.parametrize("proxy_cls", [
    RecursiveSortFilterProxyModel, _FilterRegExpProxy
])
@pytest.mark.parametrize(
    "text, expected",
    [
        ("main", ["modelMain", "renderMain (v2)"]),
        ("(v2", ["renderMain (v2)"]),
        ("render.*", []),
        ("[", []),
    ],
)
def test_fixed_string_filter(qapp, proxy_cls, text, expected):
    assert _filtered_names(proxy_cls, text) == expected
