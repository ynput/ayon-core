"""Tests for workfile template builder placeholder API."""
import re

import pytest

from ayon_core.lib import attribute_definitions
from ayon_core.pipeline.workfile import workfile_template_builder as wtb


FOLDER_ENTITIES = [
    {"id": "f1", "path": "/assets/bob"},
    {"id": "f2", "path": "/assets/jim"},
]
PRODUCT_ENTITIES = [
    {"id": "p1", "name": "modelMain", "folderId": "f1"},
    {"id": "p2", "name": "modelProxy", "folderId": "f1"},
    {"id": "p3", "name": "modelMain", "folderId": "f2"},
]
VERSION_ENTITIES = {
    "p1": {"id": "v1", "version": 3, "productId": "p1"},
    "p2": {"id": "v2", "version": 1, "productId": "p2"},
    "p3": {"id": "v3", "version": 12, "productId": "p3"},
}
# Only one of the products has a hero version
HERO_VERSION_ENTITIES = {
    "p1": {"id": "hv1", "version": -3, "productId": "p1"},
}
REPRE_ENTITIES = [
    {"id": "r1", "name": "ma", "versionId": "v1"},
    {"id": "r2", "name": "abc", "versionId": "v1"},
    {"id": "r3", "name": "ma", "versionId": "v2"},
    {"id": "r4", "name": "usd", "versionId": "v3"},
    {"id": "r5", "name": "ma", "versionId": "hv1"},
]

LOAD_OPTIONS = {
    "builder_type": "all_folders",
    "folder_path": ".*",
    "product_name": "",
    "product_base_type": "model",
    "representation": "ma",
    "loader": "MyLoader",
    "order": 0,
}


class _BasePlugin(wtb.PlaceholderPlugin):
    """Minimal plugin implementation to test the shared API."""

    def create_placeholder(self, placeholder_data):
        pass

    def update_placeholder(self, placeholder_item, placeholder_data):
        pass

    def collect_placeholders(self):
        return []

    def populate_placeholder(self, placeholder):
        pass


class _LoadPlugin(_BasePlugin, wtb.PlaceholderLoadMixin):
    label = "Fake load"
    identifier = "fake.load"

    def get_placeholder_options(self, options=None):
        return self.get_load_plugin_options(options)


class _CreatePlugin(_BasePlugin, wtb.PlaceholderCreateMixin):
    label = "Fake create"
    identifier = "fake.create"

    def get_placeholder_options(self, options=None):
        return self.get_create_plugin_options(options)


class _Creator:
    label = "Fake creator"

    def get_product_name(
        self, project_name, folder_entity, task_entity, variant, host_name
    ):
        return "model{}".format(variant.capitalize())


class _Builder(wtb.AbstractTemplateBuilder):
    def get_placeholder_plugin_classes(self):
        return [_LoadPlugin, _CreatePlugin]

    def import_template(self, path):
        return True

    def get_loaders_by_name(self):
        return {"MyLoader": object()}

    def get_creators_by_name(self):
        return {"FakeCreator": _Creator()}

    @property
    def current_folder_entity(self):
        return {"id": "f1", "path": "/assets/bob"}

    @property
    def current_task_entity(self):
        return {"id": "t1", "name": "modeling"}


class _HostLoader:
    """Minimal loader stand-in for option ordering tests."""

    label = None
    hosts = None
    product_base_types = {"model"}
    product_types = {"model"}


def _make_host_loader(loader_name, label, hosts=None):
    return type(
        loader_name,
        (_HostLoader,),
        {"label": label, "hosts": hosts},
    )


class _HostLoadersBuilder(_Builder):
    def __init__(self, host_name, loaders):
        super().__init__(None)
        self._host_name = host_name
        self._test_loaders = loaders

    def get_loaders_by_name(self):
        return self._test_loaders


class _Placeholder:
    """Stand-in for 'PlaceholderItem', only 'data' is used by the query."""

    def __init__(self, data):
        self.data = data


@pytest.fixture
def load_plugin(monkeypatch):
    """Load placeholder plugin with mocked server queries."""

    def get_folders(project_name, folder_path_regex=None, fields=None):
        return list(FOLDER_ENTITIES)

    def get_products(project_name, folder_ids=None, fields=None, **kwargs):
        return [
            product_entity
            for product_entity in PRODUCT_ENTITIES
            if product_entity["folderId"] in folder_ids
        ]

    def get_last_versions(project_name, product_ids, fields=None):
        return {
            product_id: VERSION_ENTITIES[product_id]
            for product_id in product_ids
        }

    def get_representations(
        project_name,
        representation_names=None,
        version_ids=None,
        fields=None,
    ):
        return [
            repre_entity
            for repre_entity in REPRE_ENTITIES
            if repre_entity["versionId"] in version_ids
            and (
                representation_names is None
                or repre_entity["name"] in representation_names
            )
        ]

    def get_hero_versions(project_name, product_ids=None, fields=None):
        return [
            HERO_VERSION_ENTITIES[product_id]
            for product_id in product_ids
            if product_id in HERO_VERSION_ENTITIES
        ]

    monkeypatch.setattr(wtb.ayon_api, "get_hero_versions", get_hero_versions)
    monkeypatch.setattr(wtb, "get_folders", get_folders)
    monkeypatch.setattr(wtb, "get_products", get_products)
    monkeypatch.setattr(wtb, "get_last_versions", get_last_versions)
    monkeypatch.setattr(wtb, "get_representations", get_representations)
    monkeypatch.setattr(
        wtb.ayon_api, "get_server_version_tuple", lambda: (1, 14, 0)
    )
    return _LoadPlugin(_Builder(None))


