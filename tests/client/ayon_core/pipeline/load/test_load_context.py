"""Tests for LoadContext and the load plugin batch protocol.

Plugins are injected through a patched discovery, no server is needed.
"""
from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace

import pytest

from ayon_core.pipeline.load import context as context_module
from ayon_core.pipeline.load.context import LoadContext
from ayon_core.pipeline.load.exceptions import UnavailableSharedData
from ayon_core.pipeline.load.plugins import (
    HostRecordLoadPlugin,
    LoadPlugin,
    LoaderPlugin,
    LoaderHookPlugin,
)
from ayon_core.pipeline.load.structures import (
    ContainerItem,
    LoadItem,
    LoadInstance,
    LoadItemResult,
    RepresentationContext,
    UpdateItem,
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

    def collect_containers(self):
        return list(self.scene)

    def _load_representation(self, item):
        if item.options.get("fail"):
            raise RuntimeError("load failed")
        container = make_container(self.identifier, item.context)
        self.scene.append(container)
        return [container]

    def _update_container(self, container, context):
        self.updated.append((container.id, context.representation_id))

    def _remove_container(self, container):
        self.removed.append(container.id)
        self.scene = [c for c in self.scene if c.id != container.id]


class BatchLoadPlugin(SceneLoadPlugin):
    """Plugin that needs the whole selection at once."""

    def initialize(self):
        super().initialize()
        self.batches = []

    def load(self, items):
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
        [UpdateItem(container, new_context)]
    )

    assert result.success
    assert plugin.updated == [(container.id, new_context.representation_id)]
    assert container.representation_id == new_context.representation_id


def test_change_to_incompatible_representation_fails(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin])
    result = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    )
    container = result.containers[0]
    repre_id = container.representation_id

    result = load_context.change_representations(
        [UpdateItem(container, make_context(product_base_type="audio"))]
    )

    assert "can't load" in result.items[0].error
    assert container.representation_id == repre_id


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
    icon = "fa.file"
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
    assert load_context.get_plugin("LegacyAbcLoader").icon == {
        "type": "awesome-font", "name": "fa.file", "color": "white"
    }


def make_record(loader, container_id=None):
    return {
        "objectName": container_id or uuid.uuid4().hex,
        "loader": loader,
        "name": "modelMain",
        "namespace": "ns",
        "representation": uuid.uuid4().hex,
        "project_name": PROJECT_NAME,
    }


class SharedScanPlugin(SceneLoadPlugin):
    """Lists containers from a scan shared with other plugins."""
    scans = 0

    def collect_containers(self):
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
    def collect_containers(self):
        assert "scan" in self.load_context.collection_shared_data
        return []


class OtherLegacyAbcLoader(LegacyAbcLoader):
    pass


def test_legacy_loaders_list_host_once(load_context_factory):
    host = FakeHost([
        make_record("LegacyAbcLoader", "a"),
        make_record("OtherLegacyAbcLoader", "b"),
        make_record("LegacyAbcLoader", "c"),
        make_record("RemovedLoader", "orphan"),
    ])
    load_context = load_context_factory(
        [SceneLoadPlugin], [LegacyAbcLoader, OtherLegacyAbcLoader], host=host
    )

    containers = load_context.get_containers()

    assert host.get_containers_calls == 1
    assert {
        container_id: container.load_plugin_identifier
        for container_id, container in containers.items()
    } == {
        "a": "LegacyAbcLoader",
        "b": "OtherLegacyAbcLoader",
        "c": "LegacyAbcLoader",
    }


def test_load_plugins_collect_without_host(load_context_factory):
    host = FakeHost([make_record("SceneLoadPlugin", "a")])
    load_context = load_context_factory([SceneLoadPlugin], host=host)

    assert load_context.get_containers() == {}
    assert host.get_containers_calls == 0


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


