"""Tests for the workfile template builder tool controller."""
import logging

import pytest

from ayon_core.lib import attribute_definitions
from ayon_core.pipeline.workfile import (
    workfile_template_builder as wtb,
)
from ayon_core.pipeline.workfile.workfile_template_builder import (
    AbstractTemplateBuilder,
    PlaceholderItem,
    PlaceholderPlugin,
    PlaceholderPreset,
    PlaceholderPreview,
    TemplatePreset,
)
from ayon_core.tools.workfile_template_build.abstract import (
    BUILD_CONTEXT_CHANGED_TOPIC,
    PLACEHOLDER_CREATED_TOPIC,
    PLACEHOLDERS_REFRESHED_TOPIC,
    PLACEHOLDER_DELETED_TOPIC,
    PLACEHOLDER_UPDATED_TOPIC,
    PlaceholderCompletionsError,
    PlaceholderOptionsError,
    PlaceholderPresetItem,
)
from ayon_core.tools.workfile_template_build.control import (
    WorkfileTemplateBuilderController,
)


@pytest.fixture(autouse=True)
def _fake_context_entities(monkeypatch):
    """Resolve folder/task lookups in controller context validation."""

    def get_folder_by_path(project_name, folder_path):
        if not folder_path:
            return None
        return {
            "id": "folder-1",
            "path": folder_path,
            "name": folder_path.rsplit("/", 1)[-1],
        }

    def get_task_by_name(project_name, folder_id, task_name):
        if not task_name:
            return None
        return {
            "id": "task-1",
            "name": task_name,
            "taskType": "animation",
        }

    monkeypatch.setattr(wtb, "get_folder_by_path", get_folder_by_path)
    monkeypatch.setattr(wtb, "get_task_by_name", get_task_by_name)


class _FakeScene:
    """Scene stand-in shared by the plugin and the tests."""

    def __init__(self):
        self.nodes = {}
        self.selected = []
        self.ran = []
        self.populated = []
        self._counter = 0

    def add(self, data):
        self._counter += 1
        identifier = "node_{}".format(self._counter)
        self.nodes[identifier] = dict(data)
        return identifier


class _Plugin(PlaceholderPlugin):
    label = "Fake"
    identifier = "fake"
    icon = {"type": "material-symbols", "name": "download", "color": "#fff"}
    fail_on = None

    def __init__(self, builder):
        super().__init__(builder)
        self.scene = builder.scene

    def get_placeholder_options(self, options=None):
        if self.fail_on == "options":
            raise RuntimeError("options boom")
        options = options or {}
        return [
            attribute_definitions.TextDef(
                "name", label="Name", default=options.get("name")
            ),
        ]

    def get_placeholder_label(self, placeholder_item):
        return placeholder_item.data.get("name") or "<unnamed>"

    def get_placeholder_preview(self, placeholder_data):
        return PlaceholderPreview(title="Preview of {}".format(
            placeholder_data.get("name")
        ))

    def get_placeholder_completions(self, placeholder_data):
        if self.fail_on == "completions":
            raise RuntimeError("completions boom")
        return {"name": ["one", "two"]}

    def create_placeholder(self, placeholder_data):
        if self.fail_on == "create":
            raise RuntimeError("create boom")
        if self.fail_on == "create_partial":
            self.scene.add(placeholder_data)
            raise RuntimeError("create partial boom")
        self.scene.add(placeholder_data)

    def update_placeholder(self, placeholder_item, placeholder_data):
        self.scene.nodes[placeholder_item.scene_identifier] = dict(
            placeholder_data
        )
        if self.fail_on == "update_partial":
            raise RuntimeError("update partial boom")

    def collect_placeholders(self):
        if self.fail_on == "collect":
            raise RuntimeError("collect boom")
        return [
            PlaceholderItem(identifier, dict(data), self)
            for identifier, data in self.scene.nodes.items()
        ]

    def populate_placeholder(self, placeholder):
        if self.fail_on == "populate":
            raise RuntimeError("populate boom")
        self.scene.populated.append(placeholder.scene_identifier)

    def delete_placeholder(self, placeholder_item):
        self.scene.nodes.pop(placeholder_item.scene_identifier, None)
        if self.fail_on == "delete_partial":
            raise RuntimeError("delete partial boom")

    def select_placeholder(self, placeholder_item):
        self.scene.selected = [placeholder_item.scene_identifier]

    def repopulate_placeholder(self, placeholder):
        if self.fail_on == "run":
            raise RuntimeError("run boom")
        if self.fail_on == "run_error":
            placeholder.set_failed(RuntimeError("run error"))
            return
        self.scene.ran.append(placeholder.scene_identifier)


