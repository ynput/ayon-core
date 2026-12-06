"""Loader shows the published colorspace of each representation."""
from __future__ import annotations

from unittest import mock

from qtpy import QtCore

from ayon_core.lib.icon_definitions import AwesomeFontIcon
from ayon_core.tools.loader.abstract import ProductItem, RepreItem
from ayon_core.tools.loader.models.products import ProductsModel
from ayon_core.tools.loader.ui.repres_widget import RepresentationsModel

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
        "id": "repre-abc",
        "name": "abc",
        "versionId": "version-1",
        "data": {},
    },
]


def test_repre_items_have_colorspace():
    model = ProductsModel(mock.MagicMock())
    version_item = mock.Mock(product_id="product-1")
    product_item = mock.Mock(spec=ProductItem)
    product_item.product_name = "renderMain"
    product_item.folder_label = "sh010"
    model._get_version_items_by_id = lambda *_: {"version-1": version_item}
    model._get_product_items_by_id = lambda *_: {"product-1": product_item}

    with mock.patch(
        "ayon_core.tools.loader.models.products.ayon_api"
    ) as ayon_api:
        ayon_api.get_representations.return_value = REPRESENTATIONS
        model._refresh_representation_items("test", {"version-1"})

    fields = ayon_api.get_representations.call_args.kwargs["fields"]
    assert "data" in fields
    cache = model._repre_items_cache["test"]["version-1"].get_data()
    assert cache["repre-exr"].colorspace == "ACEScg"
    assert cache["repre-exr"].ocio_config == "{root[work]}/ocio/config.ocio"
    assert cache["repre-abc"].colorspace is None
    assert cache["repre-abc"].ocio_config is None


def test_colorspace_column(qapp):
    icon = AwesomeFontIcon("fa.file-o", color="#ffffff")
    repre_items = [
        RepreItem(
            "repre-exr", "exr", icon, "renderMain", "sh010",
            colorspace="ACEScg",
            ocio_config="{root[work]}/ocio/config.ocio",
        ),
        RepreItem("repre-abc", "abc", icon, "renderMain", "sh010"),
    ]
    controller = mock.MagicMock()
    controller.get_active_site_icon_def.return_value = icon
    controller.get_remote_site_icon_def.return_value = icon
    controller.get_representations_sync_status.return_value = {
        "repre-exr": (1, 0),
        "repre-abc": (1, 0),
    }
    model = RepresentationsModel(controller)
    model._fill_items(repre_items, "test")

    col = model.colorspace_column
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
        "exr": ("ACEScg", "OCIO config: {root[work]}/ocio/config.ocio"),
        "abc": (None, None),
    }
    # Site columns still show the sync progress
    active_index = model.index(0, model.active_site_column)
    assert active_index.data(QtCore.Qt.DisplayRole) == "100%"