class FakeServer:
    """Entities of products with versions 1-3 and a hero version."""

    def __init__(self, product_count, missing_files=()):
        self.calls = 0
        self.missing_files = set(missing_files)
        self.folder = {"id": "folder", "path": "/assets/a", "name": "a"}
        self.products = {}
        self.versions = {}
        self.repres = {}
        for product_index in range(product_count):
            product_id = f"product{product_index}"
            self.products[product_id] = {
                "id": product_id,
                "name": f"model{product_index}",
                "folderId": "folder",
                "productType": "model",
                "productBaseType": "model",
            }
            for number in (1, 2, 3, -3):
                version_id = f"{product_id}_v{number}"
                self.versions[version_id] = {
                    "id": version_id,
                    "productId": product_id,
                    "version": number,
                }
                repre_id = uuid.uuid5(uuid.NAMESPACE_OID, version_id).hex
                self.repres[repre_id] = {
                    "id": repre_id,
                    "name": "abc",
                    "versionId": version_id,
                    "context": {"ext": "abc"},
                }

    def repre_id(self, product_index, number):
        version_id = f"product{product_index}_v{number}"
        return uuid.uuid5(uuid.NAMESPACE_OID, version_id).hex

    def _call(self):
        self.calls += 1

    def get_representations(
        self, project_name, representation_ids=None,
        representation_names=None, version_ids=None, fields=None,
    ):
        self._call()
        for repre_id in representation_ids or ():
            uuid.UUID(repre_id)
        for repre in self.repres.values():
            if representation_ids is not None and (
                repre["id"] not in representation_ids
            ):
                continue
            if version_ids is not None and (
                repre["versionId"] not in version_ids
            ):
                continue
            if representation_names is not None and (
                repre["name"] not in representation_names
            ):
                continue
            yield repre

    def get_versions(
        self, project_name, version_ids=None, product_ids=None,
        versions=None, fields=None,
    ):
        self._call()
        for version in self.versions.values():
            if version_ids is not None and version["id"] not in version_ids:
                continue
            if product_ids is not None and (
                version["productId"] not in product_ids
            ):
                continue
            if versions is not None and version["version"] not in versions:
                continue
            yield version

    def get_last_versions(self, project_name, product_ids):
        self._call()
        return {
            product_id: self.versions[f"{product_id}_v3"]
            for product_id in product_ids
        }

    def get_hero_versions(self, project_name, product_ids=None):
        self._call()
        for product_id in product_ids:
            yield self.versions[f"{product_id}_v-3"]

    def get_products(self, project_name, product_ids=None):
        self._call()
        return [self.products[product_id] for product_id in product_ids]

    def get_folders(self, project_name, folder_ids=None):
        self._call()
        return [self.folder]

    def get_project(self, project_name):
        self._call()
        return {"name": project_name}

    def path(self, repre_entity, anatomy):
        return repre_entity["id"]

    def exists(self, path):
        return path not in self.missing_files


@pytest.fixture
def fake_server(monkeypatch):
    def factory(product_count, missing_files=()):
        server = FakeServer(product_count, missing_files)
        for name in (
            "get_representations",
            "get_versions",
            "get_last_versions",
            "get_hero_versions",
            "get_products",
            "get_folders",
            "get_project",
        ):
            monkeypatch.setattr(
                context_module.ayon_api, name, getattr(server, name)
            )
        monkeypatch.setattr(
            context_module, "Anatomy", lambda *args, **kwargs: None
        )
        monkeypatch.setattr(
            context_module,
            "get_representation_path_with_anatomy",
            server.path,
        )
        monkeypatch.setattr(context_module.os.path, "exists", server.exists)
        return server

    return factory


def _update_containers(load_context, server, count, version=-1):
    containers = [
        ContainerItem(
            load_plugin_identifier="SceneLoadPlugin",
            scene_identifier=f"c{index}",
            project_name=PROJECT_NAME,
            representation_id=server.repre_id(index, 1),
            label="model",
            namespace="ns",
        )
        for index in range(count)
    ]
    return containers, load_context.update_containers(containers, version)


def test_update_checks_each_path_once(
    load_context_factory, fake_server, monkeypatch
):
    server = fake_server(1)
    checked = []

    def exists(path):
        checked.append(path)
        return server.exists(path)

    monkeypatch.setattr(context_module.os.path, "exists", exists)
    load_context = load_context_factory([SceneLoadPlugin])
    containers = [
        ContainerItem(
            load_plugin_identifier="SceneLoadPlugin",
            scene_identifier=f"c{index}",
            project_name=PROJECT_NAME,
            representation_id=server.repre_id(0, 1),
            label="model",
            namespace="ns",
        )
        for index in range(5)
    ]

    result = load_context.update_containers(containers, -1)

    assert result.success, result.errors
    assert len(checked) == 1


