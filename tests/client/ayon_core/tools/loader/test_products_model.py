"""Tests of the loader products Qt model."""
from __future__ import annotations

import uuid

from ayon_core.tools.loader.abstract import ProductItem, VersionItem
from ayon_core.tools.loader.ui.products_model import (
    ProductsModel,
    GROUP_TYPE_ROLE,
    PRODUCT_ID_ROLE,
)


def _product(name, folder_id, group_name):
    product_id = uuid.uuid4().hex
    version = VersionItem(
        version_id=uuid.uuid4().hex,
        version=1,
        is_hero=False,
        product_id=product_id,
        task_id=None,
        thumbnail_id=None,
        published_time=None,
        tags=[],
        author=None,
        status="In progress",
        frame_range=None,
        duration=None,
        handles=None,
        step=None,
        comment=None,
        source=None,
    )
    return ProductItem(
        product_id=product_id,
        product_type="model",
        product_base_type="model",
        product_name=name,
        product_icon=None,
        group_name=group_name,
        folder_id=folder_id,
        folder_label=folder_id,
        version_items={version.version_id: version},
        product_in_scene=False,
    )


class _FakeController:
    def __init__(self, product_items):
        self._product_items = product_items

    def get_project_status_items(self, project_name):
        return []

    def get_task_items(self, project_name, folder_ids, sender=None):
        return []

    def get_active_site_icon_def(self, project_name):
        return None

    def get_remote_site_icon_def(self, project_name):
        return None

    def get_active_site(self, project_name):
        return None

    def get_remote_site(self, project_name):
        return None

    def get_product_items(self, project_name, folder_ids, sender=None):
        return list(self._product_items)

    def get_versions_representation_count(self, project_name, version_ids):
        return {version_id: 1 for version_id in version_ids}

    def get_version_sync_availability(self, project_name, version_ids):
        return {version_id: (0, 0) for version_id in version_ids}


def _iter_product_ids(model, parent=None):
    from qtpy import QtCore

    if parent is None:
        parent = QtCore.QModelIndex()
    for row in range(model.rowCount(parent)):
        index = model.index(row, 0, parent)
        product_id = index.data(PRODUCT_ID_ROLE)
        if product_id is not None and index.data(GROUP_TYPE_ROLE) is None:
            yield product_id
        yield from _iter_product_ids(model, index)


def test_merged_products_with_same_name_in_two_groups(qtbot):
    """Same product name merged in two groups must show all products.

    Folders 'a' and 'b' have 'modelMain' in group 'props', folders 'c'
    and 'd' have 'modelMain' without group.
    """
    product_items = [
        _product("modelMain", "a", "props"),
        _product("modelMain", "b", "props"),
        _product("modelMain", "c", None),
        _product("modelMain", "d", None),
    ]
    model = ProductsModel(_FakeController(product_items))
    model.set_enable_grouping(True)
    model.refresh("project", ["a", "b", "c", "d"])

    shown_ids = sorted(_iter_product_ids(model))
    expected_ids = sorted(item.product_id for item in product_items)
    assert shown_ids == expected_ids
