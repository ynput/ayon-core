"""Tests for sorting of creators in the publisher create widget."""

from __future__ import annotations

from qtpy import QtGui

from ayon_core.tools.publisher.constants import CREATOR_SORT_ROLE
from ayon_core.tools.publisher.widgets.create_widget import (
    CreatorsProxyModel,
)


def _sorted_labels(items: list[tuple[str, int]]) -> list[str]:
    model = QtGui.QStandardItemModel()
    for label, show_order in items:
        item = QtGui.QStandardItem(label)
        item.setData(show_order, CREATOR_SORT_ROLE)
        model.appendRow(item)

    proxy = CreatorsProxyModel()
    proxy.setSourceModel(model)
    proxy.sort(0)
    return [
        proxy.index(row, 0).data()
        for row in range(proxy.rowCount())
    ]


def test_creators_with_same_order_sort_case_insensitive(qapp):
    labels = _sorted_labels([
        ("Render", 100),
        ("audio", 100),
        ("Camera", 100),
        ("plate", 100),
    ])
    assert labels == ["audio", "Camera", "plate", "Render"]


def test_creators_sort_by_show_order_first(qapp):
    labels = _sorted_labels([
        ("Batch Movies", 110),
        ("audio", 100),
        ("CSV Ingest", 10),
        ("Render", 100),
    ])
    assert labels == ["CSV Ingest", "audio", "Render", "Batch Movies"]