def test_update_requests_do_not_grow_with_containers(
    load_context_factory, fake_server
):
    few_server = fake_server(2)
    load_context = load_context_factory([SceneLoadPlugin])
    _, result = _update_containers(load_context, few_server, 2)
    assert result.success
    few_calls = few_server.calls

    many_server = fake_server(50)
    load_context = load_context_factory([SceneLoadPlugin])
    _, result = _update_containers(load_context, many_server, 50)
    assert result.success
    assert many_server.calls == few_calls


def test_update_to_latest_hero_and_explicit_version(
    load_context_factory, fake_server
):
    from ayon_core.pipeline.load import HeroVersionType

    server = fake_server(3)
    load_context = load_context_factory([SceneLoadPlugin])

    containers, result = _update_containers(
        load_context, server, 3, version=[-1, HeroVersionType(3), 2]
    )

    assert result.success
    assert [c.representation_id for c in containers] == [
        server.repre_id(0, 3),
        server.repre_id(1, -3),
        server.repre_id(2, 2),
    ]


def test_update_reports_missing_version_and_file(
    load_context_factory, fake_server
):
    server = fake_server(2)
    server.missing_files.add(server.repre_id(1, 2))
    load_context = load_context_factory([SceneLoadPlugin])
    plugin = load_context.get_plugin("SceneLoadPlugin")

    containers, result = _update_containers(
        load_context, server, 2, version=[7, 2]
    )
    assert [item.item for item in result.items] == containers

    assert result.items[0].error == "Failed to find matching version"
    assert "doesn't exist" in result.items[1].error
    assert plugin.updated == []


class LegacyUpdateLoader(LegacyAbcLoader):
    updated = []

    def update(self, container, context):
        self.updated.append(container["objectName"])


class OptionsPlugin(BatchLoadPlugin):
    """Batch plugin with an option."""

    def get_options(self, contexts):
        from ayon_core.lib.attribute_definitions import NumberDef

        return [NumberDef("count", default=1)]

    def load(self, items):
        self.received_options = [item.options for item in items]
        return super().load(items)


def _make_selection(contexts, selected_type="representation"):
    from ayon_core.pipeline.actions import (
        LoaderActionSelection,
        SelectionEntitiesCache,
    )

    def by_id(entities):
        return {entity["id"]: entity for entity in entities}

    for context in contexts:
        context.representation_entity["versionId"] = (
            context.version_entity["id"]
        )
        context.version_entity["productId"] = context.product_entity["id"]
        context.product_entity["folderId"] = context.folder_entity["id"]

    cache = SelectionEntitiesCache(
        PROJECT_NAME,
        project_entity=contexts[0].project_entity,
        folders_by_id=by_id(c.folder_entity for c in contexts),
        products_by_id=by_id(c.product_entity for c in contexts),
        versions_by_id=by_id(c.version_entity for c in contexts),
        representations_by_id=by_id(
            c.representation_entity for c in contexts
        ),
    )
    selected_ids = {c.representation_id for c in contexts}
    return LoaderActionSelection(
        PROJECT_NAME, selected_ids, selected_type, entities_cache=cache
    )


def test_default_loader_action_loads_whole_selection(load_context_factory):
    from ayon_core.pipeline.actions import LoaderActionTriggerInfo
    from ayon_core.plugins.loader.load_plugins import LoadPluginsAction

    load_context = load_context_factory([OptionsPlugin], [LegacyAbcLoader])
    actions_context = SimpleNamespace(get_host=lambda: load_context.host)
    action = LoadPluginsAction(actions_context)
    action._load_context = load_context
    contexts = [make_context() for _ in range(3)]
    selection = _make_selection(contexts)

    items = action.get_action_items(selection)

    # Legacy loaders are listed by the loader tool itself
    assert [item.label for item in items] == ["OptionsPlugin (abc)"]
    item = items[0]
    assert item.alternative_launch_items[0].identifier == "options"

    form_result = action.execute_action(
        selection,
        item.data,
        {},
        LoaderActionTriggerInfo(alternative_identifier="options"),
    )
    assert form_result.form.fields[0].key == "count"

    result = action.execute_action(
        selection, item.data, {"count": 4}, LoaderActionTriggerInfo()
    )

    plugin = load_context.get_plugin("OptionsPlugin")
    assert result.success
    assert plugin.batches == [3]
    assert plugin.received_options == [{"count": 4}] * 3


