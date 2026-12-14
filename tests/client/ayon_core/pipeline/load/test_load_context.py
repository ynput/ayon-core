"""Tests for LoadContext and the load plugin batch protocol.

Plugins are injected through a patched discovery, no server is needed.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from ayon_core.pipeline.load import context as context_module
from ayon_core.pipeline.load.context import LoadContext
from ayon_core.pipeline.load.exceptions import UnavailableSharedData
from ayon_core.pipeline.load.plugins import (
    LoadPlugin,
    LoaderPlugin,
    LoaderHookPlugin,
)
from ayon_core.pipeline.load.structures import (
    ContainerItem,
    LoadItem,
    LoadItemResult,
    RepresentationContext,
)

PROJECT_NAME = "test_project"


class FakeHost:
    name = "fake"

    def __init__(self, records=None):
        self.records = list(records or [])
        self.get_containers_calls = 0

    def get_current_project_name(self):
        return PROJECT_NAME

    def get_containers(self):
        self.get_containers_calls += 1
        return list(self.records)


def make_context(
    product_base_type="model",
    repre_name="abc",
    ext="abc",
    product_name="modelMain",
):
    repre_id = uuid.uuid4().hex
    return RepresentationContext(
        project_entity={"name": PROJECT_NAME},
        folder_entity={"id": uuid.uuid4().hex, "path": "/assets/a"},
        product_entity={
            "id": uuid.uuid4().hex,
            "name": product_name,
            "productType": product_base_type,
            "productBaseType": product_base_type,
        },
        version_entity={"id": uuid.uuid4().hex, "version": 1},
        representation_entity={
            "id": repre_id,
            "name": repre_name,
            "context": {"ext": ext},
        },
    )


def make_container(plugin_id, context=None, container_id=None):
    if context is None:
        context = make_context()
    return ContainerItem(
        load_plugin_identifier=plugin_id,
        scene_identifier=container_id or uuid.uuid4().hex,
        project_name=context.project_name,
        representation_id=context.representation_id,
        label=context.product_name,
        namespace="ns",
    )


class SceneLoadPlugin(LoadPlugin):
    """Simple plugin keeping its 'scene' in a list."""
    product_base_types = {"model"}
    representations = {"abc"}
    extensions = {"abc"}

    def initialize(self):
        self.scene = []
        self.removed = []
        self.updated = []

    def collect_containers(self, host_containers):
        return super().collect_containers(host_containers) + self.scene

    def load(self, item):
        if item.options.get("fail"):
            raise RuntimeError("load failed")
        container = make_container(self.identifier, item.context)
        self.scene.append(container)
        return [container]

    def update(self, container, context):
        self.updated.append((container.id, context.representation_id))

    def remove(self, container):
        self.removed.append(container.id)
        self.scene = [c for c in self.scene if c.id != container.id]


class BatchLoadPlugin(SceneLoadPlugin):
    """Plugin that needs the whole selection at once."""

    def initialize(self):
        super().initialize()
        self.batches = []

    def load_batch(self, items):
        self.batches.append(len(items))
        if any(item.options.get("fail") for item in items):
            raise RuntimeError("batch failed")
        results = []
        for item in items:
            container = make_container(self.identifier, item.context)
            self.scene.append(container)
            results.append(LoadItemResult(item, [container]))
        return results


@pytest.fixture
def load_context_factory(monkeypatch):
    """Create LoadContext with given plugin classes."""
    monkeypatch.setattr(
        context_module, "get_project_settings", lambda project_name: {}
    )

    def factory(plugin_classes, legacy_classes=(), host=None):
        def fake_discover(superclasses):
            return {
                LoadPlugin: SimpleNamespace(plugins=list(plugin_classes)),
                LoaderPlugin: SimpleNamespace(plugins=list(legacy_classes)),
                LoaderHookPlugin: SimpleNamespace(plugins=[]),
            }

        monkeypatch.setattr(
            context_module, "discover_with_report", fake_discover
        )
        return LoadContext(host or FakeHost())

    return factory


def test_load_results_are_aligned_and_isolated(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin])
    ok_context = make_context()
    incompatible = make_context(product_base_type="look")
    failing = LoadItem(make_context(), options={"fail": True})

    result = load_context.load_representations(
        "SceneLoadPlugin", [ok_context, incompatible, failing, make_context()]
    )

    assert [item.success for item in result.items] == [
        True, False, False, True
    ]
    assert "can't load" in result.items[1].error
    assert result.items[2].error == "load failed"
    assert result.items[2].traceback
    assert len(result.containers) == 2


def test_batch_plugin_gets_whole_selection(load_context_factory):
    load_context = load_context_factory([BatchLoadPlugin])
    plugin = load_context.get_plugin("BatchLoadPlugin")

    result = load_context.load_representations(
        "BatchLoadPlugin", [make_context() for _ in range(3)]
    )

    assert plugin.batches == [3]
    assert result.success
    assert len(result.containers) == 3


def test_failing_batch_fails_all_its_items(load_context_factory):
    load_context = load_context_factory([BatchLoadPlugin])

    result = load_context.load_representations(
        "BatchLoadPlugin",
        [
            LoadItem(make_context()),
            LoadItem(make_context(), options={"fail": True}),
        ],
    )

    assert [item.error for item in result.items] == [
        "batch failed", "batch failed"
    ]


def test_loaded_containers_are_added_to_collected(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin])
    assert load_context.get_containers() == {}

    result = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    )

    container = result.containers[0]
    assert load_context.get_container_by_id(container.id) is container


def test_remove_uses_owner_plugin_and_drops_containers(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, BatchLoadPlugin])
    scene_plugin = load_context.get_plugin("SceneLoadPlugin")
    batch_plugin = load_context.get_plugin("BatchLoadPlugin")
    first = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    second = load_context.load_representations(
        "BatchLoadPlugin", [make_context()]
    ).containers[0]
    orphan = make_container("MissingPlugin")
    load_context.get_containers()

    result = load_context.remove_containers([second, orphan, first])

    assert [item.success for item in result.items] == [True, False, True]
    assert "MissingPlugin" in result.items[1].error
    assert scene_plugin.removed == [first.id]
    assert batch_plugin.removed == [second.id]
    assert load_context.get_container_by_id(first.id) is None


def test_change_representation_points_container_to_new_one(
    load_context_factory
):
    load_context = load_context_factory([SceneLoadPlugin])
    plugin = load_context.get_plugin("SceneLoadPlugin")
    container = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    new_context = make_context()

    result = load_context.change_representations(
        [(container, new_context)]
    )

    assert result.success
    assert plugin.updated == [(container.id, new_context.representation_id)]
    assert container.representation_id == new_context.representation_id


def test_containers_are_collected_lazily(load_context_factory):
    host = FakeHost()
    load_context = load_context_factory([], [LegacyAbcLoader], host=host)
    assert host.get_containers_calls == 0

    load_context.get_containers()
    load_context.get_containers()
    assert host.get_containers_calls == 1

    load_context.reset_containers()
    load_context.get_containers()
    assert host.get_containers_calls == 2


class LegacyAbcLoader(LoaderPlugin):
    product_types = {"model"}
    product_base_types = {"model"}
    representations = {"abc"}
    extensions = {"abc"}
    loaded = []

    def load(self, context, name=None, namespace=None, options=None):
        self.loaded.append((context, name, options))
        return f"{name}_CON"


def test_legacy_loader_gets_legacy_context(load_context_factory):
    LegacyAbcLoader.loaded = []
    load_context = load_context_factory([], [LegacyAbcLoader])
    context = make_context()

    result = load_context.load_representations(
        "LegacyAbcLoader", [context], options={"count": 2}
    )

    assert result.success
    assert result.items[0].legacy_result == "modelMain_CON"
    legacy_context, name, options = LegacyAbcLoader.loaded[0]
    assert legacy_context["representation"] is context.representation_entity
    assert name == "modelMain"
    assert options == {"count": 2}


def make_record(loader, container_id=None):
    return {
        "objectName": container_id or uuid.uuid4().hex,
        "loader": loader,
        "name": "modelMain",
        "namespace": "ns",
        "representation": uuid.uuid4().hex,
        "project_name": PROJECT_NAME,
    }


class OtherScenePlugin(SceneLoadPlugin):
    pass


class SharedScanPlugin(SceneLoadPlugin):
    """Lists containers from a scan shared with other plugins."""
    scans = 0

    def collect_containers(self, host_containers):
        shared = self.load_context.collection_shared_data
        if "scan" not in shared:
            SharedScanPlugin.scans += 1
            shared["scan"] = [make_record(self.identifier, "custom_1")]
        return [
            ContainerItem(
                load_plugin_identifier=self.identifier,
                scene_identifier=record["objectName"],
                project_name=PROJECT_NAME,
                representation_id=record["representation"],
                label="custom",
                namespace="ns",
            )
            for record in shared["scan"]
        ]


class OtherSharedScanPlugin(SharedScanPlugin):
    def collect_containers(self, host_containers):
        assert "scan" in self.load_context.collection_shared_data
        return []


def test_host_lists_containers_once_for_all_plugins(load_context_factory):
    host = FakeHost([
        make_record("SceneLoadPlugin", "a"),
        make_record("OtherScenePlugin", "b"),
        make_record("SceneLoadPlugin", "c"),
    ])
    load_context = load_context_factory(
        [SceneLoadPlugin, OtherScenePlugin], host=host
    )

    containers = load_context.get_containers()

    assert host.get_containers_calls == 1
    assert {
        container_id: container.load_plugin_identifier
        for container_id, container in containers.items()
    } == {
        "a": "SceneLoadPlugin",
        "b": "OtherScenePlugin",
        "c": "SceneLoadPlugin",
    }


def test_containers_of_unknown_plugins_are_listed(load_context_factory):
    host = FakeHost([
        make_record("SceneLoadPlugin", "known"),
        make_record("RemovedLoader", "orphan"),
    ])
    load_context = load_context_factory([SceneLoadPlugin], host=host)

    orphan = load_context.get_container_by_id("orphan")

    assert orphan is not None
    assert orphan.load_plugin_identifier == "RemovedLoader"
    assert load_context.get_plugin("RemovedLoader") is None


def test_shared_data_only_during_collection(load_context_factory):
    SharedScanPlugin.scans = 0
    load_context = load_context_factory(
        [SharedScanPlugin, OtherSharedScanPlugin]
    )

    containers = load_context.get_containers()

    assert SharedScanPlugin.scans == 1
    assert list(containers) == ["custom_1"]
    with pytest.raises(UnavailableSharedData):
        load_context.collection_shared_data