class TestPlaceholderCapabilities:
    def test_defaults_are_not_reported_as_implemented(self):
        assert not _BasePlugin.is_method_implemented("delete_placeholder")
        assert not _BasePlugin.is_method_implemented("select_placeholder")

    def test_mixin_defaults_are_not_reported_as_implemented(self):
        """Mixins define no-op defaults that must not count as support."""
        assert not _LoadPlugin.is_method_implemented("delete_placeholder")
        assert not _CreatePlugin.is_method_implemented("delete_placeholder")

    def test_overrides_are_detected(self):
        class Implemented(_LoadPlugin):
            def delete_placeholder(self, placeholder_item):
                pass

            def select_placeholder(self, placeholder_item):
                pass

        assert Implemented.is_method_implemented("delete_placeholder")
        assert Implemented.is_method_implemented("select_placeholder")


class TestLoadPlaceholderQuery:
    def test_representations_are_filtered_by_options(self, load_plugin):
        repre_entities = load_plugin._get_representations(
            _Placeholder(dict(LOAD_OPTIONS))
        )
        assert sorted(
            repre_entity["id"] for repre_entity in repre_entities
        ) == ["r1", "r3"]

    def test_openpype_placeholder_is_skipped(self, load_plugin):
        placeholder = _Placeholder(dict(LOAD_OPTIONS, asset="bob"))
        assert load_plugin._get_representations(placeholder) == []

    def test_product_name_regex_is_applied(self, load_plugin):
        result = load_plugin._query_load_options(
            dict(LOAD_OPTIONS, product_name="modelP.*", representation="")
        )
        assert [
            product_entity["name"]
            for product_entity in result.product_entities_by_id.values()
        ] == ["modelProxy"]

    def test_context_folder_uses_current_folder(self, load_plugin):
        result = load_plugin._query_load_options(
            dict(LOAD_OPTIONS, builder_type="context_folder")
        )
        assert list(result.folder_entities_by_id) == ["f1"]

    def test_unknown_builder_type_matches_nothing(self, load_plugin):
        result = load_plugin._query_load_options(
            dict(LOAD_OPTIONS, builder_type="unknown")
        )
        assert result.representation_entities == []


class TestLoadPlaceholderVersion:
    def test_hero_option_loads_hero_versions(self, load_plugin):
        repre_entities = load_plugin._get_representations(
            _Placeholder(dict(LOAD_OPTIONS, version="hero"))
        )
        assert [repre["id"] for repre in repre_entities] == ["r5"]

    def test_hero_version_is_labeled_in_preview(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, version="hero")
        )
        assert [(item.label, item.detail) for item in preview.items] == [
            ("/assets/bob/modelMain", "HERO - ma"),
        ]

    def test_version_entities_override_is_used(self, load_plugin):
        """Host override of '_get_version_entities' drives the query."""
        calls = []

        def _get_version_entities(project_name, product_ids, placeholder):
            calls.append(placeholder.data["version"])
            # Override may not query fields used by the preview
            return [{"id": "v3"}]

        load_plugin._get_version_entities = _get_version_entities
        options = dict(LOAD_OPTIONS, version="latest", representation="")

        result = load_plugin._query_load_options(options)
        assert [
            repre["id"] for repre in result.representation_entities
        ] == ["r4"]
        assert calls == ["latest"]
        # Preview skips entries it can't describe instead of failing
        assert load_plugin.get_placeholder_preview(options).items == []


class TestLoadPlaceholderPreview:
    def test_preview_lists_matching_products(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(dict(LOAD_OPTIONS))

        assert not preview.is_error
        assert preview.title == "Would load 2 representations"
        assert [(item.label, item.detail) for item in preview.items] == [
            ("/assets/bob/modelMain", "v003 - ma"),
            ("/assets/bob/modelProxy", "v001 - ma"),
        ]

    def test_preview_all_folders_requires_a_folder_filter(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, folder_path="")
        )

        assert preview.items == []
        assert not preview.is_error
        assert "folder path filter" in preview.hint

    @pytest.mark.parametrize(
        "key, label",
        [("folder_path", "Folder path"), ("product_name", "Product name")],
    )
    def test_preview_reports_invalid_regex_filter(
        self, load_plugin, key, label
    ):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, **{key: "["})
        )

        assert preview.is_error
        assert label in preview.hint
        assert "[" in preview.hint

    def test_preview_without_product_base_type(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, product_base_type=None)
        )
        assert preview.items == []
        assert not preview.is_error
        assert "Product base type" in preview.hint

    def test_preview_reports_unknown_loader(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, loader="Missing")
        )
        assert preview.is_error
        assert "Missing" in preview.hint

    def test_preview_of_openpype_placeholder(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, asset="bob")
        )
        assert preview.is_error

    def test_legacy_family_key_is_used(self, load_plugin):
        options = dict(LOAD_OPTIONS)
        options.pop("product_base_type")
        options["family"] = "model"
        assert load_plugin.get_placeholder_preview(options).items