class ScopedPlugin(SceneLoadPlugin):
    """Plugin with an operation scope, e.g. from a host's base plugin."""
    scopes = []

    @contextlib.contextmanager
    def operation_scope(self, operation):
        ScopedPlugin.scopes.append(operation)
        yield
        ScopedPlugin.scopes.append("exit")

    def _load_representation(self, item):
        data = self.load_context.operation_shared_data
        data["loads"] = data.get("loads", 0) + 1
        return super()._load_representation(item)


class ScopedLayoutPlugin(ScopedPlugin):
    """Loads an element through another plugin, like a layout."""

    def _load_representation(self, item):
        containers = super()._load_representation(item)
        self.load_context.load_representations(
            "ScopedPlugin", [make_context()]
        )
        return containers


def test_operation_scope_wraps_nested_calls(load_context_factory):
    ScopedPlugin.scopes = []
    load_context = load_context_factory(
        [ScopedPlugin, ScopedLayoutPlugin, SceneLoadPlugin]
    )

    # The element loads in the scope of the layout, plugins with the same
    #   implementation share one scope
    layout = load_context.load_representations(
        "ScopedLayoutPlugin", [make_context()]
    ).containers[0]
    assert ScopedPlugin.scopes == ["load", "exit"]
    with pytest.raises(UnavailableSharedData):
        load_context.operation_shared_data

    result = load_context.change_representations(
        [UpdateItem(layout, make_context())]
    )
    assert result.success, result.errors
    assert ScopedPlugin.scopes == ["load", "exit", "update", "exit"]

    # A plugin without a scope enters none
    load_context.load_representations("SceneLoadPlugin", [make_context()])
    assert ScopedPlugin.scopes == ["load", "exit", "update", "exit"]


def test_default_options_are_filled(load_context_factory):
    load_context = load_context_factory([OptionsPlugin])
    plugin = load_context.get_plugin("OptionsPlugin")

    load_context.load_representations(
        "OptionsPlugin",
        [make_context(), LoadItem(make_context(), options={"count": 3})],
    )

    assert plugin.received_options == [{"count": 1}, {"count": 3}]


class RenamingPlugin(SceneLoadPlugin):
    """Update gives the container a new identity, e.g. renames its node."""

    def _update_container(self, container, context):
        self.scene = [c for c in self.scene if c.id != container.id]
        renamed = make_container(self.identifier, context)
        self.scene.append(renamed)
        return [renamed]


def test_update_that_replaces_container_relists(load_context_factory):
    load_context = load_context_factory([RenamingPlugin])
    old = load_context.load_representations(
        "RenamingPlugin", [make_context()]
    ).containers[0]
    load_context.get_containers()
    context = make_context()

    result = load_context.change_representations([UpdateItem(old, context)])

    assert result.success, result.errors
    renamed = result.containers[0]
    assert renamed.id != old.id
    assert load_context.get_container_by_id(old.id) is None
    assert load_context.get_container_by_id(renamed.id) is not None
    assert old.representation_id != context.representation_id


def test_load_plugin_wins_over_legacy_loader_of_same_name(
    load_context_factory
):
    class SceneLoadPluginLegacy(LegacyAbcLoader):
        pass

    SceneLoadPluginLegacy.__name__ = "SceneLoadPlugin"
    load_context = load_context_factory(
        [SceneLoadPlugin], legacy_classes=[SceneLoadPluginLegacy]
    )

    plugin = load_context.get_plugin("SceneLoadPlugin")
    assert type(plugin) is SceneLoadPlugin


def test_records_without_valid_ids(
    load_context_factory, fake_server, caplog
):
    server = fake_server(1)
    bad_repre = make_record("LegacyUpdateLoader", "bad_CON")
    bad_repre["representation"] = "not-an-id"
    valid = make_record("LegacyUpdateLoader", "valid_CON")
    valid["representation"] = server.repre_id(0, 1)
    no_name = make_record("LegacyUpdateLoader")
    del no_name["objectName"]
    load_context = load_context_factory(
        [], [LegacyUpdateLoader], host=FakeHost([bad_repre, valid, no_name])
    )

    with caplog.at_level("WARNING"):
        containers = list(load_context.get_containers().values())

    assert len(containers) == 3
    assert "has no 'objectName'" in caplog.text
    # The invalid id does not break the update of the other container
    result = load_context.update_containers(containers[:2])
    assert "was not found" in result.items[0].error
    assert result.items[1].success, result.errors


