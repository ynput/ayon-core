"""Load placeholders load through LoadContext.

Legacy loaders keep one load call per representation and pass their raw
return value to 'load_succeed'. Load plugins load all representations of
a placeholder at once and pass each 'ContainerItem' to 'load_succeed'.
"""
from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

import pytest

from ayon_core.pipeline.load import context as context_module
from ayon_core.pipeline.load.context import LoadContext
from ayon_core.pipeline.load.plugins import (
    LoaderHookPlugin,
    LoaderPlugin,
    LoadPlugin,
)
from ayon_core.pipeline.load.structures import (
    ContainerItem,
    LoadItemResult,
)
from ayon_core.pipeline.workfile import workfile_template_builder
from ayon_core.pipeline.workfile.workfile_template_builder import (
    PlaceholderLoadMixin,
)

PROJECT_NAME = "test_project"


class FakeHost:
    name = "fake"

    def get_current_project_name(self):
        return PROJECT_NAME

    def get_containers(self):
        return []


class BatchPlugin(LoadPlugin):
    product_base_types = {"model"}
    representations = {"abc"}

    def initialize(self):
        self.batches = []

    def collect_containers(self):
        return []

    def load_batch(self, items):
        self.batches.append(len(items))
        return [
            LoadItemResult(item, [ContainerItem(
                load_plugin_identifier=self.identifier,
                scene_identifier=uuid.uuid4().hex,
                project_name=item.context.project_name,
                representation_id=item.context.representation_id,
                label=item.context.product_name,
                namespace="ns",
            )])
            for item in items
        ]


class LegacyLoader(LoaderPlugin):
    product_types = {"model"}
    product_base_types = {"model"}
    representations = {"abc"}

    def load(self, context, name=None, namespace=None, options=None):
        if options.get("fail"):
            raise RuntimeError("load failed")
        return f"{name}_CON"


class FakePlaceholderPlugin(PlaceholderLoadMixin):
    def __init__(self, load_context, repre_contexts):
        self.builder = SimpleNamespace(get_load_context=lambda: load_context)
        self.project_name = PROJECT_NAME
        self.log = logging.getLogger("test")
        self._repre_contexts = repre_contexts
        self.events = []

    def _get_representations(self, placeholder):
        return [ctx["representation"] for ctx in self._repre_contexts]

    def _before_repre_load(self, placeholder, representation):
        self.events.append(("before", representation["id"]))

    def load_succeed(self, placeholder, container):
        self.events.append(("succeed", container))

    def load_failed(self, placeholder, representation):
        self.events.append(("failed", representation["id"]))

    def post_placeholder_process(self, placeholder, failed):
        self.events.append(("post", failed))


def make_repre_context(product_name):
    product_id = uuid.uuid4().hex
    return {
        "project": {"name": PROJECT_NAME},
        "folder": {"id": uuid.uuid4().hex, "path": "/assets/a"},
        "product": {
            "id": product_id,
            "name": product_name,
            "productType": "model",
            "productBaseType": "model",
        },
        "version": {
            "id": uuid.uuid4().hex, "version": 1, "productId": product_id
        },
        "representation": {
            "id": uuid.uuid4().hex, "name": "abc", "context": {"ext": "abc"}
        },
    }


@pytest.fixture
def make_plugin(monkeypatch):
    monkeypatch.setattr(
        context_module, "get_project_settings", lambda project_name: {}
    )

    def factory(plugin_classes, legacy_classes, repre_contexts):
        monkeypatch.setattr(
            context_module,
            "discover_with_report",
            lambda superclasses: {
                LoadPlugin: SimpleNamespace(plugins=list(plugin_classes)),
                LoaderPlugin: SimpleNamespace(plugins=list(legacy_classes)),
                LoaderHookPlugin: SimpleNamespace(plugins=[]),
            },
        )
        monkeypatch.setattr(
            workfile_template_builder,
            "get_representation_contexts",
            lambda project_name, repres: {
                ctx["representation"]["id"]: ctx for ctx in repre_contexts
            },
        )
        load_context = LoadContext(FakeHost())
        return (
            FakePlaceholderPlugin(load_context, repre_contexts),
            load_context,
        )

    return factory


def make_placeholder(loader, loader_args=""):
    return SimpleNamespace(
        scene_identifier="placeholder",
        data={
            "loader": loader,
            "loader_args": loader_args,
            "keep_placeholder": True,
        },
    )


def test_load_plugin_loads_placeholder_in_one_batch(make_plugin):
    repre_contexts = [make_repre_context(f"model{i}") for i in range(3)]
    plugin, load_context = make_plugin([BatchPlugin], [], repre_contexts)

    plugin.populate_load_placeholder(make_placeholder("BatchPlugin"))

    assert load_context.get_plugin("BatchPlugin").batches == [3]
    succeeded = [arg for event, arg in plugin.events if event == "succeed"]
    assert len(succeeded) == 3
    assert all(isinstance(item, ContainerItem) for item in succeeded)
    assert plugin.events[-1] == ("post", False)


def test_legacy_loader_loads_per_representation(make_plugin):
    repre_contexts = [make_repre_context(f"model{i}") for i in range(2)]
    plugin, _ = make_plugin([], [LegacyLoader], repre_contexts)

    plugin.populate_load_placeholder(make_placeholder("LegacyLoader"))

    repre_ids = [ctx["representation"]["id"] for ctx in repre_contexts]
    assert plugin.events == [
        ("before", repre_ids[0]),
        ("succeed", "model0_CON"),
        ("before", repre_ids[1]),
        ("succeed", "model1_CON"),
        ("post", False),
    ]


def test_failed_and_missing_loaders_report_failures(make_plugin):
    repre_contexts = [make_repre_context("model0")]
    plugin, _ = make_plugin([], [LegacyLoader], repre_contexts)
    repre_id = repre_contexts[0]["representation"]["id"]

    plugin.populate_load_placeholder(
        make_placeholder("LegacyLoader", "{'fail': True}")
    )
    plugin.populate_load_placeholder(make_placeholder("MissingLoader"))

    assert plugin.events == [
        ("before", repre_id),
        ("failed", repre_id),
        ("post", True),
        ("before", repre_id),
        ("failed", repre_id),
        ("post", True),
    ]
