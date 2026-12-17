"""Tests for sorting selected indexes in the order a view lists them."""

from __future__ import annotations

from qtpy import QtCore, QtGui

from ayon_core.tools.browser.ui.actions_utils import (
    sort_indexes_by_view_order,
)


def _make_model() -> tuple[QtGui.QStandardItemModel, dict]:
    model = QtGui.QStandardItemModel()
    items_by_name = {}
    for name, children in (
        ("sh010", ["plate", "render"]),
        ("sh020", []),
        ("sh030", ["plate"]),
    ):
        item = QtGui.QStandardItem(name)
        items_by_name[name] = item
        for child in children:
            child_name = f"{name}/{child}"
            child_item = QtGui.QStandardItem(child_name)
            items_by_name[child_name] = child_item
            item.appendRow(child_item)
        model.appendRow(item)
    return model, items_by_name


def test_parents_go_before_their_children(qtbot):
    _model, items_by_name = _make_model()
    # In the order a user could have ctrl+clicked them
    names = [
        "sh030/plate",
        "sh020",
        "sh010/render",
        "sh010",
        "sh030",
        "sh010/plate",
    ]
    indexes = [items_by_name[name].index() for name in names]

    result = sort_indexes_by_view_order(indexes)

    assert [index.data() for index in result] == [
        "sh010",
        "sh010/plate",
        "sh010/render",
        "sh020",
        "sh030",
        "sh030/plate",
    ]


def test_proxy_sort_defines_the_order(qtbot):
    model, items_by_name = _make_model()
    proxy = QtCore.QSortFilterProxyModel()
    proxy.setSourceModel(model)
    proxy.sort(0, QtCore.Qt.SortOrder.DescendingOrder)
    indexes = [
        proxy.mapFromSource(items_by_name[name].index())
        for name in ("sh010", "sh030", "sh020")
    ]

    result = sort_indexes_by_view_order(indexes)

    assert [index.data() for index in result] == ["sh030", "sh020", "sh010"]
