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
    label = None
    hosts = None
    product_base_types = {"model"}
    product_types = {"model"}


def _make_host_loader(loader_name, label, hosts=None):
    return type(
        loader_name, (_HostLoader,), {"label": label, "hosts": hosts}
    )


class _HostLoadersBuilder(_Builder):
    def __init__(self, host_name, loaders):
        super().__init__(None)
        self._host_name = host_name
        self._test_loaders = loaders

    def get_loaders_by_name(self):
        return self._test_loaders


class _Placeholder:
    def __init__(self, data):
        self.data = data


@pytest.fixture
def load_plugin(monkeypatch):
    def get_folders(project_name, folder_path_regex=None, fields=None):
        return list(FOLDER_ENTITIES)

    def get_products(project_name, folder_ids=None, fields=None, **kwargs):
        return [
            p for p in PRODUCT_ENTITIES if p["folderId"] in folder_ids
        ]

    def get_last_versions(project_name, product_ids, fields=None):
        return {pid: VERSION_ENTITIES[pid] for pid in product_ids}

    def get_representations(
        project_name,
        representation_names=None,
        version_ids=None,
        fields=None,
    ):
        return [
            r for r in REPRE_ENTITIES
            if r["versionId"] in version_ids
            and (
                representation_names is None
                or r["name"] in representation_names
            )
        ]

    def get_hero_versions(project_name, product_ids=None, fields=None):
        return [
            HERO_VERSION_ENTITIES[pid]
            for pid in product_ids
            if pid in HERO_VERSION_ENTITIES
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
    def test_defaults_and_overrides_detection(self):
        assert not _BasePlugin.is_method_implemented("delete_placeholder")
        assert not _LoadPlugin.is_method_implemented("delete_placeholder")
        assert not _CreatePlugin.is_method_implemented("delete_placeholder")

        class Implemented(_LoadPlugin):
            def delete_placeholder(self, placeholder_item):
                pass

            def select_placeholder(self, placeholder_item):
                pass

        assert Implemented.is_method_implemented("delete_placeholder")
        assert Implemented.is_method_implemented("select_placeholder")


class TestLoadQueryAndVersions:
    def test_query_filters_and_openpype_skip(self, load_plugin):
        repres = load_plugin._get_representations(
            _Placeholder(dict(LOAD_OPTIONS))
        )
        assert sorted(r["id"] for r in repres) == ["r1", "r3"]

        by_name = load_plugin._query_load_options(
            dict(LOAD_OPTIONS, product_name="modelP.*", representation="")
        )
        assert [
            p["name"] for p in by_name.product_entities_by_id.values()
        ] == ["modelProxy"]

        ctx = load_plugin._query_load_options(
            dict(LOAD_OPTIONS, builder_type="context_folder")
        )
        assert list(ctx.folder_entities_by_id) == ["f1"]

        assert load_plugin._get_representations(
            _Placeholder(dict(LOAD_OPTIONS, asset="bob"))
        ) == []
        assert load_plugin._query_load_options(
            dict(LOAD_OPTIONS, builder_type="unknown")
        ).representation_entities == []

    def test_hero_and_version_entities_override(self, load_plugin):
        repres = load_plugin._get_representations(
            _Placeholder(dict(LOAD_OPTIONS, version="hero"))
        )
        assert [r["id"] for r in repres] == ["r5"]

        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, version="hero")
        )
        assert [(i.label, i.detail) for i in preview.items] == [
            ("/assets/bob/modelMain", "HERO - ma")
        ]

        calls = []

        def _get_version_entities(project_name, product_ids, placeholder):
            calls.append(placeholder.data["version"])
            return [{"id": "v3"}]

        load_plugin._get_version_entities = _get_version_entities
        options = dict(LOAD_OPTIONS, version="latest", representation="")
        res = load_plugin._query_load_options(options)
        assert [r["id"] for r in res.representation_entities] == ["r4"]
        assert calls == ["latest"]
        assert load_plugin.get_placeholder_preview(options).items == []


