"""Tests for 'filter_containers'."""
from unittest.mock import patch

from ayon_core.pipeline.load import utils as load_utils

REPRE_ID = "a" * 32
VERSION_ID = "b" * 32
PRODUCT_ID = "c" * 32


def test_product_without_active_latest_version():
    """Latest version of the product was deactivated.

    'ayon_api.get_last_versions' returns 'None' for a product when its
    latest version is not active (server picks the latest by creation order,
    'ayon_api' then drops inactive versions). Filtering must not crash on
    scene open.
    """
    container = {
        "objectName": "modelMain_CON",
        "representation": f"{REPRE_ID[:8]}-{REPRE_ID[8:12]}-{REPRE_ID[12:16]}"
                          f"-{REPRE_ID[16:20]}-{REPRE_ID[20:]}",
    }
    repre_id = container["representation"]

    def get_representations(project_name, representation_ids, fields):
        return [{"id": repre_id, "versionId": VERSION_ID}]

    def get_versions(project_name, version_ids, hero, fields):
        return [{"id": VERSION_ID, "productId": PRODUCT_ID, "version": 1}]

    def get_last_versions(project_name, product_ids, fields):
        return {product_id: None for product_id in product_ids}

    with patch.multiple(
        load_utils.ayon_api,
        get_representations=get_representations,
        get_versions=get_versions,
        get_last_versions=get_last_versions,
    ):
        result = load_utils.filter_containers([container], "project")

    assert result.not_found == []
    assert result.invalid == []
    assert result.latest + result.outdated == [container]
