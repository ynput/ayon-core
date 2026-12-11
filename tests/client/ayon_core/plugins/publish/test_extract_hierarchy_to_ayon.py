"""Folder names ExtractHierarchyToAYON creates match the instance paths.

Folders are looked up by the instance `folderPath` after they are created,
so a valid name like `ayon-resolve` must not be renamed to `ayon_resolve`.
"""
from __future__ import annotations

import pyblish.api

from ayon_core.plugins.publish import extract_hierarchy_to_ayon
from ayon_core.plugins.publish.extract_hierarchy_to_ayon import (
    ExtractHierarchyToAYON,
)


class FakeEntity:
    def __init__(self, entity_id, name):
        self.id = entity_id
        self.name = name
        self.label = None
        self.attribs = {}
        self.children = []


class FakeProject(FakeEntity):
    def get_folder_types(self):
        return [{"name": "Folder"}, {"name": "Shot"}]


class FakeEntityHub:
    def __init__(self, project_name):
        self.project_entity = FakeProject(project_name, project_name)
        self.entities = {self.project_entity.id: self.project_entity}

    def _add(self, parent_id, name):
        parent = self.entities[parent_id]
        entity = FakeEntity(f"{parent.id}/{name}", name)
        parent.children.append(entity)
        self.entities[entity.id] = entity
        return entity

    def add_new_folder(self, folder_type, parent_id, name):
        return self._add(parent_id, name)

    def add_new_task(self, task_type, parent_id, name):
        return self._add(parent_id, name)

    def commit_changes(self):
        pass


def _created_paths(monkeypatch, hierarchy, folder_path):
    hubs = []

    def make_hub(project_name):
        hubs.append(FakeEntityHub(project_name))
        return hubs[-1]

    monkeypatch.setattr(extract_hierarchy_to_ayon, "EntityHub", make_hub)

    context = pyblish.api.Context()
    context.data["hierarchyContext"] = {"test": {"children": hierarchy}}
    instance = context.create_instance("plateMain")
    instance.data["folderPath"] = folder_path

    ExtractHierarchyToAYON()._create_hierarchy(context, "test")

    return {
        entity.id.split("/", 1)[1]
        for entity in hubs[0].entities.values()
        if "/" in entity.id
    }


def _shot(name):
    return {name: {"folder_type": "Shot", "tasks": {}, "children": {}}}


def test_valid_names_are_kept(monkeypatch):
    hierarchy = {
        "ayon-resolve": {
            "folder_type": "Folder",
            "children": _shot("sh010.v2"),
        }
    }

    paths = _created_paths(monkeypatch, hierarchy, "/ayon-resolve/sh010.v2")

    assert paths == {"ayon-resolve", "ayon-resolve/sh010.v2"}


def test_invalid_names_are_slugified(monkeypatch):
    hierarchy = {
        "my seq": {"folder_type": "Folder", "children": _shot("sh010")}
    }

    paths = _created_paths(monkeypatch, hierarchy, "/my seq/sh010")

    assert paths == {"my_seq", "my_seq/sh010"}