class TestLoadPlaceholderCompletions:
    def test_completions_ignore_filled_filters(self, load_plugin):
        completions = load_plugin.get_placeholder_completions(
            dict(
                LOAD_OPTIONS,
                representation="zzz",
                product_name="nothing-matches",
            )
        )
        assert completions["folder_path"] == ["/assets/bob", "/assets/jim"]
        assert completions["representation"] == ["abc", "ma", "usd"]
        assert completions["product_name"] == ["modelMain", "modelProxy"]

    def test_no_completions_without_product_base_type(self, load_plugin):
        completions = load_plugin.get_placeholder_completions(
            dict(LOAD_OPTIONS, product_base_type=None)
        )
        assert completions == {"folder_path": ["/assets/bob", "/assets/jim"]}

    def test_no_completions_for_unfiltered_all_folders(self, load_plugin):
        completions = load_plugin.get_load_placeholder_completions(
            dict(LOAD_OPTIONS, folder_path="")
        )
        assert completions == {"folder_path": ["/assets/bob", "/assets/jim"]}

    def test_folder_path_completions_follow_builder_type(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb,
            "get_folder_links",
            lambda *a, **kw: [{"entityId": "f2", "entityType": "folder"}],
        )
        monkeypatch.setattr(
            wtb,
            "get_folders",
            lambda project_name, folder_ids=None, **kw: [
                f
                for f in FOLDER_ENTITIES
                if folder_ids is None or f["id"] in folder_ids
            ],
        )

        ctx = load_plugin.get_placeholder_completions({
            "builder_type": "context_folder",
            "product_base_type": "model",
        })
        assert ctx["folder_path"] == ["/assets/bob"]

        linked = load_plugin.get_placeholder_completions({
            "builder_type": "linked_folders",
            "link_type": "generative",
            "product_base_type": "model",
        })
        assert linked["folder_path"] == ["/assets/jim"]

        partial = load_plugin.get_placeholder_completions({
            "builder_type": "all_folders",
            "folder_path": "/assets/j",
            "product_base_type": "model",
        })
        assert partial["folder_path"] == ["/assets/bob", "/assets/jim"]


class TestCreatePlaceholderPreview:
    def test_preview_shows_product_name(self):
        plugin = _CreatePlugin(_Builder(None))
        preview = plugin.get_placeholder_preview({
            "creator": "FakeCreator",
            "create_variant": "main",
            "active": True,
        })
        assert not preview.is_error
        assert preview.items[0].label == "/assets/bob/modelMain"
        assert "Fake creator" in preview.items[0].detail

    def test_preview_without_creator(self):
        plugin = _CreatePlugin(_Builder(None))
        preview = plugin.get_placeholder_preview({"creator": None})
        assert preview.items == []
        assert not preview.is_error

    def test_preview_with_unknown_creator(self):
        plugin = _CreatePlugin(_Builder(None))
        preview = plugin.get_placeholder_preview({"creator": "Missing"})
        assert preview.is_error
        assert "Missing" in preview.hint

    def test_create_plugin_has_no_completions(self):
        plugin = _CreatePlugin(_Builder(None))
        assert plugin.get_placeholder_completions({}) == {}


class TestPlaceholderPreviewSerialization:
    def test_round_trip(self):
        preview = wtb.PlaceholderPreview(
            title="Would load 1 representation",
            items=[wtb.PlaceholderPreviewItem("/assets/bob", "v001 - ma")],
            hint="hint",
            is_error=True,
            hidden_items_count=3,
        )
        assert wtb.PlaceholderPreview.from_data(preview.to_data()) == preview


class TestTextDefCompletions:
    def test_completions_survive_serialization(self):
        attr_def = attribute_definitions.TextDef(
            "representation", completions=["abc", "ma"]
        )
        restored = attribute_definitions.deserialize_attr_def(
            attr_def.serialize()
        )
        assert restored.completions == ["abc", "ma"]

    def test_completions_do_not_change_def_identity(self):
        """Completions are UI hints, they change while editing options."""
        assert attribute_definitions.TextDef(
            "key", completions=["a"]
        ).compare_to_def(
            attribute_definitions.TextDef("key", completions=["b"])
        )


class _ContextBuilder(wtb.AbstractTemplateBuilder):
    """Builder that resolves its context like a real one."""

    def get_placeholder_plugin_classes(self):
        return []

    def import_template(self, path):
        return True


