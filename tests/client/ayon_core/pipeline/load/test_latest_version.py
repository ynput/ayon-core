"""Latest version of containers when the newest version is inactive."""

from __future__ import annotations

import os
from typing import Any

import pytest

from ayon_core.pipeline.load import (
    LoaderPlugin,
    filter_containers,
    update_container,
)
from ayon_core.pipeline.load import utils as load_utils

PROJECT_NAME = "demo"


def _repre_id(number: int) -> str:
    # Containers must have a valid representation id
    return f"{number:032x}"


# v005 is the latest active version, v006 was deactivated
VERSIONS = [
    {
        "id": f"version{number}",
        "productId": "product",
        "version": number,
        "active": number != 6,
    }
    for number in (4, 5, 6)
]
REPRESENTATIONS = [
    {"id": _repre_id(number), "versionId": f"version{number}", "name": "abc"}
    for number in (4, 5, 6)
]


def _filter_versions(
    versions: list[dict[str, Any]], active: bool | None
) -> list[dict[str, Any]]:
    return [
        version
        for version in versions
        if active is None or version["active"] is active
    ]


@pytest.fixture(params=["ayon-api-1.2.29", "ayon-api-fixed"])
def ayon_api_versions(request, monkeypatch):
    """Without ayon-python-api#389 inactive latest version gives None."""
    def _get_last_versions(
        project_name, product_ids, active=True, fields=None
    ):
        output = dict.fromkeys(product_ids)
        for product_id in product_ids:
            versions = [
                version
                for version in VERSIONS
                if version["productId"] == product_id
            ]
            if request.param == "ayon-api-fixed":
                versions = _filter_versions(versions, active)
            if not versions:
                continue
            latest = max(versions, key=lambda version: version["version"])
            if _filter_versions([latest], active):
                output[product_id] = latest
        return output

    def _get_versions(
        project_name,
        version_ids=None,
        product_ids=None,
        hero=True,
        active=True,
        fields=None,
    ):
        return [
            version
            for version in _filter_versions(VERSIONS, active)
            if (version_ids is None or version["id"] in version_ids)
            and (product_ids is None or version["productId"] in product_ids)
        ]

    def _get_representations(
        project_name, representation_ids=None, fields=None
    ):
        return [
            repre
            for repre in REPRESENTATIONS
            if repre["id"] in representation_ids
        ]

    api = load_utils.ayon_api
    monkeypatch.setattr(api, "get_last_versions", _get_last_versions)
    monkeypatch.setattr(
        api,
        "get_last_version_by_product_id",
        lambda project_name, product_id, active=True, fields=None: (
            _get_last_versions(project_name, [product_id], active)[product_id]
        ),
    )
    monkeypatch.setattr(api, "get_versions", _get_versions)
    monkeypatch.setattr(api, "get_representations", _get_representations)


def _container(number: int) -> dict[str, Any]:
    return {
        "objectName": f"container{number}",
        "representation": _repre_id(number),
        "loader": "AbcLoader",
        "project_name": PROJECT_NAME,
    }


def test_outdated_containers_with_inactive_newest_version(
    ayon_api_versions,
):
    result = filter_containers(
        [_container(4), _container(5)], PROJECT_NAME
    )

    assert [c["objectName"] for c in result.outdated] == ["container4"]
    assert [c["objectName"] for c in result.latest] == ["container5"]


def test_update_to_latest_with_inactive_newest_version(
    ayon_api_versions, monkeypatch
):
    updated = []

    class AbcLoader(LoaderPlugin):
        def update(self, container, context):
            updated.append(context["version"]["id"])

    api = load_utils.ayon_api
    entities_by_id = {
        entity["id"]: entity for entity in VERSIONS + REPRESENTATIONS
    }
    monkeypatch.setattr(
        api,
        "get_representation_by_id",
        lambda project_name, repre_id: entities_by_id[repre_id],
    )
    monkeypatch.setattr(
        api,
        "get_version_by_id",
        lambda project_name, version_id, fields=None: (
            entities_by_id[version_id]
        ),
    )
    monkeypatch.setattr(
        api,
        "get_product_by_id",
        lambda project_name, product_id: {"id": product_id, "folderId": "f"},
    )
    monkeypatch.setattr(
        api, "get_folder_by_id", lambda project_name, folder_id: {}
    )
    monkeypatch.setattr(
        api,
        "get_representation_by_name",
        lambda project_name, repre_name, version_id: next(
            repre
            for repre in REPRESENTATIONS
            if repre["versionId"] == version_id
        ),
    )
    monkeypatch.setattr(api, "get_project", lambda project_name: {})
    monkeypatch.setattr(
        load_utils, "_get_container_loader", lambda container: AbcLoader
    )
    monkeypatch.setattr(
        load_utils,
        "get_representation_path_from_context",
        lambda context: os.path.abspath(__file__),
    )

    update_container(_container(4), -1)

    assert updated == ["version5"]
