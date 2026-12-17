"""Tests of the selection passed to loader action plugins."""
from __future__ import annotations

from unittest.mock import Mock

import ayon_api
import pytest

from ayon_core.pipeline.actions import loader
from ayon_core.pipeline.actions import (
    LoaderActionSelection,
    LoaderSelectedType,
    SelectionEntitiesCache,
)

VERSIONS = [{"id": f"version{idx}"} for idx in (1, 2, 3)]
REPRESENTATIONS = [
    {"id": f"repre{idx}{name}", "versionId": f"version{idx}"}
    for idx in (1, 2, 3)
    for name in ("a", "b")
]


@pytest.fixture(autouse=True)
def server(monkeypatch):
    """Like a server, return entities sorted by id, not in the asked order."""
    def _get_versions(project_name, version_ids, fields=None):
        return [
            version for version in VERSIONS if version["id"] in version_ids
        ]

    def _get_representations(
        project_name, representation_ids=None, version_ids=None, fields=None
    ):
        if representation_ids is not None:
            return [
                repre
                for repre in REPRESENTATIONS
                if repre["id"] in representation_ids
            ]
        return [
            repre
            for repre in REPRESENTATIONS
            if repre["versionId"] in version_ids
        ]

    monkeypatch.setattr(ayon_api, "get_versions", _get_versions)
    monkeypatch.setattr(ayon_api, "get_representations", _get_representations)


def test_selected_entities_keep_the_selection_order():
    # One version is cached already, the others are fetched
    entities_cache = SelectionEntitiesCache(
        "demo", versions_by_id={"version2": {"id": "version2"}}
    )
    selected_ids = ["version3", "version2", "version1"]
    selection = LoaderActionSelection(
        "demo",
        selected_ids,
        LoaderSelectedType.version,
        entities_cache=entities_cache,
    )

    versions = selection.get_selected_version_entities()

    assert selection.selected_ids == selected_ids
    assert [version["id"] for version in versions] == selected_ids


def test_representations_follow_the_order_of_their_versions():
    entities_cache = SelectionEntitiesCache("demo")

    repres = entities_cache.get_versions_representations(
        ["version3", "version1"]
    )

    assert [repre["versionId"] for repre in repres] == [
        "version3", "version3", "version1", "version1"
    ]


def test_versions_follow_the_order_of_their_representations():
    entities_cache = SelectionEntitiesCache("demo")

    versions = entities_cache.get_representations_versions(
        ["repre3a", "repre1b", "repre3b"]
    )

    assert [version["id"] for version in versions] == [
        "version3", "version1"
    ]


def test_project_settings_are_fetched_once_per_selection(monkeypatch):
    get_project_settings = Mock(side_effect=lambda name: {"core": {}})
    monkeypatch.setattr(loader, "get_project_settings", get_project_settings)
    selection = LoaderActionSelection(
        "demo", ["version1"], LoaderSelectedType.version
    )

    settings = selection.get_project_settings()

    assert selection.get_project_settings() is settings
    get_project_settings.assert_called_once_with("demo")


def test_passed_project_settings_are_used():
    settings = {"core": {}}
    selection = LoaderActionSelection(
        "demo",
        ["version1"],
        LoaderSelectedType.version,
        project_settings=settings,
    )

    assert selection.project_settings is settings
