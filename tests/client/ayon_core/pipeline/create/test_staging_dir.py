"""Tests for staging dir of Creator."""
from unittest.mock import MagicMock, patch

import pytest

from ayon_core.lib import StringTemplate
from ayon_core.pipeline.create import Creator, CreatedInstance

FOLDER_PATH = "/shots/sh010"
PRODUCT_NAME = "modelMain"


class _StagingCreator(Creator):
    identifier = "test.staging"
    label = "Staging"
    product_type = "model"
    product_base_type = "model"

    def create(self, *args, **kwargs):
        pass

    def collect_instances(self):
        pass

    def update_instances(self, *args, **kwargs):
        pass

    def remove_instances(self, *args, **kwargs):
        pass


def _create_instance(staging_templates, version_start=1):
    """Create instance with staging dir profile per template.

    Args:
        staging_templates (dict[str, str]): Staging directory templates
            by name. Each one gets its own profile, no profile if empty.
        version_start (int): Version start of products without a version.

    """
    profiles = [
        {
            "active": True,
            "host_names": [],
            "task_types": [],
            "task_names": [],
            "product_base_types": [],
            "product_names": [],
            "custom_staging_dir_persistent": False,
            "template_name": template_name,
        }
        for template_name in staging_templates
    ]
    project_settings = {
        "core": {
            "tools": {
                "publish": {"custom_staging_dir_profiles": profiles},
            },
            "publish": {
                "CollectAnatomyInstanceData": {
                    "follow_workfile_version": False,
                },
                "CollectSceneVersion": {"hosts": []},
            },
            "version_start_category": {
                "profiles": [
                    {
                        "host_names": [],
                        "task_types": [],
                        "task_names": [],
                        "product_base_types": [],
                        "product_names": [],
                        "version_start": version_start,
                    }
                ],
            },
        },
    }
    anatomy = MagicMock()
    anatomy.get_template_item.side_effect = (
        lambda category, name: {
            "directory": StringTemplate(staging_templates[name])
        }
    )
    folder_entity = {"id": "folder-id", "path": FOLDER_PATH}
    create_context = MagicMock()
    create_context.project_name = "project"
    create_context.host_name = "test"
    create_context.host.name = "test"
    create_context.get_current_project_settings.return_value = (
        project_settings
    )
    create_context.get_current_project_anatomy.return_value = anatomy
    create_context.get_current_project_entity.return_value = {
        "name": "project"
    }
    create_context.get_folder_entity.return_value = folder_entity
    create_context.get_folder_entities.return_value = {
        FOLDER_PATH: folder_entity
    }
    create_context.get_task_entity.return_value = {
        "name": "comp", "taskType": "Compositing"
    }
    create_context.get_current_workfile_path.return_value = None

    creator = _StagingCreator(project_settings, create_context)
    instance = CreatedInstance.from_existing(
        {
            "folderPath": FOLDER_PATH,
            "task": "comp",
            "variant": "Main",
            "productName": PRODUCT_NAME,
            "productType": "model",
            "creator_identifier": creator.identifier,
        },
        creator,
    )
    return creator, instance


@pytest.fixture
def server():
    """Server with product 'modelMain' whose last version is 4."""
    api = MagicMock()
    api.get_folders.return_value = [{"id": "folder-id", "path": FOLDER_PATH}]
    api.get_products.return_value = [
        {"id": "product-id", "name": PRODUCT_NAME, "folderId": "folder-id"}
    ]
    api.get_last_versions.return_value = {
        "product-id": {"version": 4, "productId": "product-id"}
    }
    with (
        patch("ayon_core.pipeline.create.utils.ayon_api", api),
        patch(
            "ayon_core.pipeline.staging_dir.get_template_data",
            lambda *args, **kwargs: {},
        ),
    ):
        yield api


def test_no_profile_skips_version_lookup(server):
    """No matching staging dir profile does not look up the version."""
    creator, instance = _create_instance({})

    assert creator.get_staging_dir(instance) is None
    assert server.mock_calls == []


def test_template_without_version_skips_version_lookup(server):
    """Template without '{version}' does not look up the version."""
    creator, instance = _create_instance(
        {"staging": "staging/{product[name]}"}
    )

    staging_dir = creator.get_staging_dir(instance)

    assert staging_dir.directory == "staging/modelMain"
    assert staging_dir.is_custom
    assert server.mock_calls == []


def test_template_with_version_uses_next_version(server):
    """Template with '{version}' is filled with the next version."""
    creator, instance = _create_instance(
        {"staging": "staging/{product[name]}/v{version:0>3}"}
    )

    staging_dir = creator.get_staging_dir(instance)

    assert staging_dir.directory == "staging/modelMain/v005"
    server.get_last_versions.assert_called_once()
    # Folder comes from the CreateContext cache
    server.get_folders.assert_not_called()


def test_template_with_version_uses_version_start(server):
    """Product without a version uses the version start from settings."""
    server.get_products.return_value = []
    creator, instance = _create_instance(
        {"staging": "staging/{product[name]}/v{version:0>3}"},
        version_start=101,
    )

    staging_dir = creator.get_staging_dir(instance)

    assert staging_dir.directory == "staging/modelMain/v101"