class TestPlaceholderPreviewsAndCompletions:
    def test_load_preview_and_legacy_family(self, load_plugin):
        preview = load_plugin.get_placeholder_preview(dict(LOAD_OPTIONS))
        assert not preview.is_error
        assert preview.title == "Would load 2 representations"
        assert [(i.label, i.detail) for i in preview.items] == [
            ("/assets/bob/modelMain", "v003 - ma"),
            ("/assets/bob/modelProxy", "v001 - ma"),
        ]

        legacy = dict(LOAD_OPTIONS, family="model")
        legacy.pop("product_base_type")
        assert load_plugin.get_placeholder_preview(legacy).items

    @pytest.mark.parametrize(
        "key, label",
        [("folder_path", "Folder path"), ("product_name", "Product name")],
    )
    def test_preview_reports_invalid_regex(self, load_plugin, key, label):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, **{key: "["})
        )
        assert preview.is_error and label in preview.hint

    @pytest.mark.parametrize(
        "overrides, expected_hint, is_error, expect_empty",
        [
            ({"folder_path": ""}, "folder path filter", False, True),
            ({"product_base_type": None}, "Product base type", False, True),
            ({"loader": "Missing"}, "Missing", True, False),
            ({"asset": "bob"}, "OpenPype", True, True),
        ],
    )
    def test_preview_hints_and_errors(
        self, load_plugin, overrides, expected_hint, is_error, expect_empty
    ):
        preview = load_plugin.get_placeholder_preview(
            dict(LOAD_OPTIONS, **overrides)
        )
        if expect_empty:
            assert preview.items == []
        assert preview.is_error is is_error
        assert expected_hint in (preview.hint or "")

    def test_completions(self, load_plugin, monkeypatch):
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

        assert load_plugin.get_placeholder_completions(
            dict(LOAD_OPTIONS, product_base_type=None)
        ) == {"folder_path": ["/assets/bob", "/assets/jim"]}

        monkeypatch.setattr(
            wtb,
            "get_folder_links",
            lambda *a, **kw: [{"entityId": "f2", "entityType": "folder"}],
        )
        monkeypatch.setattr(
            wtb,
            "get_folders",
            lambda project_name, folder_ids=None, **kw: [
                f for f in FOLDER_ENTITIES
                if folder_ids is None or f["id"] in folder_ids
            ],
        )
        linked = load_plugin.get_placeholder_completions({
            "builder_type": "linked_folders",
            "product_base_type": None,
        })
        assert linked == {"folder_path": ["/assets/jim"]}

    def test_create_preview_and_serialization(self):
        plugin = _CreatePlugin(_Builder(None))
        preview = plugin.get_placeholder_preview({
            "creator": "FakeCreator",
            "create_variant": "main",
            "active": True,
        })
        assert preview.items[0].label == "/assets/bob/modelMain"
        assert plugin.get_placeholder_preview({"creator": None}).items == []
        assert plugin.get_placeholder_preview({"creator": "Missing"}).is_error
        assert plugin.get_placeholder_completions({}) == {}

        rt = wtb.PlaceholderPreview(
            title="Would load 1",
            items=[wtb.PlaceholderPreviewItem("/assets/bob", "v001 - ma")],
            hint="hint",
            is_error=True,
            hidden_items_count=3,
        )
        assert wtb.PlaceholderPreview.from_data(rt.to_data()) == rt

        attr_def = attribute_definitions.TextDef("repre", completions=["ma"])
        restored = attribute_definitions.deserialize_attr_def(
            attr_def.serialize()
        )
        assert restored.completions == ["ma"]
        assert attr_def.compare_to_def(
            attribute_definitions.TextDef("repre", completions=["abc"])
        )