class TestContextOverride:
    @pytest.fixture
    def builder(self, monkeypatch):
        monkeypatch.setenv("AYON_PROJECT_NAME", "demo")
        monkeypatch.setenv("AYON_FOLDER_PATH", "/assets/bob")
        monkeypatch.setenv("AYON_TASK_NAME", "modeling")
        return _ContextBuilder(None)

    def test_host_context_is_used_by_default(self, builder):
        assert builder.get_context_override() is None
        assert builder.current_folder_path == "/assets/bob"
        assert builder.current_task_name == "modeling"

    def test_override_replaces_folder_and_task(self, builder):
        builder.set_context_override("/shots/sh010", "animation")

        assert builder.get_context_override() == (
            "/shots/sh010", "animation"
        )
        assert builder.current_folder_path == "/shots/sh010"
        assert builder.current_task_name == "animation"
        assert builder.get_current_context() == {
            "project_name": "demo",
            "folder_path": "/shots/sh010",
            "task_name": "animation",
        }

    def test_override_resets_cached_entities(self, builder, monkeypatch):
        queried = []

        def get_folder_by_path(project_name, folder_path):
            queried.append(folder_path)
            return {"id": folder_path, "path": folder_path}

        monkeypatch.setattr(wtb, "get_folder_by_path", get_folder_by_path)

        assert builder.current_folder_entity["path"] == "/assets/bob"
        builder.set_context_override("/shots/sh010", "animation")
        assert builder.current_folder_entity["path"] == "/shots/sh010"
        assert queried == ["/assets/bob", "/shots/sh010"]

    def test_override_survives_refresh(self, builder):
        builder.set_context_override("/shots/sh010", "animation")
        builder.refresh()

        assert builder.current_folder_path == "/shots/sh010"

    def test_no_folder_restores_host_context(self, builder):
        builder.set_context_override("/shots/sh010", "animation")
        builder.set_context_override(None)

        assert builder.get_context_override() is None
        assert builder.current_folder_path == "/assets/bob"
        assert builder.current_task_name == "modeling"

    def test_taskless_override_skips_task_query(self, builder, monkeypatch):
        monkeypatch.setattr(
            wtb,
            "get_folder_by_path",
            lambda project_name, folder_path: {
                "id": "f1",
                "path": folder_path,
                "folderType": "Folder",
            },
        )
        queried_tasks = []

        def get_task_by_name(*args):
            queried_tasks.append(args)
            raise AssertionError("Task lookup must be skipped without a task.")

        monkeypatch.setattr(wtb, "get_task_by_name", get_task_by_name)
        builder.set_context_override("/shots/sh010", None)

        assert builder.current_task_entity is None
        assert builder.current_task_type is None
        assert queried_tasks == []

    def test_taskless_override_returns_empty_template_preset(
        self, builder, monkeypatch
    ):
        monkeypatch.setattr(
            wtb,
            "get_folder_by_path",
            lambda project_name, folder_path: {
                "id": "f1",
                "path": folder_path,
                "folderType": "Folder",
            },
        )
        monkeypatch.setattr(
            wtb,
            "get_task_by_name",
            lambda *args: (_ for _ in ()).throw(
                AssertionError("Task lookup must be skipped without a task.")
            ),
        )
        monkeypatch.setattr(builder, "_get_build_profiles", lambda: [])
        builder.set_context_override("/shots/sh010", None)

        assert builder.get_template_preset().path is None


class _StaticPlugin(wtb.PlaceholderPlugin):
    """Plugin collecting placeholders from a fixed scene."""

    label = "Static"
    identifier = "static"

    def collect_placeholders(self):
        return [
            wtb.PlaceholderItem(scene_identifier, {}, self)
            for scene_identifier in sorted(self.builder.scene_nodes)
        ]

    def create_placeholder(self, placeholder_data):
        raise NotImplementedError

    def update_placeholder(self, placeholder_item, placeholder_data):
        raise NotImplementedError

    def populate_placeholder(self, placeholder):
        pass


class _FailingPlugin(wtb.PlaceholderPlugin):
    """Plugin whose collection fails, like a broken integration."""

    label = "Failing"
    identifier = "failing"
    fail = True

    def collect_placeholders(self):
        if self.fail:
            raise RuntimeError("collect boom")
        return [wtb.PlaceholderItem("from_failing", {}, self)]

    def create_placeholder(self, placeholder_data):
        raise NotImplementedError

    def update_placeholder(self, placeholder_item, placeholder_data):
        raise NotImplementedError

    def populate_placeholder(self, placeholder):
        pass


class _IsolatingBuilder(wtb.AbstractTemplateBuilder):
    """Builder with one working and one failing placeholder plugin."""

    def __init__(self):
        super().__init__(None)
        self.scene_nodes = set()

    def get_placeholder_plugin_classes(self):
        return [_StaticPlugin, _FailingPlugin]

    def import_template(self, path):
        return True


class TestPlaceholderCollectionErrors:
    def test_one_failing_plugin_does_not_hide_the_others(self, monkeypatch):
        builder = _IsolatingBuilder()
        builder.scene_nodes.add("kept")

        placeholders = builder.get_placeholders()

        assert [
            placeholder.scene_identifier for placeholder in placeholders
        ] == ["kept"]
        errors = builder.get_placeholder_errors()
        assert len(errors) == 1
        assert "failing" in errors[0]

        monkeypatch.setattr(_FailingPlugin, "fail", False)
        placeholders = builder.get_placeholders()

        assert sorted(
            placeholder.scene_identifier for placeholder in placeholders
        ) == ["from_failing", "kept"]
        assert builder.get_placeholder_errors() == []


