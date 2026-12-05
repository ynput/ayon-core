"""Tests for create utils."""
from unittest.mock import MagicMock, patch

from ayon_core.pipeline.create import utils as create_utils


def _instance(instance_id, folder_path, product_name):
    instance = MagicMock()
    instance.id = instance_id
    instance.data = {"folderPath": folder_path}
    instance.product_name = product_name
    return instance


def test_next_version_of_product_without_versions():
    """Product exists but has no (active) version.

    E.g. publish failed after the product was created, or the latest version
    was deactivated. 'ayon_api.get_last_versions' returns 'None' for it.
    """
    instance = _instance("inst1", "/shots/sh010", "renderMain")

    with (
        patch.object(
            create_utils.ayon_api,
            "get_folders",
            lambda *args, **kwargs: [
                {"id": "folder1", "path": "/shots/sh010"}
            ],
        ),
        patch.object(
            create_utils.ayon_api,
            "get_products",
            lambda *args, **kwargs: [
                {"id": "product1", "name": "renderMain", "folderId": "folder1"}
            ],
        ),
        patch.object(
            create_utils.ayon_api,
            "get_last_versions",
            lambda project_name, product_ids, fields: {
                product_id: None for product_id in product_ids
            },
        ),
    ):
        versions = create_utils.get_next_versions_for_instances(
            "project", [instance]
        )

    assert versions == {"inst1": 1}