class _ContextBuilder(wtb.AbstractTemplateBuilder):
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

    def test_override_replaces_resets_cache_and_clears(
        self, builder, monkeypatch
    ):
        queried = []
        monkeypatch.setattr(
            wtb,
            "get_folder_by_path",
            lambda _p, p: queried.append(p) or {"id": p, "path": p},
        )
        assert builder.current_folder_entity["path"] == "/assets/bob"

        builder.set_context_override("/shots/sh010", "animation")
        assert builder.current_folder_entity["path"] == "/shots/sh010"
        assert queried == ["/assets/bob", "/shots/sh010"]
        builder.refresh()
        assert builder.current_folder_path == "/shots/sh010"

        builder.set_context_override(None)
        assert builder.get_context_override() is None
        assert builder.current_folder_path == "/assets/bob"

    def test_taskless_override_skips_task_lookup(self, builder, monkeypatch):
        monkeypatch.setattr(
            wtb,
            "get_folder_by_path",
            lambda _p, p: {"id": "f1", "path": p, "folderType": "Folder"},
        )
        monkeypatch.setattr(
            wtb,
            "get_task_by_name",
            lambda *a: (_ for _ in ()).throw(
                AssertionError("Task lookup must be skipped")
            ),
        )
        monkeypatch.setattr(builder, "_get_build_profiles", lambda: [])
        builder.set_context_override("/shots/sh010", None)

        assert builder.current_task_entity is None
        assert builder.get_template_preset().path is None


class _StaticPlugin(wtb.PlaceholderPlugin):
    label = "Static"
    identifier = "static"

    def collect_placeholders(self):
        return [
            wtb.PlaceholderItem(nid, {}, self)
            for nid in sorted(self.builder.scene_nodes)
        ]

    def create_placeholder(self, data):
        raise NotImplementedError

    def update_placeholder(self, item, data):
        raise NotImplementedError

    def populate_placeholder(self, placeholder):
        pass


class _FailingPlugin(_StaticPlugin):
    label = "Failing"
    identifier = "failing"
    fail = True

    def collect_placeholders(self):
        if self.fail:
            raise RuntimeError("collect boom")
        return [wtb.PlaceholderItem("from_failing", {}, self)]


class _IsolatingBuilder(wtb.AbstractTemplateBuilder):
    def __init__(self):
        super().__init__(None)
        self.scene_nodes = set()

    def get_placeholder_plugin_classes(self):
        return [_StaticPlugin, _FailingPlugin]

    def import_template(self, path):
        return True


class TestCollectionErrorsAndCaching:
    def test_one_failing_plugin_does_not_hide_others(self, monkeypatch):
        builder = _IsolatingBuilder()
        builder.scene_nodes.add("kept")

        assert [p.scene_identifier for p in builder.get_placeholders()] == [
            "kept"
        ]
        assert "failing" in builder.get_placeholder_errors()[0]

        monkeypatch.setattr(_FailingPlugin, "fail", False)
        assert sorted(
            p.scene_identifier for p in builder.get_placeholders()
        ) == ["from_failing", "kept"]
        assert builder.get_placeholder_errors() == []

    def test_loader_ordering_and_link_types_cache(self, monkeypatch):
        monkeypatch.setenv("AYON_PROJECT_NAME", "demo")
        calls = []

        def get_link_types(project_name):
            calls.append(project_name)
            return []

        monkeypatch.setattr(wtb.ayon_api, "get_link_types", get_link_types)

        loaders = {
            "global": _make_host_loader("global", "Global", hosts=["nuke"]),
            "host": _make_host_loader("host", "Host", hosts=["maya"]),
            "local": _make_host_loader("local", None),
        }
        plugin = _LoadPlugin(_HostLoadersBuilder("maya", loaders))
        loader_def = next(
            d for d in plugin.get_placeholder_options({}) if d.key == "loader"
        )
        assert loader_def.items == [
            {"value": "host", "label": "Host"},
            {"value": "global", "label": "Global"},
            {"value": "local", "label": "local"},
        ]

        assert plugin.builder.get_link_types() == []
        assert calls == ["demo"]
        plugin.builder.refresh()
        plugin.builder.get_link_types()
        assert calls == ["demo", "demo"]


