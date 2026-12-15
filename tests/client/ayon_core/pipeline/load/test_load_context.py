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
    icon = "fa.file"
    product_types = {"model"}
    product_base_types = {"model"}
    representations = {"abc"}
    extensions = {"abc"}
    loaded = []
    namespaces = []

    def load(self, context, name=None, namespace=None, options=None):
        self.loaded.append((context, name, options))
        self.namespaces.append(namespace)
        return f"{name}_CON"


def test_legacy_loader_gets_legacy_context(load_context_factory):
    LegacyAbcLoader.loaded = []
    LegacyAbcLoader.namespaces = []
    load_context = load_context_factory([], [LegacyAbcLoader])
    context = make_context()

    result = load_context.load_representations(
        "LegacyAbcLoader",
        [context, LoadItem(make_context(), namespace="element_01")],
        options={"count": 2},
    )

    assert result.success
    assert result.items[0].legacy_result == "modelMain_CON"
    legacy_context, name, options = LegacyAbcLoader.loaded[0]
    assert legacy_context["representation"] is context.representation_entity
    assert name == "modelMain"
    assert options == {"count": 2}
    assert LegacyAbcLoader.namespaces == [None, "element_01"]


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

    _, result = _update_containers(load_context, server, 2, version=[7, 2])

    assert result.items[0].error == "Failed to find matching version"
    assert "doesn't exist" in result.items[1].error
    assert plugin.updated == []


class ConvertingPlugin(SceneLoadPlugin):
    """Takes over containers of other plugins without removing them."""

    def switch(self, container, context):
        converted = make_container(self.identifier, context, container.id)
        self.scene.append(converted)
        return [converted]


def test_switch_within_plugin_updates(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin])
    plugin = load_context.get_plugin("SceneLoadPlugin")
    container = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    new_context = make_context()

    result = load_context.switch_containers(
        "SceneLoadPlugin", [(container, new_context)]
    )

    assert result.success
    assert plugin.updated == [(container.id, new_context.representation_id)]
    assert plugin.removed == []


def test_switch_to_other_plugin_removes_and_loads(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, OtherScenePlugin])
    source = load_context.get_plugin("SceneLoadPlugin")
    old = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    load_context.get_containers()

    result = load_context.switch_containers(
        "OtherScenePlugin", [(old, make_context())]
    )

    assert result.success
    new = result.containers[0]
    assert new.load_plugin_identifier == "OtherScenePlugin"
    assert source.removed == [old.id]
    assert load_context.get_container_by_id(old.id) is None
    assert load_context.get_container_by_id(new.id) is new


def test_switch_can_convert_instead_of_remove(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, ConvertingPlugin])
    source = load_context.get_plugin("SceneLoadPlugin")
    old = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    load_context.get_containers()

    result = load_context.switch_containers(
        "ConvertingPlugin", [(old, make_context())]
    )

    assert result.success
    assert source.removed == []
    converted = load_context.get_container_by_id(old.id)
    assert converted is result.containers[0]
    assert converted.load_plugin_identifier == "ConvertingPlugin"


def test_switch_to_incompatible_representation_fails(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, OtherScenePlugin])
    old = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]

    result = load_context.switch_containers(
        "OtherScenePlugin", [(old, make_context(repre_name="usd"))]
    )

    assert "can't load" in result.items[0].error


class SwitchHookPlugin(SceneLoadPlugin):
    """Plugin that sees all switched containers at once."""

    def initialize(self):
        super().initialize()
        self.update_batches = []
        self.switched = []

    def update_batch(self, items):
        self.update_batches.append(len(items))
        return super().update_batch(items)

    def switch(self, container, context):
        self.switched.append(container.id)
        return super().switch(container, context)


def test_switch_within_plugin_is_one_update_batch(load_context_factory):
    load_context = load_context_factory([SwitchHookPlugin])
    plugin = load_context.get_plugin("SwitchHookPlugin")
    containers = load_context.load_representations(
        "SwitchHookPlugin", [make_context(), make_context()]
    ).containers
    load_context.get_containers()
    new_context = make_context()

    result = load_context.switch_containers(
        "SwitchHookPlugin",
        [(container, new_context) for container in containers],
    )

    assert result.success
    assert plugin.update_batches == [2]
    assert plugin.switched == []
    assert containers[0].representation_id == new_context.representation_id
    assert load_context.get_container_by_id(containers[0].id) is containers[0]


