"""Tests for CollectInstanceEntities."""
from __future__ import annotations

from types import SimpleNamespace

import pyblish.api

from ayon_core.plugins.publish.collect_instance_entities import (
    CollectInstanceEntities,
)


def _folder(path: str) -> dict:
    return {"id": path, "path": path, "name": path.rsplit("/", 1)[-1]}


def test_folder_entity_not_matching_folder_path_is_replaced():
    """A folder entity of another folder than 'folderPath' is fetched again.

    E.g. an instance moved to another folder with a stale entity.
    """
    context = pyblish.api.Context()
    context.data["projectName"] = "test"
    context.data["create_context"] = SimpleNamespace(
        get_folder_entities=lambda paths: {
            path: _folder(path) for path in paths
        }
    )
    instance = context.create_instance("modelMain")
    instance.data["folderPath"] = "/shots/sh020"
    instance.data["folderEntity"] = _folder("/shots/sh010")

    CollectInstanceEntities().fill_folder_entities(context)

    assert instance.data["folderEntity"]["path"] == "/shots/sh020"


def test_folder_entity_matching_folder_path_is_kept():
    context = pyblish.api.Context()
    context.data["projectName"] = "test"
    context.data["create_context"] = SimpleNamespace(
        get_folder_entities=lambda paths: {}
    )
    instance = context.create_instance("modelMain")
    folder_entity = _folder("/shots/sh010")
    instance.data["folderPath"] = "/shots/sh010"
    instance.data["folderEntity"] = folder_entity

    CollectInstanceEntities().fill_folder_entities(context)

    assert instance.data["folderEntity"] is folder_entity