def test_record_label_is_the_name_in_the_scene(load_context_factory):
    # Both records have the same product name
    node = make_record("LegacyAbcLoader", "/obj/hero_01")
    hidden_node = make_record("LegacyAbcLoader", "hero_02__modelMain_CON")
    hidden_node["label"] = "hero_02_"
    load_context = load_context_factory(
        [], [LegacyAbcLoader], host=FakeHost([node, hidden_node])
    )

    assert {
        container.id: container.label
        for container in load_context.get_containers().values()
    } == {
        "/obj/hero_01": "/obj/hero_01",
        "hero_02__modelMain_CON": "hero_02_",
    }


class NodeLoadPlugin(HostRecordLoadPlugin):
    """Host plugin that keeps the scene node of its records."""

    def container_from_record(self, record):
        container = super().container_from_record(record)
        container.transient_data["node"] = record["node"]
        return container


def test_host_plugins_and_legacy_loaders_list_host_once(load_context_factory):
    node = object()
    host = FakeHost([
        {**make_record("NodeLoadPlugin", "a_CON"), "node": node},
        make_record("LegacyAbcLoader", "b_CON"),
    ])
    load_context = load_context_factory(
        [NodeLoadPlugin], [LegacyAbcLoader], host=host
    )

    containers = load_context.get_containers()

    assert host.get_containers_calls == 1
    assert {
        container.id: container.load_plugin_identifier
        for container in containers.values()
    } == {"a_CON": "NodeLoadPlugin", "b_CON": "LegacyAbcLoader"}
    assert containers["a_CON"].transient_data["node"] is node


class SceneNode:
    """Scene object in a host record that can't be copied."""

    def __deepcopy__(self, memo):
        raise TypeError("cannot pickle 'SwigPyObject' object")


def test_legacy_loaders_get_host_record_unchanged(load_context_factory):
    LegacyUpdateLoader.updated = []
    record = make_record("LegacyUpdateLoader")
    record["node"] = SceneNode()
    load_context = load_context_factory(
        [], [LegacyUpdateLoader], host=FakeHost([record])
    )
    container = load_context.get_container_by_id(record["objectName"])
    context = make_context()

    result = load_context.change_representations(
        [UpdateItem(container, context)]
    )

    assert result.success, result.errors
    assert container.transient_data["host_record"] is record
    assert LegacyUpdateLoader.updated == [record["objectName"]]
    assert record["representation"] == context.representation_id


class ReloadPlugin(HostRecordLoadPlugin):
    """Host plugin that keeps its records on the host."""
    product_base_types = {"model"}
    representations = {"abc"}

    def _load_representation(self, item):
        record = make_record(self.identifier)
        record["representation"] = item.context.representation_id
        self.load_context.host.records.append(record)
        return [self.container_from_record(record)]

    def _remove_container(self, container):
        self.load_context.host.records.remove(
            container.transient_data["host_record"]
        )


def _remove_and_load(monkeypatch, host, records, contexts):
    from ayon_core.plugins.inventory import remove_and_load

    monkeypatch.setattr(remove_and_load, "registered_host", lambda: host)
    monkeypatch.setattr(
        LoadContext,
        "get_representation_contexts",
        lambda self, repre_ids, project_name=None: {
            repre_id: contexts[repre_id]
            for repre_id in repre_ids
            if repre_id in contexts
        },
    )

    remove_and_load.RemoveAndLoad().process(records)


def _record_context(record, **kwargs):
    context = make_context(**kwargs)
    context.representation_entity["id"] = record["representation"]
    return context


def test_remove_and_load_action_reloads_load_plugin_containers(
    load_context_factory, monkeypatch
):
    records = [make_record("ReloadPlugin"), make_record("ReloadPlugin")]
    missing = make_record("ReloadPlugin")
    kept = make_record("ReloadPlugin")
    host = FakeHost([*records, missing, kept])
    load_context_factory([ReloadPlugin], host=host)
    contexts = {
        record["representation"]: _record_context(record)
        for record in records
    }

    _remove_and_load(monkeypatch, host, [*records, missing], contexts)

    # Without its representation a container can't be loaded again
    assert host.records[:2] == [missing, kept]
    assert [record["representation"] for record in host.records[2:]] == [
        record["representation"] for record in records
    ]
    assert not any(record in host.records for record in records)