class _ReadOnlyPlugin(_Plugin):
    """Plugin without delete and select support."""
    label = "Read only"
    identifier = "fake.readonly"

    delete_placeholder = PlaceholderPlugin.delete_placeholder
    select_placeholder = PlaceholderPlugin.select_placeholder
    repopulate_placeholder = PlaceholderPlugin.repopulate_placeholder

    def collect_placeholders(self):
        return []

    def populate_placeholder(self, placeholder):
        pass


class _EventCollector:
    """Keeps received weak-referenced events alive for the test."""

    def __init__(self):
        self.events = []

    def collect(self, event):
        self.events.append(event)


class _Builder(AbstractTemplateBuilder):
    def __init__(self, host=None):
        super().__init__(host)
        self.scene = _FakeScene()
        self.refresh_count = 0

    def get_placeholder_plugin_classes(self):
        return [_Plugin, _ReadOnlyPlugin]

    def import_template(self, path):
        return True

    def refresh(self):
        self.refresh_count += 1
        super().refresh()


@pytest.fixture
def controller():
    output = WorkfileTemplateBuilderController(_Builder(None))
    yield output
    output.close()


class TestControllerWithoutBuilder:
    def test_no_builder_is_reported(self):
        ctrl = WorkfileTemplateBuilderController(None)
        assert not ctrl.is_builder_available()
        assert ctrl.get_placeholder_plugin_items() == []
        assert ctrl.get_placeholder_items() == []
        assert ctrl.get_placeholder_options("fake") == []
        assert ctrl.get_placeholder_preview("fake", {}) is None
        assert ctrl.get_placeholder_completions("fake", {}) == {}
        assert ctrl.get_selected_placeholder_identifiers() is None
        assert not ctrl.create_placeholder("fake", {}).success


class TestPluginItems:
    def test_capabilities_are_exposed(self, controller):
        by_id = {
            item.identifier: item
            for item in controller.get_placeholder_plugin_items()
        }
        assert by_id["fake"].delete_supported
        assert by_id["fake"].select_supported
        assert by_id["fake"].run_supported
        assert not by_id["fake.readonly"].delete_supported
        assert not by_id["fake.readonly"].select_supported

    def test_duplicate_scene_identifiers_are_reported(
        self, controller, monkeypatch
    ):
        plugin = controller._builder.placeholder_plugins["fake"]
        placeholders = [
            PlaceholderItem("same", {"name": "one"}, plugin),
            PlaceholderItem("same", {"name": "two"}, plugin),
        ]
        monkeypatch.setattr(
            controller._builder,
            "get_placeholders",
            lambda **_kwargs: placeholders,
        )

        items = controller.get_placeholder_items()

        assert len(items) == 1
        assert items[0].scene_identifier == "same"
        assert "Duplicate" in controller.get_placeholders_error()


