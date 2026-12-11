"""Tests for farm publish file collection."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pyblish.api
import pytest

from ayon_core.pipeline.farm.pyblish_functions import (
    _collect_expected_files_for_aov,
    create_instances_for_aov,
    create_skeleton_instance,
)
from ayon_core.plugins.publish.collect_anatomy_instance_data import (
    CollectAnatomyInstanceData,
)


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (["renderMain.1001.exr"], ["renderMain.1001.exr"]),
        (["renderMain_1001.exr"], ["renderMain_1001.exr"]),
        (["sh010.exr"], "sh010.exr"),
        (["1.exr"], "1.exr"),
        (["renderMain.exr"], "renderMain.exr"),
        (
            ["renderMain.1002.exr", "renderMain.1001.exr"],
            ["renderMain.1001.exr", "renderMain.1002.exr"],
        ),
    ],
)
def test_collect_expected_files_for_aov(
    files: list[str],
    expected: list[str] | str,
) -> None:
    """Keep frame sequences as lists and non-sequence files as strings."""
    assert _collect_expected_files_for_aov(files) == expected


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([], "Only one image sequence type is expected"),
        (
            ["beauty.exr", "depth.exr"],
            "Found multiple non related files",
        ),
        (
            [
                "beauty.1001.exr",
                "beauty.1002.exr",
                "depth.1001.exr",
                "depth.1002.exr",
            ],
            "Only one image sequence type is expected",
        ),
    ],
)
def test_collect_expected_files_for_aov_rejects_invalid_files(
    files: list[str],
    message: str,
) -> None:
    """Reject unrelated files and multiple sequences as before."""
    with pytest.raises(ValueError, match=message):
        _collect_expected_files_for_aov(files)


LAST_VERSION_BY_PRODUCT_NAME = {
    "renderLightingMain": 5,
    "renderLightingMain_Beauty": 7,
}


class _FakeAnatomy:
    def find_root_template_from_path(self, path):
        return True, path


def _get_products(project_name, folder_ids, product_names, fields):
    for product_name in product_names:
        if product_name in LAST_VERSION_BY_PRODUCT_NAME:
            yield {"id": product_name, "name": product_name}


def _get_last_versions(project_name, product_ids, fields):
    return {
        product_id: {"version": LAST_VERSION_BY_PRODUCT_NAME[product_id]}
        for product_id in product_ids
    }


def _submit_aovs(
    instance_data: dict[str, Any],
    workfile_version: int | None = None,
    change_version: int | None = None,
) -> dict[str, int | None]:
    """Collect version and create farm AOV instances like on submission."""
    context = pyblish.api.Context()
    context.data.update({
        "projectName": "project",
        "projectEntity": {"name": "project", "taskTypes": []},
        "project_settings": {
            "core": {
                "tools": {
                    "creator": {"use_legacy_product_names_for_renders": True}
                }
            }
        },
        "anatomyData": {},
        "anatomy": _FakeAnatomy(),
        "hostName": "test",
        "currentFile": "/work/sh010_lighting_v006.blend",
        "version": workfile_version,
    })
    instance = context.create_instance("renderLightingMain")
    instance.data.update({
        "productName": "renderLightingMain",
        "productType": "render",
        "folderPath": "/shots/sh010",
        "folderEntity": {
            "id": "folder",
            "name": "sh010",
            "path": "/shots/sh010",
            "folderType": "Shot",
        },
        "task": "lighting",
        "families": ["render.farm"],
        "frameStart": 1001,
        "frameEnd": 1002,
        "handleStart": 0,
        "handleEnd": 0,
        "fps": 25.0,
        "latestVersion": 5,
        "cameras": [],
        "renderProducts": SimpleNamespace(
            layer_data=SimpleNamespace(products=[])
        ),
        "expectedFiles": [{
            aov: [
                f"/render/renderLightingMain_{aov}.{frame}.exr"
                for frame in (1001, 1002)
            ]
            for aov in ("Beauty", "Depth")
        }],
    })
    instance.data.update(instance_data)
    plugin = CollectAnatomyInstanceData()
    plugin.follow_workfile_version = workfile_version is not None
    plugin.fill_anatomy_data(context)
    if change_version is not None:
        instance.data["version"] = change_version

    with (
        patch("ayon_api.get_products", _get_products),
        patch("ayon_api.get_last_versions", _get_last_versions),
    ):
        skeleton = create_skeleton_instance(instance)
        instances = create_instances_for_aov(instance, skeleton, {}, [], True)
    return {item["productName"]: item.get("version") for item in instances}


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_aov_products_get_their_own_next_version() -> None:
    """Next version of the source product is not used for AOV products."""
    assert _submit_aovs({}) == {
        "renderLightingMain_Beauty": 8,
        "renderLightingMain_Depth": None,
    }


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
@pytest.mark.parametrize(
    ("instance_data", "workfile_version", "change_version", "expected"),
    [
        ({}, 3, None, 3),
        ({"version": 3}, None, None, 3),
        ({"version": 6}, None, None, 6),
        ({}, None, 5, 5),
    ],
)
def test_aov_products_keep_explicit_version(
    instance_data: dict[str, Any],
    workfile_version: int | None,
    change_version: int | None,
    expected: int,
) -> None:
    """Workfile, instance or later changed version is used for all AOVs."""
    assert _submit_aovs(instance_data, workfile_version, change_version) == {
        "renderLightingMain_Beauty": expected,
        "renderLightingMain_Depth": expected,
    }