class _CachingPlugin(wtb.PlaceholderPlugin):
    label = "Caching"
    identifier = "caching"

    def collect_placeholders(self):
        nodes = self.get_plugin_shared_populate_data("nodes")
        if nodes is None:
            nodes = set(self.builder.scene_nodes)
            self.set_plugin_shared_populate_data("nodes", nodes)
        return [
            wtb.PlaceholderItem(nid, {}, self) for nid in sorted(nodes)
        ]

    def create_placeholder(self, data):
        raise NotImplementedError

    def update_placeholder(self, item, data):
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
    def test_refresh_rebuild_and_build_invalidate_cache(self, tmp_path):
        builder = _CachingBuilder()
        marker = object()
        builder.set_shared_populate_data("other", marker)
        builder.scene_nodes = {"old"}
        builder.get_placeholders()

        builder.scene_nodes = {"new"}
        assert [
            p.scene_identifier
            for p in builder.get_placeholders(force_refresh=True)
        ] == ["new"]
        assert builder.get_shared_populate_data("other") is marker

        builder.rebuild_template()
        assert builder.repopulated == ["new"]

        builder.scene_nodes.clear()
        tpl = tmp_path / "template.ma"
        tpl.write_text("")
        builder.build_template(
            preset=wtb.TemplatePreset(
                path=str(tpl),
                keep_placeholder=True,
                profile={"path": str(tpl)},
            )
        )
        assert builder.populated == ["imported_1", "imported_2"]


class TestPlaceholderLabels:
    def test_base_and_create_labels(self):
        base = _BasePlugin(_Builder(None))
        assert base.get_placeholder_label(
            wtb.PlaceholderItem("|Assets|Chars|maya_set_context1", {}, base)
        ) == "maya_set_context1"

        create = _CreatePlugin(_Builder(None))
        assert create.get_placeholder_label(
            wtb.PlaceholderItem(
                "|Shots|fake_create1",
                {"creator": "FakeCreator", "create_variant": "Main"},
                create,
            )
        ) == "Fake creator \u00b7 Main"
        assert create.get_placeholder_label(
            wtb.PlaceholderItem(
                "|Shots|hero_anim_create",
                {"creator": "FakeCreator", "create_variant": "Main"},
                create,
            )
        ) == "hero_anim_create"

    @pytest.mark.parametrize(
        "scene_id, data, expected",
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
            ("fake_load.001", {"product_base_type": "camera"}, "camera"),
            ("|Assets|fake_load2", {}, "fake_load2"),
            (
                "|Assets|Chars|hero_char_rig",
                {"product_base_type": "rig", "representation": "ma"},
                "hero_char_rig",
            ),
        ],
    )
    def test_load_plugin_hybrid_label(self, scene_id, data, expected):
        plugin = _LoadPlugin(_Builder(None))
        assert plugin.get_placeholder_label(
            wtb.PlaceholderItem(scene_id, data, plugin)
        ) == expected