class TestPlaceholderCRUD:
    def test_create_update_select_run_and_delete(self, controller):
        created = _EventCollector()
        updated = _EventCollector()
        deleted = _EventCollector()
        controller.register_event_callback(
            PLACEHOLDER_CREATED_TOPIC, created.collect
        )
        controller.register_event_callback(
            PLACEHOLDER_UPDATED_TOPIC, updated.collect
        )
        controller.register_event_callback(
            PLACEHOLDER_DELETED_TOPIC, deleted.collect
        )

        controller.get_placeholder_items()  # warm cache
        res = controller.create_placeholder("fake", {"name": "one"})
        assert res.success and res.scene_identifier == "node_1"
        assert [i.label for i in controller.get_placeholder_items()] == ["one"]
        assert created.events[0]["scene_identifier"] == "node_1"

        assert controller.select_placeholder("node_1").success
        assert controller._builder.scene.selected == ["node_1"]
        assert controller.run_placeholder("node_1").success
        assert controller._builder.scene.ran == ["node_1"]

        assert controller.update_placeholder("node_1", {"name": "two"}).success
        assert len(updated.events) == 1
        assert [i.label for i in controller.get_placeholder_items()] == ["two"]

        assert controller.delete_placeholder("node_1").success
        assert len(deleted.events) == 1
        assert controller.get_placeholder_items() == []

    def test_create_errors(self, controller, monkeypatch):
        unknown = controller.create_placeholder("nope", {})
        assert not unknown.success and "nope" in unknown.error_title

        monkeypatch.setattr(_Plugin, "fail_on", "create")
        failed = controller.create_placeholder("fake", {"name": "one"})
        assert not failed.success and "create boom" in failed.error_detail

    @pytest.mark.parametrize(
        "action",
        [
            "update_placeholder",
            "delete_placeholder",
            "select_placeholder",
            "run_placeholder",
        ],
    )
    def test_missing_placeholder_is_reported(self, controller, action):
        method = getattr(controller, action)
        result = (
            method("gone", {}) if action == "update_placeholder"
            else method("gone")
        )
        assert not result.success and "not available" in result.error_title


class TestTemplateBuild:
    def test_build_processes_all_records_steps_and_progress(self, controller):
        controller.create_placeholder("fake", {"name": "one"})
        controller.create_placeholder("fake", {"name": "two"})
        controller.reset()  # rebind builder events
        progress = []

        result = controller.run_template_build(
            progress_callback=lambda count, _d: progress.append(count)
        )

        assert result.success
        assert len(controller._builder.scene.ran) == 2
        assert progress == [1, 2]
        steps = controller.get_build_steps()
        assert len(steps) == 2
        assert steps[0].status == "succeeded" and steps[0].duration > 0

    def test_build_and_run_failures(self, controller, monkeypatch):
        identifier = controller.create_placeholder(
            "fake", {"name": "one"}
        ).scene_identifier

        monkeypatch.setattr(_Plugin, "fail_on", "run")
        result = controller.run_template_build()
        assert not result.success and "run boom" in result.error_detail
        assert controller.get_build_steps()[0].status == "failed"

        monkeypatch.setattr(_Plugin, "fail_on", "run_error")
        run_res = controller.run_placeholder(identifier)
        assert not run_res.success and "run error" in run_res.error_detail

    def test_run_falls_back_to_populate(self, controller, monkeypatch):
        identifier = controller.create_placeholder(
            "fake", {"name": "one"}
        ).scene_identifier
        monkeypatch.setattr(
            _Plugin,
            "repopulate_placeholder",
            PlaceholderPlugin.repopulate_placeholder,
        )

        assert controller.run_placeholder(identifier).success
        assert controller.run_template_build().success
        assert controller._builder.scene.populated == [identifier, identifier]
        assert controller._builder.scene.ran == []


