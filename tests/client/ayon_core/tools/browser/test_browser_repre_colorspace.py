"""Browser inspector shows the published colorspace of representations."""
from __future__ import annotations

from unittest import mock

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.lib.icon_definitions import AwesomeFontIcon
from ayon_core.tools.browser.abstract import RepreItem
from ayon_core.tools.browser.models.products import (
    ProductItem,
    ProductsModel,
)
from ayon_core.tools.browser.ui.browser_inspector import Representations

REPRESENTATIONS = [
    {
        "id": "repre-exr",
        "name": "exr",
        "versionId": "version-1",
        "data": {
            "colorspaceData": {
                "colorspace": "ACEScg",
                "config": {
                    "path": "C:/ocio/config.ocio",
                    "template": "{root[work]}/ocio/config.ocio",
                },
            },
        },
    },
    {
        "id": "repre-review",
        "name": "review",
        "versionId": "version-1",
        "data": {
            "colorspaceData": {
                "display": "sRGB",
                "view": "ACES 1.0 - SDR Video",
                "config": {"path": "C:/ocio/config.ocio"},
            },
        },
    },
    {
        "id": "repre-abc",
        "name": "abc",
        "versionId": "version-1",
        "data": {},
    },
]


@pytest.fixture
def qapp():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_repre_items_have_colorspace():
    model = ProductsModel()
    project_cache = model._project_cache["test"]
    project_cache.product_id_by_version_id["version-1"] = "product-1"
    project_cache.product_items_by_id["product-1"] = ProductItem(
        "product-1", "renderMain", "sh010"
    )
    model._fill_product_items = lambda *_: None

    with mock.patch(
        "ayon_core.tools.browser.models.products.ayon_api"
    ) as ayon_api:
        ayon_api.get_representations.return_value = REPRESENTATIONS
        items = model._get_repre_items_by_version_ids("test", {"version-1"})

    fields = ayon_api.get_representations.call_args.kwargs["fields"]
    assert "data" in fields
    repre_items = items["version-1"]
    assert repre_items["repre-exr"].colorspace == "ACEScg"
    assert (
        repre_items["repre-exr"].ocio_config
        == "{root[work]}/ocio/config.ocio"
    )
    assert (
        repre_items["repre-review"].colorspace
        == "sRGB / ACES 1.0 - SDR Video"
    )
    assert repre_items["repre-review"].ocio_config == "C:/ocio/config.ocio"
    assert repre_items["repre-abc"].colorspace is None
    assert repre_items["repre-abc"].ocio_config is None


def test_inspector_colorspace_column(qapp):
    icon = AwesomeFontIcon("fa.file-o", color="#ffffff")
    repre_items = [
        RepreItem(
            "repre-exr", "exr", icon, "renderMain", "sh010",
            colorspace="ACEScg",
            ocio_config="{root[work]}/ocio/config.ocio",
        ),
        RepreItem(
            "repre-abc", "abc", icon, "renderMain", "sh010",
            colorspace=None,
            ocio_config=None,
        ),
    ]
    widget = Representations(mock.MagicMock())
    widget.set_items(repre_items)

    model = widget._model
    col = 2
    assert model.headerData(col, QtCore.Qt.Horizontal) == "Colorspace"
    values = {}
    for row in range(model.rowCount()):
        index = model.index(row, col)
        name = model.index(row, 0).data()
        values[name] = (
            index.data(QtCore.Qt.DisplayRole),
            index.data(QtCore.Qt.ToolTipRole),
        )
    assert values == {
        "exr": (
            "ACEScg",
            "ACEScg\nOCIO config: {root[work]}/ocio/config.ocio",
        ),
        "abc": ("", None),
    }