def test_remove_and_load_action_keeps_what_it_cannot_load(
    load_context_factory, monkeypatch
):
    record = make_record("ReloadPlugin")
    host = FakeHost([record])
    load_context_factory([ReloadPlugin], host=host)
    # E.g. the settings of the plugin changed since it was loaded
    context = _record_context(record, repre_name="usd")

    with pytest.raises(RuntimeError, match="can't load 'usd'"):
        _remove_and_load(
            monkeypatch, host, [record], {record["representation"]: context}
        )

    assert host.records == [record]


class TimelineClip:
    """Clip on a timeline that uses a media pool item."""

    def __init__(self, name, media_id):
        self.id = uuid.uuid4().hex
        self.name = name
        self.media_id = media_id


class MediaPoolPlugin(LoadPlugin):
    """Shaped like Resolve: a container per media pool item.

    The timeline clips that use a media pool item are the load instances
    of its container.
    """
    product_base_types = {"plate"}
    representations = {"exr"}
    extensions = {"exr"}

    def initialize(self):
        self.media = {}
        self.clips = []

    def add_clips(self, media_id, *names):
        clips = [TimelineClip(name, media_id) for name in names]
        self.clips.extend(clips)
        return clips

    def collect_containers(self):
        return [self._container(media_id) for media_id in self.media]

    def _load_representation(self, item):
        media_id = f"media_{len(self.media)}"
        self.media[media_id] = item.context.representation_id
        return [self._container(media_id)]

    def _update_container(self, container, context):
        self.media[container.id] = context.representation_id

    def _update_load_instances(self, container, context, load_instance_ids):
        new_containers = self._load_representation(LoadItem(context))
        for load_instance in container.load_instances:
            if load_instance.id in load_instance_ids:
                clip = load_instance.transient_data["clip"]
                clip.media_id = new_containers[0].id
        return new_containers

    def _remove_container(self, container):
        del self.media[container.id]
        self.clips = [c for c in self.clips if c.media_id != container.id]

    def _remove_load_instances(self, container, load_instance_ids):
        self.clips = [c for c in self.clips if c.id not in load_instance_ids]

    def _container(self, media_id):
        return ContainerItem(
            load_plugin_identifier=self.identifier,
            scene_identifier=media_id,
            project_name=PROJECT_NAME,
            representation_id=self.media[media_id],
            label=media_id,
            namespace=media_id,
            load_instances=[
                LoadInstance(clip.id, clip.name, {"clip": clip})
                for clip in self.clips
                if clip.media_id == media_id
            ],
        )


def make_plate_context():
    return make_context("plate", "exr", "exr", "plateMain")


def _media_with_clips(load_context, repre_id=None):
    """Media pool item used by three clips, listed by the load context."""
    plugin = load_context.get_plugin("MediaPoolPlugin")
    context = make_plate_context()
    if repre_id is not None:
        context.representation_entity["id"] = repre_id
    media_id = load_context.load_representations(
        "MediaPoolPlugin", [context]
    ).containers[0].id
    clips = plugin.add_clips(media_id, "sh010", "sh020", "sh030")
    load_context.reset_containers()
    return plugin, load_context.get_container_by_id(media_id), clips


def _clip_ids_by_container(load_context):
    return {
        container.id: [li.id for li in container.load_instances]
        for container in load_context.get_containers().values()
    }


def test_containers_list_their_load_instances(load_context_factory):
    load_context = load_context_factory([MediaPoolPlugin])
    plugin, container, clips = _media_with_clips(load_context)
    unused = load_context.load_representations(
        "MediaPoolPlugin", [make_plate_context()]
    ).containers[0]
    load_context.reset_containers()

    containers = load_context.get_containers()

    load_instances = containers[container.id].load_instances
    assert [li.label for li in load_instances] == ["sh010", "sh020", "sh030"]
    assert [li.id for li in load_instances] == [clip.id for clip in clips]
    assert load_instances[0].transient_data["clip"] is clips[0]
    assert containers[unused.id].load_instances == []