class LegacySwitchLoader(LegacyAbcLoader):
    def switch(self, container, context):
        self.switched.append(container["objectName"])


class LegacyNoSwitchLoader(LegacyAbcLoader):
    updated = []

    def update(self, container, context):
        self.updated.append(container["objectName"])


def test_legacy_switch_rules(load_context_factory):
    LegacySwitchLoader.switched = []
    LegacyNoSwitchLoader.updated = []
    load_context = load_context_factory(
        [SceneLoadPlugin], [LegacySwitchLoader, LegacyNoSwitchLoader]
    )
    container = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]
    context = make_context()
    legacy_container = ContainerItem(
        load_plugin_identifier="LegacyNoSwitchLoader",
        scene_identifier="legacy_CON",
        project_name=context.project_name,
        representation_id=context.representation_id,
        label="legacy",
        namespace="ns",
        scene_data={"objectName": "legacy_CON"},
    )

    assert load_context.can_switch_container(
        "LegacySwitchLoader", container
    )
    assert not load_context.can_switch_container(
        "LegacyNoSwitchLoader", container
    )
    result = load_context.switch_containers(
        "LegacyNoSwitchLoader", [(legacy_container, make_context())]
    )
    assert result.success
    assert LegacyNoSwitchLoader.updated == ["legacy_CON"]

    own_container = ContainerItem(
        load_plugin_identifier="LegacySwitchLoader",
        scene_identifier="own_CON",
        project_name=context.project_name,
        representation_id=context.representation_id,
        label="own",
        namespace="ns",
        scene_data={"objectName": "own_CON"},
    )
    result = load_context.switch_containers(
        "LegacySwitchLoader", [(own_container, make_context())]
    )
    assert result.success
    assert LegacySwitchLoader.switched == ["own_CON"]

    legacy_icon = load_context.get_plugin("LegacySwitchLoader").icon
    assert legacy_icon == {
        "type": "awesome-font", "name": "fa.file", "color": "white"
    }


class OptionsPlugin(BatchLoadPlugin):
    """Batch plugin with an option."""

    def get_options(self, contexts):
        from ayon_core.lib.attribute_definitions import NumberDef

        return [NumberDef("count", default=1)]

    def load_batch(self, items):
        self.options = [item.options for item in items]
        return super().load_batch(items)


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
    assert plugin.options == [{"count": 4}] * 3


class OperationHost(FakeHost):
    def __init__(self, records=None):
        super().__init__(records)
        self.operations = []

    def load_operation(self, operation):
        import contextlib

        @contextlib.contextmanager
        def scope():
            self.operations.append(operation)
            yield
            self.operations.append("exit")

        return scope()


class SharedDataPlugin(SceneLoadPlugin):
    def load(self, item):
        data = self.load_context.operation_shared_data
        data["loads"] = data.get("loads", 0) + 1
        return super().load(item)

    def remove(self, container):
        data = self.load_context.operation_shared_data
        data.setdefault("removed", []).append(container.id)
        super().remove(container)


def test_operation_scope_wraps_nested_calls(load_context_factory):
    host = OperationHost()
    load_context = load_context_factory(
        [SharedDataPlugin, OtherScenePlugin], host=host
    )
    old = load_context.load_representations(
        "OtherScenePlugin", [make_context()]
    ).containers[0]
    assert host.operations == ["load", "exit"]

    # Switch loads, then removes through another plugin in the same scope
    result = load_context.switch_containers(
        "SharedDataPlugin", [(old, make_context())]
    )
    assert result.success, result.errors
    assert host.operations == ["load", "exit", "switch", "exit"]
    with pytest.raises(UnavailableSharedData):
        load_context.operation_shared_data


def test_default_options_are_filled(load_context_factory):
    load_context = load_context_factory([OptionsPlugin])
    plugin = load_context.get_plugin("OptionsPlugin")

    load_context.load_representations(
        "OptionsPlugin",
        [make_context(), LoadItem(make_context(), options={"count": 3})],
    )

    assert plugin.options == [{"count": 1}, {"count": 3}]


class ReplacingPlugin(SceneLoadPlugin):
    """Takes the place of the container it replaces."""

    def load(self, item):
        if item.replaces is not None:
            # The old container is still in the scene during the load
            other = self.load_context.get_plugin(
                item.replaces.load_plugin_identifier
            )
            assert item.replaces in other.scene
            self.replaced = item.replaces.id
        return super().load(item)