class TestTemplateFile:
    @pytest.fixture
    def template_path(self, tmp_path_factory):
        path = tmp_path_factory.mktemp("template") / "template.ma"
        path.write_text("")
        return str(path)

    @staticmethod
    def _set_preset(controller, monkeypatch, preset):
        controller._template_preset_cache_set = False
        monkeypatch.setattr(
            controller._builder, "get_template_preset", lambda: preset
        )

    def test_preset_validation_errors(self, controller, monkeypatch):
        self._set_preset(controller, monkeypatch, TemplatePreset())
        assert controller.get_template_path() is None
        assert not controller.open_template().success

        def fail():
            raise RuntimeError("settings boom")

        controller._template_preset_cache_set = False
        monkeypatch.setattr(controller._builder, "get_template_preset", fail)
        err = controller.open_template()
        assert not err.success and "settings boom" in err.error_detail

        self._set_preset(controller, monkeypatch, TemplatePreset(
            path="/does/not/exist.ma", profile={"path": "x"}
        ))
        missing = controller.build_template()
        assert not missing.success
        assert missing.error_detail == "/does/not/exist.ma"

    def test_open_and_build_template(
        self, controller, monkeypatch, template_path
    ):
        preset = TemplatePreset(path=template_path, profile={"path": "x"})
        self._set_preset(controller, monkeypatch, preset)
        opened = []
        monkeypatch.setattr(
            controller._builder, "open_template", opened.append
        )
        events = _EventCollector()
        controller.register_event_callback(
            PLACEHOLDERS_REFRESHED_TOPIC, events.collect
        )

        assert controller.open_template().success
        assert opened == [preset] and events.events

        imported = []

        def import_template(path):
            imported.append(path)
            controller._builder.scene.add({"name": "from_template"})
            logging.getLogger(
                "ayon_core.pipeline.workfile.test"
            ).warning("build marker")

        monkeypatch.setattr(
            controller._builder, "import_template", import_template
        )
        assert controller.build_template().success
        assert imported == [template_path]
        assert controller.get_build_steps()[0].label == "from_template"
        assert any(
            "build marker" in line for line in controller.get_build_log()
        )

    def test_build_failure_reports_and_refreshes_ui(
        self, controller, monkeypatch, template_path
    ):
        self._set_preset(controller, monkeypatch, TemplatePreset(
            path=template_path, profile={"path": "x"}
        ))
        events = _EventCollector()
        controller.register_event_callback(
            PLACEHOLDERS_REFRESHED_TOPIC, events.collect
        )

        def fail_import(_path):
            raise RuntimeError("Broken template")

        monkeypatch.setattr(
            controller._builder, "import_template", fail_import
        )
        result = controller.build_template()
        assert not result.success and "Broken template" in result.error_detail
        assert events.events


class TestBuildContext:
    @pytest.fixture(autouse=True)
    def _host_context(self, monkeypatch):
        monkeypatch.setenv("AYON_FOLDER_PATH", "/assets/bob")
        monkeypatch.setenv("AYON_TASK_NAME", "modeling")

    def test_context_override_reset_and_clear(self, controller):
        ctx = controller.get_build_context()
        assert (ctx.folder_path, ctx.task_name, ctx.is_override) == (
            "/assets/bob", "modeling", False
        )

        collector = _EventCollector()
        controller.register_event_callback(
            BUILD_CONTEXT_CHANGED_TOPIC, collector.collect
        )
        controller.set_build_context("/shots/sh010", "animation")
        assert controller.get_build_context().is_override
        assert len(collector.events) == 1

        controller.reset()
        assert controller.get_build_context().is_override

        controller.set_build_context(None)
        assert not controller.get_build_context().is_override
        assert controller.get_build_context().folder_path == "/assets/bob"

    def test_invalid_folder_or_task_rejected(self, controller, monkeypatch):
        controller.set_build_context("/shots/sh010", "animation")
        monkeypatch.setattr(wtb, "get_task_by_name", lambda *args: None)
        res = controller.set_build_context("/shots/sh020", "missing")
        assert not res.success and "not found" in res.error_detail
        assert controller._builder.get_context_override() == (
            "/shots/sh010", "animation"
        )

        controller.set_build_context(None)
        monkeypatch.setattr(wtb, "get_folder_by_path", lambda *args: None)
        res = controller.set_build_context("/missing", "animation")
        assert not res.success
        assert controller._builder.get_context_override() is None