def test_update_whole_container_keeps_its_load_instances(
    load_context_factory
):
    load_context = load_context_factory([MediaPoolPlugin])
    _, container, clips = _media_with_clips(load_context)
    context = make_plate_context()

    result = load_context.change_representations(
        [UpdateItem(container, context)]
    )

    assert result.success, result.errors
    assert load_context.get_container_by_id(container.id) is container
    assert container.representation_id == context.representation_id
    assert _clip_ids_by_container(load_context) == {
        container.id: [clip.id for clip in clips]
    }


def test_update_one_load_instance_moves_it_to_new_container(
    load_context_factory
):
    load_context = load_context_factory([MediaPoolPlugin])
    _, container, clips = _media_with_clips(load_context)
    old_repre_id = container.representation_id
    context = make_plate_context()

    result = load_context.change_representations(
        [UpdateItem(container, context, [clips[1].id])]
    )

    assert result.success, result.errors
    new_container = result.containers[0]
    assert _clip_ids_by_container(load_context) == {
        container.id: [clips[0].id, clips[2].id],
        new_container.id: [clips[1].id],
    }
    containers = load_context.get_containers()
    assert container.representation_id == old_repre_id
    assert containers[container.id].representation_id == old_repre_id
    assert (
        containers[new_container.id].representation_id
        == context.representation_id
    )


def test_update_load_instance_to_latest_version(
    load_context_factory, fake_server
):
    server = fake_server(1)
    load_context = load_context_factory([MediaPoolPlugin])
    _, container, clips = _media_with_clips(
        load_context, server.repre_id(0, 1)
    )

    result = load_context.update_containers(
        [container], -1, [[clips[0].id]]
    )

    assert result.success, result.errors
    new_container = result.containers[0]
    assert new_container.representation_id == server.repre_id(0, 3)
    assert _clip_ids_by_container(load_context) == {
        container.id: [clips[1].id, clips[2].id],
        new_container.id: [clips[0].id],
    }


def test_remove_load_instances_keeps_container(load_context_factory):
    load_context = load_context_factory([MediaPoolPlugin])
    plugin, container, clips = _media_with_clips(load_context)

    result = load_context.remove_containers([container], [[clips[0].id]])

    assert result.success, result.errors
    assert _clip_ids_by_container(load_context) == {
        container.id: [clips[1].id, clips[2].id]
    }

    container = load_context.get_container_by_id(container.id)
    result = load_context.remove_containers([container])

    assert result.success, result.errors
    assert load_context.get_containers() == {}
    assert plugin.clips == []


def test_unknown_load_instances_fail_without_plugin_call(
    load_context_factory
):
    load_context = load_context_factory([MediaPoolPlugin, SceneLoadPlugin])
    plugin, container, clips = _media_with_clips(load_context)
    scene_plugin = load_context.get_plugin("SceneLoadPlugin")
    model = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]

    result = load_context.remove_containers(
        [container, model], [["missing"], [clips[0].id]]
    )

    assert [item.error for item in result.items] == [
        "Container 'media_0' has no load instances missing",
        f"Container 'modelMain' has no load instances {clips[0].id}",
    ]
    assert len(plugin.clips) == 3
    assert scene_plugin.removed == []


def test_containers_without_load_instances_are_unchanged(
    load_context_factory
):
    load_context = load_context_factory([SceneLoadPlugin])
    plugin = load_context.get_plugin("SceneLoadPlugin")
    container = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    load_context.get_containers()
    context = make_context()

    result = load_context.change_representations(
        [UpdateItem(container, context)]
    )

    assert result.success, result.errors
    assert container.load_instances == []
    assert plugin.updated == [(container.id, context.representation_id)]
    # Updated in place, the collected containers are kept
    assert load_context.get_container_by_id(container.id) is container


def test_load_another_use_of_loaded_media(load_context_factory, monkeypatch):
    load_context = load_context_factory([MediaPoolPlugin])
    plugin, container, _ = _media_with_clips(load_context)
    media_id = container.id

    def load_clip(item):
        plugin.add_clips(media_id, "sh040")
        return [plugin._container(media_id)]

    monkeypatch.setattr(plugin, "_load_representation", load_clip)
    load_context.load_representations(
        "MediaPoolPlugin", [make_plate_context()]
    )

    container = load_context.get_container_by_id(media_id)
    assert len(container.load_instances) == 4
