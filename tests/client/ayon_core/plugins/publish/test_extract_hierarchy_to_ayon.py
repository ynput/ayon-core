"""Tests for matching a published hierarchy with the existing entities."""
from __future__ import annotations

import functools
import uuid
from typing import Any

import pyblish.api
import pytest

from ayon_api.entity_hub import EntityHub
from ayon_core.plugins.publish import extract_hierarchy_to_ayon

PROJECT_NAME = "project"
SEQUENCES = ("sq010", "sq020")
SHOTS = ("sh010", "sh020", "sh030")


def _get_id(name: str) -> str:
    """Entity hub does accept only valid UUIDs as entity ids."""
    return uuid.uuid5(uuid.NAMESPACE_URL, name).hex


class _FakeConnection:
    """Server with '/shots/<sequence>/<shot>' folders with an 'edit' task."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.folders = [self._folder("shots", None)]
        for sequence in SEQUENCES:
            self.folders.append(self._folder(sequence, "shots"))
            self.folders.extend(
                self._folder(f"{sequence}_{shot}", sequence) for shot in SHOTS
            )
        self.tasks = [
            {**self._entity("edit", folder["name"]), **{
                "taskType": "Edit",
                "folderId": folder["id"],
                "assignees": [],
            }}
            for folder in self.folders
            if "_" in folder["name"]
        ]

    def _entity(self, name: str, parent_name: str = "") -> dict[str, Any]:
        return {
            "id": _get_id(f"{parent_name}{name}"),
            "name": name,
            "label": None,
            "status": "In progress",
            "tags": [],
            "ownAttrib": {},
            "data": {},
            "thumbnailId": None,
            "active": True,
        }

    def _folder(self, name: str, parent_name: str | None) -> dict[str, Any]:
        return {**self._entity(name), **{
            "folderType": "Folder",
            "parentId": _get_id(parent_name) if parent_name else None,
            "path": name,
            "hasProducts": False,
        }}

    def get_project(self, *_args, **_kwargs) -> dict[str, Any]:
        return {
            "name": PROJECT_NAME,
            "code": "prj",
            "library": False,
            "folderTypes": [{"name": "Folder"}, {"name": "Shot"}],
            "taskTypes": [{"name": "Edit"}, {"name": "Compositing"}],
            "statuses": [],
            "ownAttrib": {},
            "data": {},
            "active": True,
        }

    def get_server_version_tuple(self) -> tuple[int, int, int, str, str]:
        return (1, 18, 0, "", "")

    def get_attributes_for_type(self, _entity_type: str) -> dict[str, Any]:
        return {}

    def get_default_fields_for_type(self, _entity_type: str) -> set[str]:
        return set()

    def get_folders(self, _project_name, parent_ids, **_kwargs):
        self.requests.append("folders")
        parent_ids = {
            None if parent_id == PROJECT_NAME else parent_id
            for parent_id in parent_ids
        }
        return [f for f in self.folders if f["parentId"] in parent_ids]

    def get_tasks(self, _project_name, folder_ids, **_kwargs):
        self.requests.append("tasks")
        return [t for t in self.tasks if t["folderId"] in set(folder_ids)]


@pytest.fixture
def connection(monkeypatch: pytest.MonkeyPatch) -> _FakeConnection:
    connection = _FakeConnection()
    module = extract_hierarchy_to_ayon
    for name in ("get_folders", "get_tasks", "get_default_fields_for_type"):
        monkeypatch.setattr(module, name, getattr(connection, name))
    monkeypatch.setattr(
        module,
        "EntityHub",
        functools.partial(EntityHub, connection=connection),
    )
    return connection


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Parent id and name of entities to create on commit."""
    output = []

    def commit_changes(hub: EntityHub) -> None:
        output.extend(
            (entity.parent_id, entity.name)
            for entity in hub.entities
            if entity.created
        )

    monkeypatch.setattr(EntityHub, "commit_changes", commit_changes)
    return output


def _folder_info(
    tasks: tuple[str, ...] = (), children: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "folder_type": "Shot",
        "attributes": {},
        "tasks": {name: {"type": "Compositing"} for name in tasks},
        "children": children or {},
    }


def _process(shot_tasks: dict[str, tuple[str, ...]]) -> None:
    context = pyblish.api.Context()
    context.data["hierarchyContext"] = {
        PROJECT_NAME: {
            "attributes": {},
            "tasks": {},
            "children": {
                "shots": _folder_info(children={
                    sequence: _folder_info(children={
                        f"{sequence}_{shot}": _folder_info(tasks)
                        for shot, tasks in shot_tasks.items()
                    })
                    for sequence in SEQUENCES
                })
            },
        }
    }
    for sequence in SEQUENCES:
        for shot in shot_tasks:
            context.create_instance(
                f"{sequence}_{shot}",
                folderPath=f"/shots/{sequence}/{sequence}_{shot}",
            )
    plugin = extract_hierarchy_to_ayon.ExtractHierarchyToAYON()
    plugin._create_hierarchy(context, PROJECT_NAME)


def test_only_missing_entities_are_created(connection, created):
    # Names are matched case insensitive
    _process({"sh010": ("edit",), "SH020": ("edit", "comp"), "new": ("comp",)})

    parent_ids = {parent_id for parent_id, name in created if name == "comp"}
    assert {name for _, name in created} == {"sq010_new", "sq020_new", "comp"}
    assert {_get_id("sq010_sh020"), _get_id("sq020_sh020")} < parent_ids
    assert len(created) == 6


@pytest.mark.parametrize("shots", (SHOTS[:1], SHOTS))
def test_requests_do_not_grow_with_folders(connection, created, shots):
    _process({shot: ("edit",) for shot in shots})

    assert not created
    # Project children, then folders and tasks for each of the levels
    assert connection.requests == ["folders"] + ["folders", "tasks"] * 3
