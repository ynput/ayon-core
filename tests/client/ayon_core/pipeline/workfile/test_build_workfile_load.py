"""Workfile build loads through LoadContext.

Each product loads one representation, loaders of the profile are tried in
order until one succeeds.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from ayon_core.pipeline.load import context as context_module
from ayon_core.pipeline.load.context import LoadContext
from ayon_core.pipeline.load.plugins import (
    LoaderHookPlugin,
    LoaderPlugin,
    LoadPlugin,
)
from ayon_core.pipeline.load.structures import (
    ContainerItem,
    RepresentationContext,
)
from ayon_core.pipeline.workfile.build_workfile import BuildWorkfile

PROJECT_NAME = "test_project"


class FakeHost:
    name = "fake"

    def get_current_project_name(self):
        return PROJECT_NAME

    def get_containers(self):
        return []


class FailingPlugin(LoadPlugin):
    product_base_types = {"*"}
    representations = {"*"}

    def collect_containers(self):
        return []

    def _load_representation(self, item):
        raise RuntimeError("failed")


class AbcPlugin(LoadPlugin):
    product_base_types = {"*"}
    representations = {"*"}

    def collect_containers(self):
        return []

    def _load_representation(self, item):
        return [ContainerItem(
            load_plugin_identifier=self.identifier,
            scene_identifier=uuid.uuid4().hex,
            project_name=item.context.project_name,
            representation_id=item.context.representation_id,
            label="loaded",
            namespace="ns",
        )]


class LegacyLoader(LoaderPlugin):
    product_types = {"*"}
    product_base_types = {"*"}
    representations = {"*"}

    def load(self, context, name=None, namespace=None, options=None):
        return f"{name}_CON"


def test_loaders_are_tried_in_order(monkeypatch):
    repre = {"id": uuid.uuid4().hex, "name": "abc", "context": {}}
    product = {
        "id": uuid.uuid4().hex,
        "name": "modelMain",
        "productType": "model",
        "productBaseType": "model",
        "data": {"families": ["model"]},
    }
    context = RepresentationContext(
        project_entity={"name": PROJECT_NAME},
        folder_entity={"id": uuid.uuid4().hex, "path": "/a"},
        product_entity=product,
        version_entity={"id": uuid.uuid4().hex, "version": 1},
        representation_entity=repre,
    )
    monkeypatch.setattr(
        context_module, "get_project_settings", lambda project_name: {}
    )
    monkeypatch.setattr(
        context_module,
        "discover_with_report",
        lambda superclasses: {
            LoadPlugin: SimpleNamespace(plugins=[FailingPlugin, AbcPlugin]),
            LoaderPlugin: SimpleNamespace(plugins=[LegacyLoader]),
            LoaderHookPlugin: SimpleNamespace(plugins=[]),
        },
    )
    monkeypatch.setattr(
        LoadContext,
        "get_representation_contexts",
        lambda self, ids, project_name=None: {repre["id"]: context},
    )
    plugins = LoadContext(FakeHost()).get_plugins()
    profile = {"repre_names_lowered": ["abc"]}

    def load(loaders):
        builder = BuildWorkfile()
        builder.build_presets = {
            "current_context": [{"product_base_types": ["model"]}]
        }
        return builder._load_containers(
            {product["id"]: [repre]},
            {product["id"]: product},
            {product["id"]: dict(profile, loaders=loaders)},
            plugins,
        )

    containers = load(["FailingPlugin", "AbcPlugin", "LegacyLoader"])
    assert len(containers) == 1
    assert containers[0].load_plugin_identifier == "AbcPlugin"

    assert load(["LegacyLoader"]) == ["modelMain_CON"]