class TestLoaderOrdering:
    @staticmethod
    def _get_loader_items(host_name, loaders, monkeypatch):
        monkeypatch.setenv("AYON_PROJECT_NAME", "demo")
        monkeypatch.setattr(
            wtb.ayon_api, "get_link_types", lambda project_name: []
        )
        builder = _HostLoadersBuilder(host_name, loaders)
        plugin = _LoadPlugin(builder)
        attr_defs = plugin.get_placeholder_options({})
        loader_def = next(
            attr_def for attr_def in attr_defs if attr_def.key == "loader"
        )
        return loader_def.items

    @classmethod
    def _get_loader_labels(cls, host_name, loaders, monkeypatch):
        return [
            item["label"]
            for item in cls._get_loader_items(
                host_name, loaders, monkeypatch
            )
        ]

    def test_loader_value_stays_the_loader_name(self, monkeypatch):
        items = self._get_loader_items(
            "maya",
            {"alembic_loader": _make_host_loader(
                "alembic_loader", "Load Alembic"
            )},
            monkeypatch,
        )

        assert items == [
            {"value": "alembic_loader", "label": "Load Alembic"}
        ]

    def test_missing_label_falls_back_to_loader_name(self, monkeypatch):
        items = self._get_loader_items(
            "maya",
            {"fallback_loader": _make_host_loader(
                "fallback_loader", None
            )},
            monkeypatch,
        )

        assert items == [
            {"value": "fallback_loader", "label": "fallback_loader"}
        ]

    def test_host_loaders_are_sorted_first(self, monkeypatch):
        loaders = {
            "global": _make_host_loader(
                "global", "Global Loader", hosts=["nuke"]
            ),
            "host": _make_host_loader(
                "host", "Host Loader", hosts=["maya"]
            ),
            "local": _make_host_loader("local", "No Host Loader"),
        }

        labels = self._get_loader_labels("maya", loaders, monkeypatch)

        assert labels == [
            "Host Loader", "Global Loader", "No Host Loader"
        ]

    def test_loaders_stay_alphabetical_without_host_match(
        self, monkeypatch
    ):
        loaders = {
            "b": _make_host_loader("b", "Bravo", hosts=["nuke"]),
            "a": _make_host_loader("a", "Alpha", hosts=["maya"]),
            "c": _make_host_loader("c", "Charlie"),
        }

        labels = self._get_loader_labels("blender", loaders, monkeypatch)

        assert labels == ["Alpha", "Bravo", "Charlie"]


class TestLoadOptionsAvailability:
    def test_link_types_are_cached_per_project(self, monkeypatch):
        monkeypatch.setenv("AYON_PROJECT_NAME", "demo")
        builder = _Builder(None)
        calls = []

        def get_link_types(project_name):
            calls.append(project_name)
            return []

        monkeypatch.setattr(wtb.ayon_api, "get_link_types", get_link_types)

        assert builder.get_link_types() == []
        assert builder.get_link_types() == []
        assert calls == ["demo"]

        builder.refresh()
        builder.get_link_types()
        assert calls == ["demo", "demo"]

    def test_load_options_work_without_loaders(self, monkeypatch):
        monkeypatch.setenv("AYON_PROJECT_NAME", "demo")
        monkeypatch.setattr(
            wtb.ayon_api, "get_link_types", lambda project_name: []
        )

        class _EmptyLoaderBuilder(_Builder):
            def get_loaders_by_name(self):
                return {}

        plugin = _LoadPlugin(_EmptyLoaderBuilder(None))

        attr_defs = plugin.get_placeholder_options({})

        assert attr_defs
        assert any(
            attr_def.key == "product_base_type" for attr_def in attr_defs
        )


class _CachingPlugin(wtb.PlaceholderPlugin):
    """Plugin that caches its scene scan like the integrations do."""

    label = "Caching"
    identifier = "caching"

    def collect_placeholders(self):
        nodes = self.get_plugin_shared_populate_data("nodes")
        if nodes is None:
            nodes = set(self.builder.scene_nodes)
            self.set_plugin_shared_populate_data("nodes", nodes)
        return [
            wtb.PlaceholderItem(scene_identifier, {}, self)
            for scene_identifier in sorted(nodes)
        ]

    def create_placeholder(self, placeholder_data):
        raise NotImplementedError

    def update_placeholder(self, placeholder_item, placeholder_data):
        raise NotImplementedError

    def populate_placeholder(self, placeholder):
        self.builder.populated.append(placeholder.scene_identifier)

    def repopulate_placeholder(self, placeholder):
        self.builder.repopulated.append(placeholder.scene_identifier)


class _CachingBuilder(wtb.AbstractTemplateBuilder):
    def __init__(self):
        super().__init__(None)
        self.scene_nodes = set()
        self.populated = []
        self.repopulated = []

    def get_placeholder_plugin_classes(self):
        return [_CachingPlugin]

    def import_template(self, path):
        self.scene_nodes.update({"imported_1", "imported_2"})
        return True