def test_switch_to_batch_only_plugin(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, BatchLoadPlugin])
    old = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]

    result = load_context.switch_containers(
        "BatchLoadPlugin", [(old, make_context())]
    )

    assert result.success, result.errors
    assert load_context.get_plugin("BatchLoadPlugin").batches == [1]
    assert load_context.get_plugin("SceneLoadPlugin").removed == [old.id]


def test_switch_load_knows_replaced_container(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, ReplacingPlugin])
    old = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]

    result = load_context.switch_containers(
        "ReplacingPlugin", [(old, make_context())]
    )

    assert result.success, result.errors
    assert load_context.get_plugin("ReplacingPlugin").replaced == old.id
    assert load_context.get_plugin("SceneLoadPlugin").removed == [old.id]


class RenamingPlugin(SceneLoadPlugin):
    """Update gives the container a new identity, e.g. renames its node."""

    def update(self, container, context):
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

    result = load_context.change_representations([(old, context)])

    assert result.success, result.errors
    renamed = result.containers[0]
    assert renamed.id != old.id
    assert load_context.get_container_by_id(old.id) is None
    assert load_context.get_container_by_id(renamed.id) is not None
    assert old.representation_id != context.representation_id


class FailingLoadPlugin(SceneLoadPlugin):
    def load(self, item):
        raise RuntimeError("load failed")


def test_switch_loads_before_removing(load_context_factory):
    load_context = load_context_factory([SceneLoadPlugin, FailingLoadPlugin])
    source = load_context.get_plugin("SceneLoadPlugin")
    old = load_context.load_representations(
        "SceneLoadPlugin", [make_context()]
    ).containers[0]

    # A failed load keeps the old container
    result = load_context.switch_containers(
        "FailingLoadPlugin", [(old, make_context())]
    )
    assert not result.success
    assert result.items[0].error == "load failed"
    assert source.removed == []
    assert load_context.get_container_by_id(old.id) is old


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


def test_record_scene_identifier_wins_over_object_name(
    load_context_factory
):
    first = make_record("SceneLoadPlugin", "Image Texture")
    second = make_record("SceneLoadPlugin", "Image Texture")
    first["scene_identifier"] = uuid.uuid4().hex
    second["scene_identifier"] = uuid.uuid4().hex
    load_context = load_context_factory(
        [SceneLoadPlugin], host=FakeHost([first, second])
    )

    containers = load_context.get_containers()

    assert set(containers) == {
        first["scene_identifier"], second["scene_identifier"]
    }


def test_records_without_valid_ids_warn(load_context_factory, caplog):
    bad_repre = make_record("SceneLoadPlugin", "bad_CON")
    bad_repre["representation"] = "not-an-id"
    no_name = make_record("SceneLoadPlugin")
    del no_name["objectName"]
    load_context = load_context_factory(
        [SceneLoadPlugin], host=FakeHost([bad_repre, no_name])
    )

    with caplog.at_level("WARNING"):
        containers = load_context.get_containers()

    assert len(containers) == 1
    assert "'bad_CON' is skipped" in caplog.text
    assert "has no 'objectName'" in caplog.text


def test_update_keeps_scene_data_in_sync(load_context_factory):
    record = make_record("SceneLoadPlugin")
    load_context = load_context_factory(
        [SceneLoadPlugin], host=FakeHost([record])
    )
    container = load_context.get_container_by_id(record["objectName"])
    context = make_context()

    load_context.change_representations([(container, context)])

    assert container.scene_data["representation"] == (
        context.representation_id
    )


class SceneNode:
    """Scene object in a host record that can't be copied."""

    def __deepcopy__(self, memo):
        raise TypeError("cannot pickle 'SwigPyObject' object")


def test_host_records_may_hold_scene_objects(load_context_factory):
    LegacyNoSwitchLoader.updated = []
    node = SceneNode()
    record = make_record("LegacyNoSwitchLoader")
    record["node"] = node
    load_context = load_context_factory(
        [], [LegacyNoSwitchLoader], host=FakeHost([record])
    )
    container = load_context.get_container_by_id(record["objectName"])

    assert container.scene_data["node"] is node
    result = load_context.change_representations(
        [(container, make_context())]
    )
    assert result.success, result.errors
    assert LegacyNoSwitchLoader.updated == [record["objectName"]]