class TestErrorsAndGuards:
    def test_collection_error_is_reported_and_retried(
        self, controller, monkeypatch
    ):
        monkeypatch.setattr(_Plugin, "fail_on", "collect")
        assert controller.get_placeholder_items() == []
        error = controller.get_placeholders_error()
        assert error and "collect boom" in error

        monkeypatch.setattr(_Plugin, "fail_on", None)
        controller._builder.scene.add({"name": "one"})
        assert [i.label for i in controller.get_placeholder_items()] == ["one"]
        assert controller.get_placeholders_error() is None

    def test_options_and_completions_errors(self, controller, monkeypatch):
        monkeypatch.setattr(_Plugin, "fail_on", "options")
        with pytest.raises(PlaceholderOptionsError):
            controller.get_placeholder_options("fake")

        monkeypatch.setattr(_Plugin, "fail_on", "completions")
        with pytest.raises(PlaceholderCompletionsError):
            controller.get_placeholder_completions("fake", {"name": "one"})
        data = controller.get_placeholder_dynamic_data("fake", {"name": "one"})
        assert "completions boom" in data.completions_error

    def test_partial_failures_invalidate_cache(self, controller, monkeypatch):
        monkeypatch.setattr(_Plugin, "fail_on", "create_partial")
        res = controller.create_placeholder("fake", {"name": "one"})
        assert not res.success
        assert len(controller.get_placeholder_items()) == 1

        monkeypatch.setattr(_Plugin, "fail_on", "update_partial")
        assert not controller.update_placeholder(
            "node_1", {"name": "changed"}
        ).success
        assert controller.get_placeholder_items()[0].data["name"] == "changed"

        monkeypatch.setattr(_Plugin, "fail_on", "delete_partial")
        assert not controller.delete_placeholder("node_1").success
        assert controller.get_placeholder_items() == []

    def test_update_resolves_renamed_scene_identifier(
        self, controller, monkeypatch
    ):
        identifier = controller.create_placeholder(
            "fake", {"name": "one"}
        ).scene_identifier

        def rename_update(plugin, item, data):
            plugin.scene.nodes.pop(item.scene_identifier)
            plugin.scene.nodes["renamed"] = dict(data)

        monkeypatch.setattr(_Plugin, "update_placeholder", rename_update)
        result = controller.update_placeholder(identifier, {"name": "renamed"})
        assert result.success and result.scene_identifier == "renamed"
        assert "renamed" in controller._builder.scene.nodes

    @pytest.mark.parametrize(
        "action_name, plugin_method",
        [
            ("delete_placeholder", "delete_placeholder"),
            ("select_placeholder", "select_placeholder"),
        ],
    )
    def test_capability_guards(
        self, controller, monkeypatch, action_name, plugin_method
    ):
        identifier = controller.create_placeholder(
            "fake", {"name": "one"}
        ).scene_identifier
        monkeypatch.setattr(
            _Plugin, plugin_method, getattr(PlaceholderPlugin, plugin_method)
        )
        result = getattr(controller, action_name)(identifier)
        assert not result.success and "not supported" in result.error_title


class TestHostEvents:
    def test_task_changed_close_and_project_change(
        self, controller, monkeypatch
    ):
        from ayon_core.lib import emit_event
        from ayon_core.tools.workfile_template_build import control

        before = controller._builder.refresh_count
        controller.set_build_context("/shots/sh010", "animation")
        monkeypatch.setattr(
            control, "get_current_project_name", lambda: "other_project"
        )
        emit_event("taskChanged", {})
        assert controller._builder.refresh_count == before + 1
        assert controller._builder.get_context_override() is None

        controller.close()
        closed_before = controller._builder.refresh_count
        emit_event("taskChanged", {})
        assert controller._builder.refresh_count == closed_before


class TestPlaceholderPresets:
    def test_returns_sorted_preset_items(self, controller, monkeypatch):
        monkeypatch.setattr(
            controller._get_plugin("fake"),
            "get_placeholder_presets",
            lambda: [
                PlaceholderPreset(
                    label="rig (ma)",
                    data={"product_base_type": "rig"},
                    description="MaLoader",
                ),
                PlaceholderPreset(
                    label="model (abc)",
                    data={"product_base_type": "model"},
                    description="AbcLoader",
                ),
            ],
        )

        items = controller.get_placeholder_preset_items()
        assert items == [
            PlaceholderPresetItem(
                plugin_identifier="fake",
                plugin_label="Fake",
                label="model (abc)",
                data={"product_base_type": "model"},
                description="AbcLoader",
                icon=_Plugin.icon,
            ),
            PlaceholderPresetItem(
                plugin_identifier="fake",
                plugin_label="Fake",
                label="rig (ma)",
                data={"product_base_type": "rig"},
                description="MaLoader",
                icon=_Plugin.icon,
            ),
        ]

    def test_handles_preset_plugin_errors(self, controller, monkeypatch):
        def boom():
            raise RuntimeError("presets boom")

        monkeypatch.setattr(
            controller._get_plugin("fake"), "get_placeholder_presets", boom
        )
        assert controller.get_placeholder_preset_items() == []

    def test_caches_presets_and_invalidates_on_context_or_reset(
        self, controller, monkeypatch
    ):
        calls = []

        def fake_presets(self):
            calls.append(1)
            return [PlaceholderPreset(label="model (abc)")]

        monkeypatch.setattr(_Plugin, "get_placeholder_presets", fake_presets)
        monkeypatch.setattr(
            _ReadOnlyPlugin, "get_placeholder_presets", lambda self: []
        )

        assert len(controller.get_placeholder_preset_items()) == 1
        assert len(controller.get_placeholder_preset_items()) == 1
        assert len(calls) == 1

        controller.set_build_context("/shots/sh010", "animation")
        controller.get_placeholder_preset_items()
        assert len(calls) == 2

        controller.reset()
        controller.get_placeholder_preset_items()
        assert len(calls) == 3


