"""CollectAudio skips audio products that have no active version."""
from __future__ import annotations

from typing import Any, Optional
from unittest.mock import MagicMock, patch

import pyblish.api

from ayon_core.plugins.publish import collect_audio
from ayon_core.plugins.publish.collect_audio import CollectAudio

PROJECT_NAME = "project"
FOLDER_PATHS = ["/shots/sh010", "/shots/sh020"]


def _run_collect_audio(
    last_versions_by_product_id: dict[str, Optional[dict[str, Any]]],
) -> tuple[dict[str, pyblish.api.Instance], MagicMock]:
    context = pyblish.api.Context()
    context.data["projectName"] = PROJECT_NAME
    context.data["anatomy"] = object()
    instances_by_folder_path = {}
    for folder_path in FOLDER_PATHS:
        instance = context.create_instance(f"review{folder_path}")
        instance.data.update({
            "family": "review",
            "families": ["review"],
            "folderPath": folder_path,
        })
        instances_by_folder_path[folder_path] = instance

    version_ids = {
        version_entity["id"]
        for version_entity in last_versions_by_product_id.values()
        if version_entity is not None
    }
    api = MagicMock()
    api.get_folders.return_value = [
        {"id": f"folder{path}", "path": path} for path in FOLDER_PATHS
    ]
    api.get_products.return_value = [
        {"id": f"product{path}", "folderId": f"folder{path}"}
        for path in FOLDER_PATHS
    ]
    api.get_last_versions.return_value = last_versions_by_product_id
    api.get_representations.return_value = [
        {"id": f"repre-{version_id}", "versionId": version_id}
        for version_id in version_ids
    ]
    with patch.object(collect_audio, "ayon_api", api), patch.object(
        collect_audio,
        "get_representation_path_with_anatomy",
        lambda repre_entity, anatomy: f"/audio/{repre_entity['id']}.wav",
    ):
        CollectAudio().process(context)
    return instances_by_folder_path, api


def test_product_without_active_version_gets_no_audio():
    instances, api = _run_collect_audio({
        "product/shots/sh010": None,
        "product/shots/sh020": {
            "id": "version-sh020", "productId": "product/shots/sh020"
        },
    })

    assert "audio" not in instances["/shots/sh010"].data
    assert instances["/shots/sh020"].data["audio"] == [
        {"offset": 0, "filename": "/audio/repre-version-sh020.wav"}
    ]
    _, kwargs = api.get_representations.call_args
    assert kwargs["version_ids"] == {"version-sh020"}


def test_no_active_versions_skips_representation_query():
    instances, api = _run_collect_audio({
        "product/shots/sh010": None,
        "product/shots/sh020": None,
    })

    assert all("audio" not in i.data for i in instances.values())
    api.get_representations.assert_not_called()