class TestRepresentationAndLoaderFiltering:
    @staticmethod
    def _make_loader(
        name, label, extensions, product_base_types=None
    ):
        types = product_base_types or {"model"}
        return type(
            name,
            (_HostLoader,),
            {
                "label": label,
                "hosts": ["maya"],
                "product_base_types": types,
                "product_types": types,
                "extensions": extensions,
            },
        )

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
        monkeypatch.setattr(
            wtb,
            "get_folders",
            lambda _p, folder_path_regex=None, folder_ids=None, fields=None: [
                f for f in FOLDER_ENTITIES
                if (folder_ids is None or f["id"] in folder_ids)
                and (
                    not folder_path_regex
                    or re.search(folder_path_regex, f["path"])
                )
            ],
        )

    def test_context_folder_repre_enum_and_ext_filtering(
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
            {"exr_loader": {"exr"}, "abc_loader": {"abc"}, "any": {"*"}},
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
            "any", "exr_loader"
        ]

        monkeypatch.setattr(wtb, "get_products", lambda *a, **kw: [])
        self._set_loaders(load_plugin, monkeypatch, {"ma_loader": {"ma"}})
        no_match = load_plugin.get_placeholder_enum_items({
            "builder_type": "context_folder",
            "product_base_type": "model",
            "representation": "usd",
        })
        assert no_match["representation"] == [
            {"label": "<Any>", "value": ""}, {"label": "usd", "value": "usd"}
        ]
        assert no_match["loader"] == [{"label": "<No loaders>", "value": None}]

    def test_reset_invalid_representation_on_base_type_change(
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
            ],
        )
        self._set_loaders(
            load_plugin,
            monkeypatch,
            {"exr_loader": {"exr"}, "abc_loader": {"abc"}},
        )

        # Previous representation ("abc") does not exist -> drops stale
        # entry and falls back to <Any> ("") for loader filtering.
        switched = load_plugin.get_placeholder_enum_items(
            {
                "builder_type": "context_folder",
                "product_base_type": "render",
                "representation": "abc",
            },
            reset_invalid_representation=True,
        )
        assert switched["representation"] == [
            {"label": "<Any>", "value": ""},
            {"label": "beauty (exr)", "value": "beauty"},
        ]
        assert sorted(i["value"] for i in switched["loader"]) == [
            "abc_loader",
            "exr_loader",
        ]

        # Valid representation ("beauty") is kept.
        kept = load_plugin.get_placeholder_enum_items(
            {
                "builder_type": "context_folder",
                "product_base_type": "render",
                "representation": "beauty",
            },
            reset_invalid_representation=True,
        )
        assert [i["value"] for i in kept["loader"]] == ["exr_loader"]

        # No representations at all -> loader filtering falls back to <Any>.
        monkeypatch.setattr(wtb, "get_products", lambda *a, **kw: [])
        empty = load_plugin.get_placeholder_enum_items(
            {
                "builder_type": "context_folder",
                "product_base_type": "other",
                "representation": "abc",
            },
            reset_invalid_representation=True,
        )
        assert empty["representation"] == [{"label": "<Any>", "value": ""}]
        assert sorted(i["value"] for i in empty["loader"]) == [
            "abc_loader",
            "exr_loader",
        ]

    def test_linked_and_all_folders_filtering(self, load_plugin, monkeypatch):
        monkeypatch.setattr(
            wtb.ayon_api,
            "get_link_types",
            lambda _p: [{
                "name": "Generative",
                "linkType": "generative",
                "inputType": "folder",
                "outputType": "folder",
            }],
        )
        monkeypatch.setattr(
            wtb,
            "get_folder_links",
            lambda _p, _fid, link_types=None, **kw: (
                [{"entityId": "f2", "entityType": "folder"}]
                if link_types == ["generative"]
                else []
            ),
        )
        self._patch_folders(monkeypatch)
        self._set_loaders(
            load_plugin,
            monkeypatch,
            {"usd_loader": {"usd"}, "abc_loader": {"abc"}, "ma": {"ma"}},
        )

        linked = load_plugin.get_placeholder_enum_items({
            "builder_type": "linked_folders",
            "link_type": "generative",
            "product_base_type": "model",
            "representation": "usd",
        })
        assert linked["representation"] == [
            {"label": "<Any>", "value": ""}, {"label": "usd", "value": "usd"}
        ]
        assert [i["value"] for i in linked["loader"]] == ["usd_loader"]

        monkeypatch.setattr(wtb, "get_folder_links", lambda *a, **kw: [])
        empty_links = load_plugin.get_placeholder_enum_items({
            "builder_type": "linked_folders",
            "link_type": "generative",
            "product_base_type": "model",
        })
        assert empty_links["representation"] == [
            {"label": "<Any>", "value": ""}
        ]

        unfiltered = load_plugin.get_placeholder_enum_items({
            "builder_type": "all_folders",
            "product_base_type": "model",
            "folder_path": "",
            "representation": "usd",
        })
        assert unfiltered["representation"] == [
            {"label": "<Any>", "value": ""},
            {"label": "abc", "value": "abc"},
            {"label": "ma", "value": "ma"},
            {"label": "usd", "value": "usd"},
        ]
        assert [i["value"] for i in unfiltered["loader"]] == ["usd_loader"]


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
        # Only one curated extension per product_base_type is emitted,
        # picking the highest-priority compatible loader (Alembic Loader
        # sorts before Maya Loader).
        assert len(presets) == 1
        assert [(p.label, p.data["loader"]) for p in presets] == [
            ("model (abc)", "AbcLoader"),
        ]
        assert presets[0].description == "Alembic Loader \u00b7 1 product"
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

    def test_discovers_linked_folder_and_default_presets(
        self, load_plugin, monkeypatch
    ):
        monkeypatch.setattr(
            wtb.ayon_api,
            "get_link_types",
            lambda _p: [{
                "name": "Generative",
                "linkType": "generative",
                "inputType": "folder",
                "outputType": "folder",
            }],
        )
        monkeypatch.setattr(
            wtb,
            "get_folder_links",
            lambda _p, fid, link_types=None, **kw: (
                [{"entityId": "f2", "entityType": "folder"}]
                if fid == "f1" and link_types == ["generative"]
                else []
            ),
        )
        monkeypatch.setattr(
            wtb,
            "get_products",
            lambda project_name, folder_ids=None, **kw: [
                {
                    "id": "p1",
                    "name": "modelMain",
                    "folderId": "f1",
                    "productBaseType": "model",
                }
                for _ in [1] if "f1" in folder_ids
            ] + [
                {
                    "id": "p3",
                    "name": "animMain",
                    "folderId": "f2",
                    "productBaseType": "animation",
                }
                for _ in [1] if "f2" in folder_ids
            ],
        )
        monkeypatch.setattr(
            wtb,
            "get_last_versions",
            lambda project_name, product_ids, **kw: {
                pid: {"id": f"v_{pid}", "productId": pid}
                for pid in product_ids
            },
        )
        monkeypatch.setattr(
            wtb,
            "get_representations",
            lambda project_name, version_ids=None, **kw: [
                {
                    "id": f"r_{vid}",
                    "name": "abc",
                    "versionId": vid,
                    "context": {"ext": "abc"},
                }
                for vid in version_ids
            ],
        )
        loaders = {
            "AbcLoader": TestRepresentationAndLoaderFiltering._make_loader(
                "AbcLoader", "Alembic Loader", {"abc"}, {"model", "animation"}
            ),
        }
        monkeypatch.setattr(
            load_plugin.builder, "get_loaders_by_name", lambda: loaders
        )

        presets = load_plugin.get_placeholder_presets()
        preset_summary = [
            (p.label, p.group, p.data["builder_type"]) for p in presets
        ]
        assert preset_summary == [
            ("model (abc)", "Current folder", "context_folder"),
            (
                "animation (abc)",
                "Linked folders (Generative)",
                "linked_folders",
            ),
        ]
        assert presets[1].data["link_type"] == "generative"

        defaults = load_plugin.get_default_placeholder_presets()
        assert [(d.label, d.group) for d in defaults] == [
            ("animation (Current folder)", "Default"),
            ("model (Current folder)", "Default"),
        ]

        create_plugin = _CreatePlugin(_Builder(None))
        create_defaults = create_plugin.get_default_placeholder_presets()
        assert len(create_defaults) == 1
        assert create_defaults[0].group == "Default"

    def test_load_default_presets_filtered_to_curated_types(
        self, load_plugin, monkeypatch
    ):
        loaders = {
            "MultiLoader": TestRepresentationAndLoaderFiltering._make_loader(
                "MultiLoader",
                "Multi Loader",
                {"abc"},
                {"model", "camera", "yetiRig", "vrayproxy", "xgen"},
            ),
        }
        monkeypatch.setattr(
            load_plugin.builder, "get_loaders_by_name", lambda: loaders
        )

        defaults = load_plugin.get_default_placeholder_presets()
        assert [d.label for d in defaults] == [
            "camera (Current folder)",
            "model (Current folder)",
        ]