class TestCreateFromPresetAndRemoveAssets:
    def test_create_placeholder_from_preset_merges_defaults(
        self, controller, monkeypatch
    ):
        monkeypatch.setattr(
            _Plugin,
            "get_placeholder_options",
            lambda self, options=None: [
                attribute_definitions.TextDef(
                    "name",
                    default=(options or {}).get("name") or "default_name",
                ),
                attribute_definitions.TextDef(
                    "optional", default="fallback"
                ),
            ],
        )
        preset = PlaceholderPresetItem(
            plugin_identifier="fake",
            plugin_label="Fake",
            label="model (abc)",
            data={"product_base_type": "model", "optional": None},
        )
        result = controller.create_placeholder_from_preset(preset)
        assert result.success
        created = controller.get_placeholder_items()[0]
        assert created.data["name"] == "default_name"
        assert created.data["product_base_type"] == "model"
        assert created.data["optional"] == "fallback"

    def test_get_build_context_includes_folder_and_task_types(
        self, monkeypatch
    ):
        builder = _Builder(None)
        monkeypatch.setattr(
            type(builder),
            "current_folder_entity",
            property(lambda self: {"id": "f1", "folderType": "Asset"}),
        )
        monkeypatch.setattr(
            type(builder),
            "current_task_type",
            property(lambda self: "Modeling"),
        )
        ctrl = WorkfileTemplateBuilderController(builder)
        try:
            ctx = ctrl.get_build_context()
            assert ctx.folder_type == "Asset"
            assert ctx.task_type == "Modeling"
        finally:
            ctrl.close()

    def test_remove_loaded_assets_and_error_handling(self, monkeypatch):
        from ayon_core.pipeline import load as load_mod

        containers = [{"objectName": "c1"}, {"objectName": "c2"}]
        removed = []

        class _Host:
            def get_containers(self):
                return list(containers)

        ctrl = WorkfileTemplateBuilderController(_Builder(_Host()))
        try:
            assert ctrl.supports_remove_loaded_assets()
            assert ctrl.get_loaded_containers_count() == 2

            monkeypatch.setattr(
                load_mod,
                "remove_container",
                lambda c: (
                    removed.append(c["objectName"]),
                    containers.remove(c),
                ),
            )
            res = ctrl.remove_loaded_assets()
            assert res.success
            assert removed == ["c1", "c2"]
            assert ctrl.get_loaded_containers_count() == 0

            # Partial removal failure reports failed assets.
            containers.extend([{"objectName": "bad"}, {"objectName": "ok"}])

            def flaky_remove(c):
                if c["objectName"] == "bad":
                    raise RuntimeError("boom")
                containers.remove(c)

            monkeypatch.setattr(load_mod, "remove_container", flaky_remove)
            err = ctrl.remove_loaded_assets()
            assert not err.success
            assert "1 loaded asset" in err.error_title
            assert len(containers) == 1
        finally:
            ctrl.close()

        no_host_ctrl = WorkfileTemplateBuilderController(_Builder(object()))
        try:
            assert not no_host_ctrl.supports_remove_loaded_assets()
            assert not no_host_ctrl.remove_loaded_assets().success
        finally:
            no_host_ctrl.close()