class TestPopulateDataCache:
    def test_force_refresh_scans_scene_again(self):
        builder = _CachingBuilder()
        builder.scene_nodes = {"old"}
        builder.get_placeholders()

        builder.scene_nodes = {"new"}
        placeholders = builder.get_placeholders(force_refresh=True)

        assert [item.scene_identifier for item in placeholders] == ["new"]
        # The fresh scan replaced the cache instead of leaving it stale.
        assert builder.get_shared_populate_data("caching")["nodes"] == {
            "new"
        }

    def test_force_refresh_preserves_unrelated_shared_data(self):
        builder = _CachingBuilder()
        marker = object()
        builder.set_shared_populate_data("other", marker)

        builder.get_placeholders(force_refresh=True)

        assert builder.get_shared_populate_data("other") is marker

    def test_rebuild_template_forces_a_fresh_scene_scan(self):
        builder = _CachingBuilder()
        builder.scene_nodes = {"old"}
        builder.get_placeholders()

        builder.scene_nodes = {"new"}
        builder.rebuild_template()

        assert builder.repopulated == ["new"]

    def test_build_template_scans_after_import(self, tmp_path):
        template_path = tmp_path / "template.ma"
        template_path.write_text("")
        preset = wtb.TemplatePreset(
            path=str(template_path),
            keep_placeholder=True,
            profile={"path": str(template_path)},
        )
        builder = _CachingBuilder()
        # Warm the cache before the template import.
        builder.get_placeholders()

        builder.build_template(preset=preset)

        assert builder.populated == ["imported_1", "imported_2"]


class TestPlaceholderLabels:
    def test_base_plugin_strips_hierarchy_to_leaf_name(self):
        plugin = _BasePlugin(_Builder(None))
        item = wtb.PlaceholderItem(
            "|Assets|Chars|maya_set_context1", {}, plugin
        )

        assert plugin.get_placeholder_label(item) == "maya_set_context1"

    @pytest.mark.parametrize(
        "scene_id,data,expected",
        [
            (
                "|Assets|Chars|Context_rig_folder1",
                {"product_base_type": "rig", "representation": "ma"},
                "rig (ma)",
            ),
            (
                "|Assets|fake_load1",
                {
                    "product_base_type": "rig",
                    "product_name": "rigHero",
                    "representation": "ma",
                },
                "rig \u00b7 rigHero (ma)",
            ),
            (
                "PLACEHOLDER1",
                {
                    "product_base_type": "rig",
                    "product_name": ".*",
                    "representation": "ma",
                },
                "rig (ma)",
            ),
            (
                "Group1.PLACEHOLDER2",
                {"product_name": "rigHero", "representation": "ma"},
                "rigHero (ma)",
            ),
            (
                "fake_load.001",
                {"product_base_type": "camera"},
                "camera",
            ),
            (
                "|Assets|fake_load2",
                {},
                "fake_load2",
            ),
            (
                "|Assets|Chars|hero_char_rig",
                {"product_base_type": "rig", "representation": "ma"},
                "hero_char_rig",
            ),
        ],
    )
    def test_load_plugin_hybrid_label(self, scene_id, data, expected):
        plugin = _LoadPlugin(_Builder(None))
        item = wtb.PlaceholderItem(scene_id, data, plugin)

        assert plugin.get_placeholder_label(item) == expected

    def test_create_plugin_hybrid_label(self):
        plugin = _CreatePlugin(_Builder(None))
        auto_item = wtb.PlaceholderItem(
            "|Shots|fake_create1",
            {"creator": "FakeCreator", "create_variant": "Main"},
            plugin,
        )
        custom_item = wtb.PlaceholderItem(
            "|Shots|hero_anim_create",
            {"creator": "FakeCreator", "create_variant": "Main"},
            plugin,
        )

        assert plugin.get_placeholder_label(auto_item) == (
            "Fake creator \u00b7 Main"
        )
        assert plugin.get_placeholder_label(custom_item) == (
            "hero_anim_create"
        )