class _PlainLoader:
    label = "Plain Loader"
    product_base_types = {"model"}
    product_types = {"model"}
    options = []


class _AttrLoader:
    label = "Attr Loader"
    product_base_types = {"model"}
    product_types = {"model"}
    options = [
        attribute_definitions.EnumDef(
            "mode",
            label="Texture Mode",
            items={"texture": "Texture", "projection": "Projection"},
            default="texture",
        ),
        attribute_definitions.BoolDef(
            "clean_import", label="Clean import", default=False
        ),
    ]


class _DynamicLoader:
    label = "Dynamic Loader"
    product_base_types = {"model"}
    product_types = {"model"}
    options = [attribute_definitions.BoolDef("fallback", default=True)]

    @classmethod
    def get_options(cls, contexts):
        if not contexts:
            raise RuntimeError("needs contexts")
        return []


class TestLoaderOptionsDiscovery:
    def test_loader_option_defs_and_disabled_state(
        self, load_plugin, monkeypatch
    ):
        class Choice:
            name = "depth"
            label = "Depth"
            items = ["shallow", "deep"]
            default = "shallow"
            help = "Load depth"

        class Boolean:
            name = "recurse"
            label = "Recurse"
            default = True

        class Integer:
            name = "count"
            default = 2

        class String:
            name = "tag"
            default = "hero"

        class _LegacyLoader:
            label = "Legacy Loader"
            product_base_types = {"model"}
            product_types = {"model"}
            options = [Choice(), Boolean(), Integer(), String()]

        monkeypatch.setattr(
            load_plugin.builder,
            "get_loaders_by_name",
            lambda: {
                "PlainLoader": _PlainLoader,
                "AttrLoader": _AttrLoader,
                "DynamicLoader": _DynamicLoader,
                "LegacyLoader": _LegacyLoader,
            },
        )
        monkeypatch.setattr(wtb.ayon_api, "get_link_types", lambda _p: [])

        assert load_plugin.get_placeholder_loader_args_items(
            {"loader": "PlainLoader"}
        ) == [{"label": "<No options>", "value": ""}]

        plain_opts = {
            opt.key: opt
            for opt in load_plugin.get_placeholder_options(
                {"loader": "PlainLoader"}
            )
            if opt.is_value_def
        }
        plain_args = plain_opts["loader_args"]
        assert isinstance(plain_args, attribute_definitions.EnumDef)
        assert not plain_args.enabled
        assert plain_args.items == [{"label": "<No options>", "value": ""}]

        attr_opts = {
            opt.key: opt
            for opt in load_plugin.get_placeholder_options({
                "loader": "AttrLoader",
                "loader_args": '{"mode": "projection"}',
            })
            if opt.is_value_def
        }
        attr_args = attr_opts["loader_args"]
        assert isinstance(attr_args, attribute_definitions.EnumDef)
        assert attr_args.enabled
        assert attr_args.default == "{'mode': 'projection'}"
        assert attr_args.items == [
            {"label": "<Default>", "value": ""},
            {"label": "Texture Mode: Texture", "value": "{'mode': 'texture'}"},
            {
                "label": "Texture Mode: Projection",
                "value": "{'mode': 'projection'}",
            },
            {"label": "Clean import: True", "value": "{'clean_import': True}"},
            {
                "label": "Clean import: False",
                "value": "{'clean_import': False}",
            },
        ]

        # Custom legacy loader_args are preserved on initial open
        custom_opts = {
            opt.key: opt
            for opt in load_plugin.get_placeholder_options(
                {"loader": "PlainLoader", "loader_args": "{'custom': 1}"}
            )
            if opt.is_value_def
        }
        assert custom_opts["loader_args"].enabled
        assert custom_opts["loader_args"].default == "{'custom': 1}"
        assert custom_opts["loader_args"].items[-1] == {
            "label": "{'custom': 1}",
            "value": "{'custom': 1}",
        }

        fallback_items = load_plugin.get_placeholder_loader_args_items(
            {"loader": "DynamicLoader"}
        )
        assert fallback_items == [
            {"label": "<Default>", "value": ""},
            {"label": "fallback: True", "value": "{'fallback': True}"},
            {"label": "fallback: False", "value": "{'fallback': False}"},
        ]

        legacy_items = load_plugin.get_placeholder_loader_args_items(
            {"loader": "LegacyLoader"}
        )
        assert legacy_items == [
            {"label": "<Default>", "value": ""},
            {"label": "Depth: shallow", "value": "{'depth': 'shallow'}"},
            {"label": "Depth: deep", "value": "{'depth': 'deep'}"},
            {"label": "Recurse: True", "value": "{'recurse': True}"},
            {"label": "Recurse: False", "value": "{'recurse': False}"},
            {"label": "count: 2", "value": "{'count': 2}"},
            {"label": "tag: hero", "value": "{'tag': 'hero'}"},
        ]

        assert load_plugin.parse_loader_args("") == {}
        assert load_plugin.parse_loader_args({"mode": "projection"}) == {
            "mode": "projection"
        }
        assert load_plugin.parse_loader_args("{'mode': 'projection'}") == {
            "mode": "projection"
        }
