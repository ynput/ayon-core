"""Scene inventory switches containers through LoadContext.

Load plugins are injected through a patched discovery, no server is
needed.
"""
from __future__ import annotations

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
from ayon_core.tools.sceneinventory.control import SceneInventoryController

PROJECT_NAME = "test_project"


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

    def update(self, container, context):
        self.updated.append(container.id)

    def load(self, item):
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
    records = {}
    controller.get_containers_by_item_ids = lambda item_ids: {
        item_id: records[item_id] for item_id in item_ids
    }

    def add_record(loader):
        context = make_context()
        contexts[context.representation_id] = context
        item_id = uuid.uuid4().hex
        records[item_id] = {
            "objectName": item_id,
            "loader": loader,
            "representation": context.representation_id,
            "name": "modelMain",
            "namespace": "ns",
        }
        return item_id

    def add_context(repre_name="abc"):
        context = make_context(repre_name)
        contexts[context.representation_id] = context
        return context.representation_id

    controller.add_record = add_record
    controller.add_context = add_context
    return controller


def test_switch_loader_items(controller):
    item_id = controller.add_record("AbcPlugin")

    items = controller.get_switch_loader_items(
        PROJECT_NAME, [item_id], [controller.add_context("abc")]
    )

    # Legacy loader without 'switch' can't take over the container
    assert [item["identifier"] for item in items] == ["AbcPlugin"]


def test_switch_containers_groups_by_own_plugin(controller):
    abc_id = controller.add_record("AbcPlugin")
    usd_id = controller.add_record("UsdPlugin")
    missing_id = controller.add_record("MissingPlugin")
    load_context = controller._get_load_context()

    errors = controller.switch_containers(
        PROJECT_NAME,
        None,
        [abc_id, usd_id, missing_id],
        [
            controller.add_context("abc"),
            controller.add_context("usd"),
            controller.add_context("abc"),
        ],
    )

    assert errors == [
        (missing_id, "Load plugin 'MissingPlugin' was not found")
    ]
    assert load_context.get_plugin("AbcPlugin").updated == [abc_id]
    assert load_context.get_plugin("UsdPlugin").updated == [usd_id]