class TestRepresentationAndLoaderFiltering:
    @staticmethod
    def _make_loader(
        name,
        label,
        extensions,
        product_base_types=None,
        representations=None,
    ):
        attrs = {
            "label": label,
            "hosts": ["maya"],
            "product_base_types": product_base_types or {"model"},
            "product_types": product_base_types or {"model"},
            "extensions": extensions,
        }
        if representations is not None:
            attrs["representations"] = representations
        return type(name, (_HostLoader,), attrs)

    @classmethod
    def _set_loaders(cls, load_plugin, monkeypatch, loader_exts):
        loaders = {
            name: cls._make_loader(name, name, exts)
            for name, exts in loader_exts.items()
        }
        monkeypatch.setattr(
            load_plugin.builder, "get_loaders_by_name", lambda: loaders
        )

    @staticmethod
    def _patch_folders(monkeypatch):
        def fake_get_folders(
            project_name,
            folder_path_regex=None,
            folder_ids=None,
            fields=None,
        ):
            return [
                f
                for f in FOLDER_ENTITIES
                if (folder_ids is None or f["id"] in folder_ids)
                and (
                    not folder_path_regex
                    or re.search(folder_path_regex, f["path"])
                )
            ]

        monkeypatch.setattr(wtb, "get_folders", fake_get_folders)

    @staticmethod
    def _get_repre_def(load_plugin, options):
        return next(
            d
            for d in load_plugin.get_placeholder_options(options)
            if d.key == "representation"
        )

    def test_representation_is_enum_synced_with_context_folder(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb.ayon_api, "get_link_types", lambda project_name: []
        )
        self._set_loaders(load_plugin, monkeypatch, {"any_loader": {"*"}})
        repre_def = self._get_repre_def(
            load_plugin,
            {"builder_type": "context_folder", "product_base_type": "model"},
        )

        assert isinstance(repre_def, attribute_definitions.EnumDef)
        assert repre_def.items == [
            {"label": "<Any>", "value": ""},
            {"label": "abc", "value": "abc"},
            {"label": "ma", "value": "ma"},
        ]

    def test_representation_enum_shows_extension_when_name_differs(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb,
            "get_representations",
            lambda *a, **kw: [
                {
                    "id": "r10",
                    "name": "beauty",
                    "versionId": "v1",
                    "context": {"ext": "exr"},
                },
                {
                    "id": "r11",
                    "name": "abc",
                    "versionId": "v1",
                    "context": {"ext": "abc"},
                },
            ],
        )
        self._set_loaders(
            load_plugin,
            monkeypatch,
            {
                "exr_loader": {"exr"},
                "abc_loader": {"abc"},
                "any_loader": {"*"},
            },
        )

        enum_items = load_plugin.get_placeholder_enum_items({
            "builder_type": "context_folder",
            "product_base_type": "model",
            "representation": "beauty",
        })

        assert enum_items["representation"] == [
            {"label": "<Any>", "value": ""},
            {"label": "abc", "value": "abc"},
            {"label": "beauty (exr)", "value": "beauty"},
        ]
        assert sorted(i["value"] for i in enum_items["loader"]) == [
            "any_loader",
            "exr_loader",
        ]

    def test_loader_enum_preserves_saved_repre_and_handles_no_match(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(wtb, "get_products", lambda *a, **kw: [])
        self._set_loaders(load_plugin, monkeypatch, {"ma_loader": {"ma"}})

        enum_items = load_plugin.get_placeholder_enum_items({
            "builder_type": "context_folder",
            "product_base_type": "model",
            "representation": "usd",
        })

        assert enum_items["representation"] == [
            {"label": "<Any>", "value": ""},
            {"label": "usd", "value": "usd"},
        ]
        assert enum_items["loader"] == [
            {"label": "<No loaders>", "value": None}
        ]

    def test_linked_folders_syncs_representation_and_filters_loaders(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb.ayon_api,
            "get_link_types",
            lambda project_name: [
                {
                    "name": "Generative",
                    "linkType": "generative",
                    "inputType": "folder",
                    "outputType": "folder",
                }
            ],
        )
        monkeypatch.setattr(
            wtb,
            "get_folder_links",
            lambda project_name, folder_id, link_types=None, **kw: (
                [{"entityId": "f2", "entityType": "folder"}]
                if link_types == ["generative"]
                else []
            ),
        )
        self._patch_folders(monkeypatch)
        self._set_loaders(
            load_plugin,
            monkeypatch,
            {"usd_loader": {"usd"}, "ma_loader": {"ma"}},
        )

        repre_def = self._get_repre_def(
            load_plugin,
            {"builder_type": "linked_folders", "product_base_type": "model"},
        )
        expected_repres = [
            {"label": "<Any>", "value": ""},
            {"label": "usd", "value": "usd"},
        ]
        assert repre_def.items == expected_repres

        enum_items = load_plugin.get_placeholder_enum_items({
            "builder_type": "linked_folders",
            "link_type": "generative",
            "product_base_type": "model",
            "representation": "usd",
        })
        assert enum_items["representation"] == expected_repres
        assert [i["value"] for i in enum_items["loader"]] == ["usd_loader"]

    def test_linked_folders_returns_empty_when_no_links(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(wtb, "get_folder_links", lambda *a, **kw: [])
        get_folders_called = []
        monkeypatch.setattr(
            wtb,
            "get_folders",
            lambda *a, **kw: get_folders_called.append(1) or [],
        )
        self._set_loaders(load_plugin, monkeypatch, {"ma_loader": {"ma"}})

        enum_items = load_plugin.get_placeholder_enum_items({
            "builder_type": "linked_folders",
            "link_type": "generative",
            "product_base_type": "model",
        })
        assert get_folders_called == []
        assert enum_items["representation"] == [
            {"label": "<Any>", "value": ""}
        ]

    def test_all_folders_syncs_without_and_with_folder_path(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb.ayon_api, "get_link_types", lambda project_name: []
        )
        self._patch_folders(monkeypatch)
        self._set_loaders(
            load_plugin,
            monkeypatch,
            {
                "usd_loader": {"usd"},
                "abc_loader": {"abc"},
                "ma_loader": {"ma"},
            },
        )

        repre_def = self._get_repre_def(
            load_plugin,
            {
                "builder_type": "all_folders",
                "product_base_type": "model",
                "folder_path": "",
            },
        )
        assert repre_def.items == [
            {"label": "<Any>", "value": ""},
            {"label": "abc", "value": "abc"},
            {"label": "ma", "value": "ma"},
            {"label": "usd", "value": "usd"},
        ]

        unfiltered = load_plugin.get_placeholder_enum_items({
            "builder_type": "all_folders",
            "product_base_type": "model",
            "folder_path": "",
            "representation": "usd",
        })
        assert [i["value"] for i in unfiltered["loader"]] == ["usd_loader"]

        filtered = load_plugin.get_placeholder_enum_items({
            "builder_type": "all_folders",
            "product_base_type": "model",
            "folder_path": "/assets/jim",
            "representation": "usd",
        })
        assert filtered["representation"] == [
            {"label": "<Any>", "value": ""},
            {"label": "usd", "value": "usd"},
        ]
        assert [i["value"] for i in filtered["loader"]] == ["usd_loader"]


class TestLoadPlaceholderPresets:
    def test_discovers_presets_for_current_folder(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb,
            "get_products",
            lambda project_name, folder_ids=None, **kw: [
                {
                    "id": "p1",
                    "name": "modelMain",
                    "folderId": "f1",
                    "productBaseType": "model",
                },
                {
                    "id": "p2",
                    "name": "modelProxy",
                    "folderId": "f1",
                    "productBaseType": "model",
                },
                {
                    "id": "p3",
                    "name": "rigMain",
                    "folderId": "f1",
                    "productBaseType": "rig",
                },
            ],
        )
        loaders = {
            "AbcLoader": TestRepresentationAndLoaderFiltering._make_loader(
                "AbcLoader", "Alembic Loader", {"abc"}, {"model"}
            ),
            "MaLoader": TestRepresentationAndLoaderFiltering._make_loader(
                "MaLoader", "Maya Loader", {"ma"}, {"model", "rig"}
            ),
        }
        monkeypatch.setattr(
            load_plugin.builder, "get_loaders_by_name", lambda: loaders
        )

        presets = load_plugin.get_placeholder_presets()
        assert [(p.label, p.data["loader"]) for p in presets] == [
            ("model (abc)", "AbcLoader"),
            ("model (ma)", "MaLoader"),
        ]
        assert presets[0].description == "Alembic Loader \u00b7 1 product"
        assert presets[1].description == "Maya Loader \u00b7 2 products"
        assert presets[0].data["builder_type"] == "context_folder"
        assert presets[0].data["product_base_type"] == "model"
        assert presets[0].data["representation"] == "abc"

    def test_returns_empty_without_folder_or_products(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb, "get_products", lambda project_name, **kw: []
        )
        assert load_plugin.get_placeholder_presets() == []

        monkeypatch.setattr(
            type(load_plugin.builder),
            "current_folder_entity",
            property(lambda self: None),
        )
        assert load_plugin.get_placeholder_presets() == []

    def test_create_plugin_has_no_presets(self):
        plugin = _CreatePlugin(_Builder(None))
        assert plugin.get_placeholder_presets() == []

    def test_presets_cache_reuses_scan_and_clears_on_context_change(
        self, load_plugin, monkeypatch
    ):
        repre_calls = []
        product_calls = []

        def fake_get_products(project_name, folder_ids=None, **kw):
            product_calls.append(folder_ids)
            return [
                {
                    "id": "p1",
                    "name": "modelMain",
                    "folderId": "f1",
                    "productBaseType": "model",
                }
            ]

        def fake_get_repres(
            project_name,
            representation_names=None,
            version_ids=None,
            fields=None,
        ):
            repre_calls.append(fields)
            return [
                {
                    "id": "r1",
                    "name": "abc",
                    "versionId": "v1",
                    "context": {"ext": "abc"},
                }
            ]

        monkeypatch.setattr(wtb, "get_products", fake_get_products)
        monkeypatch.setattr(wtb, "get_representations", fake_get_repres)
        monkeypatch.setattr(
            wtb,
            "get_folder_by_path",
            lambda project, path: {"id": "f2", "path": path},
        )
        loaders = {
            "AbcLoader": TestRepresentationAndLoaderFiltering._make_loader(
                "AbcLoader", "Alembic Loader", {"abc"}, {"model"}
            ),
        }
        monkeypatch.setattr(
            load_plugin.builder, "get_loaders_by_name", lambda: loaders
        )

        first = load_plugin.get_placeholder_presets()
        second = load_plugin.get_placeholder_presets()
        assert first == second
        assert len(product_calls) == 1
        assert repre_calls == [wtb._LOAD_PREVIEW_REPRE_FIELDS]

        load_plugin.builder.set_context_override("/assets/jim", "modeling")
        load_plugin.get_placeholder_presets()
        assert len(product_calls) == 2

    def test_dynamic_data_runs_single_query(self, load_plugin, monkeypatch):
        query_calls = []
        orig_query = load_plugin._query_load_options

        def tracked_query(*args, **kwargs):
            query_calls.append(kwargs)
            return orig_query(*args, **kwargs)

        monkeypatch.setattr(load_plugin, "_query_load_options", tracked_query)
        loaders = {
            "MaLoader": TestRepresentationAndLoaderFiltering._make_loader(
                "MaLoader", "Ma Loader", {"ma"}, {"model"}
            ),
        }
        monkeypatch.setattr(
            load_plugin.builder, "get_loaders_by_name", lambda: loaders
        )

        completions, enum_items, preview = (
            load_plugin.get_load_placeholder_dynamic_data({
                "builder_type": "context_folder",
                "product_base_type": "model",
                "representation": "ma",
                "product_name": "modelP.*",
                "loader": "MaLoader",
            })
        )

        assert len(query_calls) == 1
        assert query_calls[0]["representation_fields"] == (
            wtb._LOAD_PREVIEW_REPRE_FIELDS
        )
        assert completions["representation"] == ["abc", "ma"]
        assert enum_items["loader"] == [
            {"value": "MaLoader", "label": "Ma Loader"}
        ]
        assert len(preview.items) == 1
        assert preview.items[0].label == "/assets/bob/modelProxy"
