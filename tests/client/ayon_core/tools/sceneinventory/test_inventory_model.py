"""Scene inventory keeps all containers when a version is not available.

Versions are fetched with the default active filter, so a container loaded
from an inactive version, or from a product without any active version,
has no version item.
"""
from __future__ import annotations

from ayon_core.tools.sceneinventory.model import (
    InventoryModel,
    VERSION_IS_LATEST_ROLE,
    VERSION_LABEL_ROLE,
)
from ayon_core.tools.sceneinventory.models.containers import (
    ContainerItem,
    RepresentationInfo,
    VersionItem,
)

PROJECT_NAME = "test"


def _repre_info(name):
    return RepresentationInfo(
        folder_id="folder",
        folder_path="/assets/hero",
        product_id=f"{name}_product",
        product_name=name,
        product_type="model",
        product_type_icon=None,
        product_group=None,
        version_id=f"{name}_version",
        representation_name="abc",
    )


def _version_item(name, version):
    return VersionItem(
        version_id=f"{name}_version",
        product_id=f"{name}_product",
        version=version,
        status="",
        is_latest=True,
        is_last_approved=False,
    )


class _Controller:
    def __init__(self, repre_info_by_id, version_items_by_product_id):
        self._repre_info_by_id = repre_info_by_id
        self._version_items_by_product_id = version_items_by_product_id

    def get_container_items(self):
        return [
            ContainerItem(
                representation_id=repre_id,
                loader_name="Loader",
                namespace=repre_id,
                object_name=repre_id,
                item_id=repre_id,
                project_name=PROJECT_NAME,
                version_locked=False,
            )
            for repre_id in self._repre_info_by_id
        ]

    def get_representation_info_items(self, project_name, repre_ids):
        return {
            repre_id: self._repre_info_by_id[repre_id]
            for repre_id in repre_ids
        }

    def get_version_items(self, project_name, product_ids):
        return {
            product_id: self._version_items_by_product_id[product_id]
            for product_id in product_ids
        }

    def get_representations_site_progress(self, project_name, repre_ids):
        return {
            repre_id: {"active_site": 0, "remote_site": 0}
            for repre_id in repre_ids
        }

    def get_sites_information(self, project_name):
        return {"active_site_provider": None, "remote_site_provider": None}

    def get_site_provider_icons(self):
        return {}

    def get_project_status_items(self, project_name):
        return []


def test_refresh_keeps_containers_without_version_item(qapp):
    controller = _Controller(
        {
            "active": _repre_info("active"),
            "inactive": _repre_info("inactive"),
            "no_versions": _repre_info("no_versions"),
        },
        {
            "active_product": {
                "active_version": _version_item("active", 2),
            },
            "inactive_product": {
                "other_version": _version_item("other", 3),
            },
            "no_versions_product": {},
        },
    )
    model = InventoryModel(controller)

    model.refresh()

    indexes = [model.index(row, 0) for row in range(model.rowCount())]
    rows = sorted(
        (
            index.data(),
            index.data(VERSION_LABEL_ROLE),
            index.data(VERSION_IS_LATEST_ROLE),
        )
        for index in indexes
    )
    assert rows == [
        ("hero_active: (abc)", "v002", True),
        ("hero_inactive: (abc)", "N/A", False),
        ("hero_no_versions: (abc)", "N/A", False),
    ]
