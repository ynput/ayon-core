"""Scene inventory switches containers to other representations.

Each container is updated by its own load plugin through LoadContext.

Load plugins are injected through a patched discovery, no server is
needed.
"""
from __future__ import annotations

import dataclasses
import uuid
from types import SimpleNamespace

import pytest

from ayon_core.pipeline.load import context as context_module
from ayon_core.pipeline.load.plugins import (
    LoaderHookPlugin,
    LoaderPlugin,
    LoadPlugin,
)
from ayon_core.pipeline.load.structures import (
    ContainerItem,
    RepresentationContext,
)
from ayon_core.tools.sceneinventory.control import (
    CONTAINER_CHANGED_ERROR,
    SceneInventoryController,
)

PROJECT_NAME = "test_project"
SCENE: dict[str, ContainerItem] = {}


class FakeHost:
    name = "fake"

    def get_current_project_name(self):
        return PROJECT_NAME

    def get_containers(self):
        return []


def make_context(repre_name="abc"):
    return RepresentationContext(
        project_entity={"name": PROJECT_NAME},
        folder_entity={"id": uuid.uuid4().hex, "path": "/a"},
        product_entity={
            "id": uuid.uuid4().hex,
            "name": "modelMain",
            "productType": "model",
            "productBaseType": "model",
        },
        version_entity={"id": uuid.uuid4().hex, "version": 1},
        representation_entity={
            "id": uuid.uuid4().hex,
            "name": repre_name,
            "context": {"ext": repre_name},
        },
    )


class AbcPlugin(LoadPlugin):
    label = "Abc"
    product_base_types = {"model"}
    representations = {"abc"}
    extensions = {"abc"}

    def initialize(self):
        self.updated = []

    def collect_containers(self):
        return [
            container
            for container in SCENE.values()
            if container.load_plugin_identifier == self.identifier
        ]

    def _update_container(self, container, context):
        self.updated.append(container.id)

    def _load_representation(self, item):
        return [ContainerItem(
            load_plugin_identifier=self.identifier,
            scene_identifier=uuid.uuid4().hex,
            project_name=item.context.project_name,
            representation_id=item.context.representation_id,
            label="loaded",
            namespace="ns",
        )]


class UsdPlugin(AbcPlugin):
    label = "Usd"
    representations = {"usd"}
    extensions = {"usd"}


class LegacyAbcLoader(LoaderPlugin):
    product_types = {"model"}
    product_base_types = {"model"}
    representations = {"abc"}
    extensions = {"abc"}


@pytest.fixture
def controller(monkeypatch):
    contexts = {}
    SCENE.clear()
    monkeypatch.setattr(
        context_module, "get_project_settings", lambda project_name: {}
    )
    monkeypatch.setattr(
        context_module,
        "discover_with_report",
        lambda superclasses: {
            LoadPlugin: SimpleNamespace(plugins=[AbcPlugin, UsdPlugin]),
            LoaderPlugin: SimpleNamespace(plugins=[LegacyAbcLoader]),
            LoaderHookPlugin: SimpleNamespace(plugins=[]),
        },
    )
    monkeypatch.setattr(
        context_module.LoadContext,
        "get_representation_contexts",
        lambda self, ids, project_name=None: {
            repre_id: contexts[repre_id]
            for repre_id in ids
            if repre_id in contexts
        },
    )
    controller = SceneInventoryController(FakeHost())

    def add_container(plugin_id):
        context = make_context()
        contexts[context.representation_id] = context
        item_id = uuid.uuid4().hex
        SCENE[item_id] = ContainerItem(
            load_plugin_identifier=plugin_id,
            scene_identifier=item_id,
            project_name=PROJECT_NAME,
            representation_id=context.representation_id,
            label="modelMain",
            namespace="ns",
        )
        return item_id

    def add_context(repre_name="abc"):
        context = make_context(repre_name)
        contexts[context.representation_id] = context
        return context.representation_id

    controller.add_container = add_container
    controller.add_context = add_context
    return controller


def test_switch_updates_with_own_plugin(controller):
    abc_id = controller.add_container("AbcPlugin")
    usd_id = controller.add_container("UsdPlugin")
    missing_id = controller.add_container("MissingPlugin")
    load_context = controller.get_load_context()

    errors = controller.change_representations(
        PROJECT_NAME,
        [abc_id, usd_id, missing_id],
        [
            controller.add_context("abc"),
            controller.add_context("usd"),
            controller.add_context("abc"),
        ],
    )

    # No plugin lists the container of a missing plugin
    assert errors == [(missing_id, CONTAINER_CHANGED_ERROR)]
    assert load_context.get_plugin("AbcPlugin").updated == [abc_id]
    assert load_context.get_plugin("UsdPlugin").updated == [usd_id]


def test_containers_of_a_closed_scene_are_not_touched(controller):
    kept_id = controller.add_container("AbcPlugin")
    closed_id = controller.add_container("AbcPlugin")
    controller.get_container_items()
    # Another file with the same container
    SCENE[kept_id] = dataclasses.replace(SCENE[kept_id])
    del SCENE[closed_id]
    plugin = controller.get_load_context().get_plugin("AbcPlugin")
    removed = []
    plugin._remove_container = removed.append

    errors = controller.remove_containers([closed_id, kept_id])

    assert errors == [(closed_id, CONTAINER_CHANGED_ERROR)]
    assert len(removed) == 1
    assert removed[0] is SCENE[kept_id]


def test_switch_to_representation_own_plugin_cannot_load(controller):
    item_id = controller.add_container("AbcPlugin")
    load_context = controller.get_load_context()

    errors = controller.change_representations(
        PROJECT_NAME, [item_id], [controller.add_context("usd")]
    )

    assert errors == [(item_id, "'AbcPlugin' can't load 'usd' of 'modelMain'")]
    assert load_context.get_plugin("AbcPlugin").updated == []
