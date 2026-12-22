"""Next version is above inactive versions of the product."""

from __future__ import annotations

import types

import ayon_api
import pyblish.api
import pytest

from ayon_core.pipeline.create.utils import get_next_versions_for_instances
from ayon_core.plugins.publish.collect_anatomy_instance_data import (
    CollectAnatomyInstanceData,
)

PROJECT_NAME = "demo"
FOLDER = {"id": "folder", "path": "/shots/sh010"}
PRODUCT = {"id": "product", "name": "modelMain", "folderId": "folder"}
# v005 was deactivated, its files are still on disk
VERSIONS = [
    {"productId": "product", "version": 4, "active": True},
    {"productId": "product", "version": 5, "active": False},
]


@pytest.fixture(autouse=True)
def server(monkeypatch):
    def _get_last_versions(
        project_name, product_ids, active=True, fields=None
    ):
        output = dict.fromkeys(product_ids)
        for version in VERSIONS:
            if active is not None and version["active"] is not active:
                continue
            last_version = output.get(version["productId"])
            if (
                last_version is None
                or version["version"] > last_version["version"]
            ):
                output[version["productId"]] = version
        return output

    monkeypatch.setattr(ayon_api, "get_last_versions", _get_last_versions)
    monkeypatch.setattr(
        ayon_api, "get_folders", lambda *args, **kwargs: [FOLDER]
    )
    monkeypatch.setattr(
        ayon_api, "get_products", lambda *args, **kwargs: [PRODUCT]
    )


def test_publish_latest_version_includes_inactive():
    context = pyblish.api.Context()
    instance = context.create_instance("modelMain")
    instance.data.update({
        "productName": PRODUCT["name"],
        "folderEntity": FOLDER,
    })

    CollectAnatomyInstanceData().fill_latest_versions(context, PROJECT_NAME)

    assert instance.data["latestVersion"] == 5


def test_create_next_version_includes_inactive():
    instance = types.SimpleNamespace(
        id="instance",
        product_name=PRODUCT["name"],
        data={"folderPath": FOLDER["path"]},
    )

    versions = get_next_versions_for_instances(PROJECT_NAME, [instance])

    assert versions == {"instance": 6}
