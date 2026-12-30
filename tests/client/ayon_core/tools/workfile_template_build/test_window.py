"""Tests for the workfile template builder tool window."""
from __future__ import annotations

import time

import pytest
from qtpy import QtCore, QtWidgets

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
    PlaceholderPreviewItem,
)
from ayon_core.tools.workfile_template_build import (
    ActionResult,
    WorkfileTemplateBuilderController,
    WorkfileTemplateBuilderWindow,
)
from ayon_core.tools.workfile_template_build.abstract import (
    BuildStep,
    PlaceholderDynamicData,
    PlaceholderPresetItem,
)
from ayon_core.tools.workfile_template_build.ui.build_report import (
    BuildReportDialog,
)
from ayon_core.tools.workfile_template_build.ui.constants import (
    PLACEHOLDERS_VIEW_PAGE,
    TEMPLATE_BUILD_VIEW_PAGE,
)
from ayon_core.tools.workfile_template_build.ui.placeholders_widget import (
    LABEL_COLUMN,
    UNSAVED_MARK,
)

HINT_PAGE = 0
EDITOR_PAGE = 1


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


class _Plugin(PlaceholderPlugin):
    label = "Fake"
    identifier = "fake"
    icon = {"type": "material-symbols", "name": "download", "color": "#fff"}
    fail_on = None

    def __init__(self, builder):
        super().__init__(builder)
        self.nodes = builder.nodes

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
        return PlaceholderPreview(
            title="Would load 1 representation",
            items=[PlaceholderPreviewItem("/assets/bob", "v001 - ma")],
        )

    def get_placeholder_completions(self, placeholder_data):
        if self.fail_on == "completions":
            raise RuntimeError("completions boom")
        return {"name": ["one", "two"]}

    def create_placeholder(self, placeholder_data):
        identifier = "node_{}".format(len(self.nodes) + 1)
        self.nodes[identifier] = dict(placeholder_data)

    def update_placeholder(self, placeholder_item, placeholder_data):
        self.nodes[placeholder_item.scene_identifier] = dict(
            placeholder_data
        )

    def collect_placeholders(self):
        if self.fail_on == "collect":
            raise RuntimeError("collect boom")
        return [
            PlaceholderItem(identifier, dict(data), self)
            for identifier, data in self.nodes.items()
        ]

    def populate_placeholder(self, placeholder):
        pass

    def delete_placeholder(self, placeholder_item):
        self.nodes.pop(placeholder_item.scene_identifier, None)

    def repopulate_placeholder(self, placeholder):
        if self.fail_on == "run":
            raise RuntimeError("run boom")
        self.builder.runs.append(placeholder.scene_identifier)


class _Builder(AbstractTemplateBuilder):
    def __init__(self, host=None):
        super().__init__(host)
        self.nodes = {}
        self.runs = []

    def get_placeholder_plugin_classes(self):
        return [_Plugin]

    def import_template(self, path):
        return True


class _Answers:
    """Queue of answers for 'QMessageBox.question'."""

    def __init__(self):
        self.queue = []

    def question(self, *args, **kwargs):
        if not self.queue:
            return QtWidgets.QMessageBox.Discard
        return self.queue.pop(0)


@pytest.fixture(autouse=True)
def _close_without_prompt(monkeypatch):
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        staticmethod(
            lambda *args, **kwargs: QtWidgets.QMessageBox.Discard
        ),
    )


@pytest.fixture
def answers(monkeypatch):
    output = _Answers()
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question", staticmethod(output.question)
    )
    return output


@pytest.fixture
def builder():
    return _Builder(None)


@pytest.fixture
def window(qtbot, builder):
    controller = WorkfileTemplateBuilderController(builder)
    output = WorkfileTemplateBuilderWindow(controller)
    qtbot.addWidget(output)
    output.show()
    qtbot.waitExposed(output)
    return output


def _name_input(window):
    attrs_widget = window._editor_widget._attrs_widget
    return attrs_widget._widgets_by_key["name"]._input_widget


def _wait_for_dynamic_preview(qtbot, editor, timeout=5000):
    qtbot.waitUntil(
        lambda: (
            editor._preview_worker is None
            and not editor._dynamic_timer.isActive()
        ),
        timeout=timeout,
    )


def _list_labels(window):
    model = window._placeholders_widget._model
    return sorted(
        model.item(row, LABEL_COLUMN).text()
        for row in range(model.rowCount())
    )


def _create_placeholders(window, *names):
    for name in names:
        window._on_create_request()
        window._on_create_confirmed("fake", {"name": name})


class TestFirstShow:
    def test_empty_window_shows_hint_and_empty_message(self, window):
        pw = window._placeholders_widget
        assert window._pages_widget.currentIndex() == HINT_PAGE
        assert pw._create_btn.isEnabled()
        assert pw._view.isHidden()
        assert not pw._empty_widget.isHidden()

    def test_host_without_builder_cannot_create(self, qtbot):
        ctrl = WorkfileTemplateBuilderController(None)
        win = WorkfileTemplateBuilderWindow(ctrl)
        qtbot.addWidget(win)
        win.show()
        qtbot.waitExposed(win)

        win._on_create_request()

        assert win._pages_widget.currentIndex() == HINT_PAGE
        assert not win._placeholders_widget._create_btn.isEnabled()
        assert not win._context_bar._context_btn.isEnabled()


class TestCreate:
    def test_create_lists_and_selects_placeholder(self, window, builder):
        window._on_create_request("fake")
        assert window._pages_widget.currentIndex() == EDITOR_PAGE

        window._editor_widget._on_confirm_click()

        assert list(builder.nodes) == ["node_1"]
        assert window._pages_widget.currentIndex() == EDITOR_PAGE
        assert window._current_identifier == "node_1"
        assert (
            window._placeholders_widget.get_selected_identifier() == "node_1"
        )
        assert not window._placeholders_widget._view.isHidden()

    def test_unknown_type_and_cancel(self, window, builder):
        window._on_create_request("unknown")
        assert window._pages_widget.currentIndex() == HINT_PAGE

        window._on_create_request()
        window._on_create_cancelled()
        assert window._pages_widget.currentIndex() == HINT_PAGE
        assert builder.nodes == {}


class TestEdit:
    @pytest.fixture(autouse=True)
    def _placeholders(self, window):
        _create_placeholders(window, "one", "two")
        window._select_silently("node_1")
        window._show_editor_page("node_1")

    def test_preview_and_completions_are_shown(self, window, qtbot):
        editor = window._editor_widget
        editor._on_dynamic_timer()
        _wait_for_dynamic_preview(qtbot, editor)

        preview = editor._preview_widget
        assert preview._title_label.text() == "Would load 1 representation"
        assert preview._items_model.rowCount() == 1
        completer = _name_input(window).completer()
        assert completer.model().stringList() == ["one", "two"]

    def test_save_and_discard_switching(self, window, builder, answers):
        window._on_save_confirmed("node_1", {"name": "renamed"})
        assert builder.nodes["node_1"] == {"name": "renamed"}

        _name_input(window).setText("changed")
        assert window._editor_widget.has_unsaved_changes()

        answers.queue.append(QtWidgets.QMessageBox.Cancel)
        window._placeholders_widget.select_identifier("node_2")
        assert window._current_identifier == "node_1"

        answers.queue.append(QtWidgets.QMessageBox.Discard)
        window._placeholders_widget.select_identifier("node_2")
        assert window._current_identifier == "node_2"
        assert builder.nodes["node_1"] == {"name": "renamed"}

    def test_unsaved_mark_and_revert(self, window):
        editor = window._editor_widget
        _name_input(window).setText("changed")

        assert not editor._unsaved_label.isHidden()
        assert _list_labels(window) == sorted([UNSAVED_MARK + "one", "two"])

        editor._on_cancel_click()
        assert editor._unsaved_label.isHidden()
        assert _name_input(window).text() == "one"
        assert _list_labels(window) == ["one", "two"]

    def test_remove_asks_for_confirmation(self, window, builder, answers):
        answers.queue.append(QtWidgets.QMessageBox.No)
        window._on_remove_request()
        assert "node_1" in builder.nodes
        assert window._pages_widget.currentIndex() == EDITOR_PAGE

        answers.queue.append(QtWidgets.QMessageBox.Yes)
        window._editor_widget._remove_btn.click()
        assert "node_1" not in builder.nodes
        assert window._pages_widget.currentIndex() == HINT_PAGE

    def test_run_button_runs_placeholder(self, window, builder):
        window._editor_widget._run_btn.click()
        assert builder.runs == ["node_1"]

    def test_order_and_filter(self, window, builder):
        builder.nodes["node_1"]["order"] = 20
        builder.nodes["node_2"]["order"] = 10
        window.refresh()

        pw = window._placeholders_widget
        assert [
            pw._proxy_model.index(row, 1).data()
            for row in range(pw._proxy_model.rowCount())
        ] == ["two", "one"]

        pw._filter_input.setText("two")
        assert pw._proxy_model.rowCount() == 1
        assert pw._count_label.text() == "1 of 2"
        pw._filter_input.setText("nothing")
        assert pw._proxy_model.rowCount() == 0


class TestHostSelectionSync:
    def test_follows_host_selection_once(self, window, monkeypatch):
        _create_placeholders(window, "one", "two")
        window._show_hint_page()

        monkeypatch.setattr(
            window._controller,
            "get_selected_placeholder_identifiers",
            lambda: ["node_1"],
        )
        window._sync_host_selection()
        assert window._current_identifier == "node_1"
        assert window._pages_widget.currentIndex() == EDITOR_PAGE

        # Same host selection does not override local browsing
        window._placeholders_widget.select_identifier("node_2")
        window._sync_host_selection()
        assert window._current_identifier == "node_2"


class TestBuild:
    def test_execute_applies_unsaved_and_reports_status(
        self, window, builder
    ):
        assert not window._context_bar._execute_build_btn.isEnabled()
        _create_placeholders(window, "one")
        assert window._context_bar._execute_build_btn.isEnabled()

        _name_input(window).setText("changed")
        window._on_execute_build_request()

        assert builder.nodes["node_1"]["name"] == "changed"
        assert builder.runs == ["node_1"]
        assert window._build_status_btn.text() == "1 populated"
        assert "[OK]" in window._build_status_btn.toolTip()

        window._on_show_build_report()
        dialog = getattr(window, "_build_report_dialog", None)
        assert dialog is not None
        assert dialog._model.item(0, 1).text() == "changed"
        assert dialog._model.item(0, 2).text() == "OK"
        dialog.close()

    def test_failed_build_status_and_report(self, window, monkeypatch):
        _create_placeholders(window, "one")
        monkeypatch.setattr(_Plugin, "fail_on", "run")

        window._on_execute_build_request()
        assert window._build_status_btn.text() == "1 of 1 failed"
        assert "run boom" in window._build_status_btn.toolTip()

        dialog = BuildReportDialog(window._controller, parent=window)
        try:
            assert dialog._model.item(0, 2).text() == "FAILED"
            assert "run boom" in dialog.get_report_text()
        finally:
            dialog.close()

    def test_build_from_template_closes_after_report(
        self, window, qtbot, monkeypatch, answers
    ):
        controller = window._controller
        monkeypatch.setattr(
            controller, "get_template_path", lambda: "/templates/shot.ma"
        )
        monkeypatch.setattr(
            controller,
            "build_template",
            lambda **kwargs: ActionResult(success=True),
        )
        monkeypatch.setattr(
            controller,
            "get_build_steps",
            lambda: [BuildStep("node_1", "one", 0, "succeeded")],
        )
        answers.queue.append(QtWidgets.QMessageBox.Yes)

        window._on_build_from_template_request()
        dialog = getattr(window, "_build_report_dialog", None)
        assert dialog is not None
        dialog.close()
        qtbot.wait(50)

        assert not window.isVisible()


class TestContextAndPages:
    def test_context_override_reset_and_preview_recalc(
        self, window, qtbot, monkeypatch
    ):
        _create_placeholders(window, "one")
        editor = window._editor_widget
        editor._on_dynamic_timer()
        _wait_for_dynamic_preview(qtbot, editor)
        assert editor._last_dynamic_values is not None

        monkeypatch.setattr(
            window,
            "_ask_for_build_context",
            lambda: ("/shots/sh010", "animation"),
        )
        window._on_context_change_request()
        assert "/shots/sh010" in window._context_bar._context_btn._full_text
        assert not window._context_bar._reset_btn.isHidden()
        bp = window._template_build_page
        assert "/shots/sh010" in bp._context_value_label.text()
        assert editor._last_dynamic_values is None
        assert editor._dynamic_timer.isActive()

        window._on_context_reset_request()
        assert not window._controller.get_build_context().is_override
        assert window._context_bar._reset_btn.isHidden()

    def test_page_navigation_and_template_actions(
        self, window, monkeypatch, answers
    ):
        tp = window._template_build_page
        assert not any(a.isEnabled() for a in tp._template_actions)

        calls = []
        ctrl = window._controller
        monkeypatch.setattr(
            ctrl, "get_template_path", lambda: "/templates/shot.ma"
        )
        for name in ("open_template", "build_template"):
            monkeypatch.setattr(
                ctrl,
                name,
                lambda name=name, **kw: (
                    calls.append(name) or ActionResult(success=True)
                ),
            )
        window._update_template_path()

        assert all(a.isEnabled() for a in tp._template_actions)
        window._context_bar._template_page_btn.click()
        assert window._view_stack.currentIndex() == TEMPLATE_BUILD_VIEW_PAGE
        assert window._context_bar._execute_build_btn.isHidden()

        answers.queue.extend([
            QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes
        ])
        window._on_open_template_request()
        assert calls == []
        window._on_open_template_request()
        assert calls == ["open_template"]

        _create_placeholders(window, "one")
        window.set_current_page(TEMPLATE_BUILD_VIEW_PAGE)
        assert window.select_placeholder("node_1")
        assert window._view_stack.currentIndex() == PLACEHOLDERS_VIEW_PAGE
        assert window._pages_widget.currentIndex() == EDITOR_PAGE


class TestErrors:
    def test_options_error_and_retry(self, window, monkeypatch):
        monkeypatch.setattr(_Plugin, "fail_on", "options")
        window._on_create_request("fake")
        editor = window._editor_widget
        assert not editor._options_error_widget.isHidden()
        assert not editor._confirm_btn.isEnabled()
        assert "options boom" in editor._options_error_label.text()

        monkeypatch.setattr(_Plugin, "fail_on", None)
        editor._on_options_retry()
        assert editor._options_error_widget.isHidden()
        assert editor._attrs_widget is not None
        assert editor._confirm_btn.isEnabled()

    def test_collection_error_and_refresh_clears(self, window, monkeypatch):
        monkeypatch.setattr(_Plugin, "fail_on", "collect")
        window.refresh()
        pw = window._placeholders_widget
        assert not pw._error_widget.isHidden()
        assert "collect boom" in pw._error_label.text()
        assert window._pages_widget.currentIndex() == HINT_PAGE

        monkeypatch.setattr(_Plugin, "fail_on", None)
        window.refresh()
        assert pw._error_widget.isHidden()
        assert not pw._empty_widget.isHidden()


class TestUnsavedChangeGuards:
    def test_close_and_create_cancel_guards(self, window, answers):
        _create_placeholders(window, "one")
        _name_input(window).setText("changed")

        answers.queue.append(QtWidgets.QMessageBox.Cancel)
        window.close()
        assert window.isVisible()
        answers.queue.append(QtWidgets.QMessageBox.Discard)
        window.close()
        assert window.isHidden()

        window.show()
        window._on_create_request()
        _name_input(window).setText("draft")
        answers.queue.append(QtWidgets.QMessageBox.Cancel)
        window._on_create_cancelled()
        assert window._pages_widget.currentIndex() == EDITOR_PAGE
        answers.queue.append(QtWidgets.QMessageBox.Discard)
        window._on_create_cancelled()
        assert window._pages_widget.currentIndex() == HINT_PAGE

    def test_refresh_and_removed_placeholder_guards(
        self, window, builder, answers
    ):
        _create_placeholders(window, "one")
        _name_input(window).setText("changed")

        answers.queue.append(QtWidgets.QMessageBox.Discard)
        window._on_refresh_request()
        assert _name_input(window).text() == "one"
        assert not window._editor_widget.has_unsaved_changes()

        _name_input(window).setText("dirty")
        builder.nodes.pop("node_1")
        window.refresh()
        assert window._pages_widget.currentIndex() == EDITOR_PAGE
        assert _name_input(window).text() == "dirty"


class TestRenamedPlaceholder:
    def test_save_keeps_renamed_placeholder_and_host_event_refreshes(
        self, window, builder, monkeypatch
    ):
        from ayon_core.lib import emit_event

        _create_placeholders(window, "one")

        def rename_update(plugin, item, data):
            plugin.nodes.pop(item.scene_identifier)
            plugin.nodes["renamed"] = dict(data)

        monkeypatch.setattr(_Plugin, "update_placeholder", rename_update)
        window._on_save_confirmed("node_1", {"name": "renamed"})
        assert window._current_identifier == "renamed"
        assert (
            window._placeholders_widget.get_selected_identifier() == "renamed"
        )

        builder.nodes["renamed"]["name"] = "changed outside"
        emit_event("taskChanged", {})
        assert _name_input(window).text() == "changed outside"


class TestAsyncPreview:
    def test_stale_result_is_dropped(self, window, qtbot, monkeypatch):
        _create_placeholders(window, "one")
        editor = window._editor_widget
        calls = []

        def fake_dynamic_data(plugin_identifier, values):
            name = values.get("name")
            calls.append(name)
            time.sleep(0.2 if name == "one" else 0.02)
            return PlaceholderDynamicData(
                preview=PlaceholderPreview(title="Preview {}".format(name))
            )

        monkeypatch.setattr(
            window._controller,
            "get_placeholder_dynamic_data",
            fake_dynamic_data,
        )
        editor._last_dynamic_values = None
        editor._on_dynamic_timer()
        qtbot.wait(50)
        _name_input(window).setText("two")
        editor._on_dynamic_timer()
        _wait_for_dynamic_preview(qtbot, editor)

        assert editor._preview_widget._title_label.text() == "Preview two"
        assert "one" in calls and calls[-1] == "two"


class TestWindowSingleton:
    @pytest.fixture(autouse=True)
    def _reset_window_ref(self):
        from ayon_core.tools.workfile_template_build import lib

        lib._WINDOW_REF = None
        yield
        lib._WINDOW_REF = None

    def test_window_is_reused_and_recreated_after_close(self, qtbot, builder):
        from ayon_core.tools.workfile_template_build import (
            show_workfile_template_builder,
        )

        first = show_workfile_template_builder(builder)
        assert show_workfile_template_builder(builder) is first
        assert first.testAttribute(QtCore.Qt.WA_DeleteOnClose)
        first.close()
        qtbot.wait(100)

        second = show_workfile_template_builder(builder)
        assert second is not first
        second.close()
        qtbot.wait(100)


class TestDynamicEnumItems:
    def test_editor_and_enum_widget_sync_dynamic_items(
        self, window, qtbot, monkeypatch
    ):
        from ayon_core.tools.attribute_defs import AttributeDefinitionsWidget

        widget = AttributeDefinitionsWidget([
            attribute_definitions.EnumDef(
                "representation",
                label="Representation name",
                default="ma",
                items=[
                    {"label": "<Any>", "value": ""},
                    {"label": "abc", "value": "abc"},
                    {"label": "ma", "value": "ma"},
                ],
            )
        ])
        qtbot.addWidget(widget)
        widget.set_enum_items({
            "representation": [
                {"label": "<Any>", "value": ""},
                {"label": "ma", "value": "ma"},
                {"label": "usd", "value": "usd"},
            ]
        })
        assert widget.current_value()["representation"] == "ma"

        widget.set_enum_items({
            "representation": [
                {"label": "<Any>", "value": ""},
                {"label": "usd", "value": "usd"},
            ]
        })
        assert widget.current_value()["representation"] == ""

        monkeypatch.setattr(
            _Plugin,
            "get_placeholder_options",
            lambda self, options=None: [
                attribute_definitions.EnumDef(
                    "representation",
                    label="Representation name",
                    default="",
                    items=[{"label": "<Any>", "value": ""}],
                ),
            ],
        )
        window._on_create_request()
        editor = window._editor_widget
        editor._apply_dynamic_data(
            PlaceholderDynamicData(
                enum_items={
                    "representation": [
                        {"label": "<Any>", "value": ""},
                        {"label": "abc", "value": "abc"},
                    ]
                }
            )
        )
        combo = (
            editor._attrs_widget._widgets_by_key["representation"]._input_widget
        )
        assert [combo.itemData(i) for i in range(combo.count())] == ["", "abc"]


class TestCurrentFolderPresets:
    @staticmethod
    def _grouped(model):
        groups = []
        for r in range(model.rowCount()):
            g_idx = model.index(r, 0)
            children = [
                model.index(c, 0, g_idx).data()
                for c in range(model.rowCount(g_idx))
            ]
            groups.append((g_idx.data(), children))
        return groups

    def test_create_page_shows_presets_and_creates_immediately(
        self, window, builder, monkeypatch, qtbot
    ):
        preset = PlaceholderPreset(
            label="model (abc)",
            data={"name": "preset_model"},
            description="AbcLoader · 1 product",
            group="Current folder",
        )
        monkeypatch.setattr(
            _Plugin, "get_placeholder_presets", lambda self: [preset]
        )
        window._controller._preset_items_cache = None
        window._update_presets()

        guide = window._hint_widget
        assert not hasattr(guide, "_presets_section")
        assert not hasattr(guide, "_preset_buttons")

        cp = window._create_page
        qtbot.waitUntil(
            lambda: any(
                item.label == "model (abc)"
                for item in window._context_preset_items
            )
        )
        assert not hasattr(cp, "_configure_btn")
        assert self._grouped(cp._presets_model) == [
            ("Fake \u2014 Current folder", ["model (abc)"]),
            ("Other placeholders", ["Fake"]),
        ]
        assert not hasattr(
            window._placeholders_widget._create_btn, "_preset_items"
        )

        cp._create_btn.click()

        assert list(builder.nodes) == ["node_1"]
        assert builder.nodes["node_1"] == {"name": "preset_model"}

    def test_presets_refresh_on_context_change(
        self, window, monkeypatch, qtbot
    ):
        presets = []
        monkeypatch.setattr(
            _Plugin, "get_placeholder_presets", lambda self: list(presets)
        )
        window._controller._preset_items_cache = None
        window._update_presets()
        qtbot.waitUntil(lambda: window._preset_worker is None)
        assert window._context_preset_items == []

        presets.append(
            PlaceholderPreset(
                label="rig (ma)",
                data={"name": "preset_rig"},
                group="Current folder",
            )
        )
        window._controller.set_build_context("/shots/sh010", "rigging")

        cp = window._create_page
        qtbot.waitUntil(lambda: len(window._context_preset_items) == 1)
        assert self._grouped(cp._presets_model) == [
            ("Fake \u2014 Current folder", ["rig (ma)"]),
            ("Other placeholders", ["Fake"]),
        ]


class TestAutoSwitchRepresentation:
    def test_switching_product_base_type_switches_representation(
        self, window, qtbot, monkeypatch
    ):
        repres_by_type = {
            "model": ["abc"],
            "render": ["beauty"],
            "shared": ["beauty", "exr"],
            "empty": [],
        }

        def get_options(self, options=None):
            options = options or {}
            base_type = options.get("product_base_type", "model")
            repres = repres_by_type.get(base_type, [])
            return [
                attribute_definitions.EnumDef(
                    "product_base_type",
                    label="Product base type",
                    default=base_type,
                    items=["model", "render", "shared", "empty"],
                ),
                attribute_definitions.EnumDef(
                    "representation",
                    label="Representation name",
                    default=options.get("representation") or "abc",
                    items=[{"label": "<Any>", "value": ""}]
                    + [{"label": r, "value": r} for r in repres],
                ),
                attribute_definitions.EnumDef(
                    "loader",
                    label="Loader",
                    default="abc_loader",
                    items=["abc_loader", "exr_loader"],
                ),
            ]

        def get_enum_items(self, data, reset_invalid_representation=False):
            base_type = data.get("product_base_type") or "model"
            repres = repres_by_type.get(base_type, [])
            items = [{"label": "<Any>", "value": ""}] + [
                {"label": r, "value": r} for r in repres
            ]
            selected = data.get("representation") or ""
            if not reset_invalid_representation and selected and (
                selected not in repres
            ):
                items.append({"label": selected, "value": selected})
            eff = selected if selected in repres else ""
            if eff in ("beauty", "exr"):
                loaders = [{"label": "exr_loader", "value": "exr_loader"}]
            elif eff == "abc":
                loaders = [{"label": "abc_loader", "value": "abc_loader"}]
            else:
                loaders = [
                    {"label": "abc_loader", "value": "abc_loader"},
                    {"label": "exr_loader", "value": "exr_loader"},
                ]
            return {"representation": items, "loader": loaders}

        monkeypatch.setattr(_Plugin, "get_placeholder_options", get_options)
        monkeypatch.setattr(
            _Plugin, "get_placeholder_enum_items", get_enum_items
        )
        monkeypatch.setattr(
            _Plugin,
            "get_placeholder_preview",
            lambda self, data: PlaceholderPreview(
                title="Preview {}".format(
                    data.get("representation") or "<Any>"
                )
            ),
        )

        window._on_create_request()
        editor = window._editor_widget
        assert editor._attrs_widget.current_value()["representation"] == "abc"

        # Switching to "render" drops invalid "abc" and defaults to <Any>.
        editor._attrs_widget.set_value({"product_base_type": "render"})
        editor._on_dynamic_timer()
        _wait_for_dynamic_preview(qtbot, editor)
        assert editor._attrs_widget.current_value()["representation"] == ""
        repre_combo = (
            editor._attrs_widget.get_attr_widget("representation")._input_widget
        )
        assert [
            repre_combo.itemData(i) for i in range(repre_combo.count())
        ] == ["", "beauty"]
        assert editor._preview_widget._title_label.text() == "Preview <Any>"

        # Selecting "beauty" and switching to "shared" keeps valid "beauty".
        editor._attrs_widget.set_value({"representation": "beauty"})
        editor._attrs_widget.set_value({"product_base_type": "shared"})
        editor._on_dynamic_timer()
        _wait_for_dynamic_preview(qtbot, editor)
        assert (
            editor._attrs_widget.current_value()["representation"] == "beauty"
        )
        assert (
            editor._attrs_widget.current_value()["loader"] == "exr_loader"
        )
        assert editor._preview_widget._title_label.text() == "Preview beauty"

        # Switching to "empty" resets invalid "beauty" back to "<Any>" ("").
        editor._attrs_widget.set_value({"product_base_type": "empty"})
        editor._on_dynamic_timer()
        _wait_for_dynamic_preview(qtbot, editor)
        assert editor._attrs_widget.current_value()["representation"] == ""
        assert editor._preview_widget._title_label.text() == "Preview <Any>"


class TestDynamicLoaderOptions:
    def test_editor_renders_typed_loader_args_sub_fields(
        self, window, builder, qtbot, monkeypatch
    ):
        loader_option_defs = {
            "NoOptsLoader": [],
            "RichLoader": [
                attribute_definitions.NumberDef(
                    "count", label="Count", default=1, minimum=1, decimals=0
                ),
                attribute_definitions.EnumDef(
                    "mode",
                    label="Texture Mode",
                    items=[
                        {"label": "Texture", "value": "texture"},
                        {"label": "Projection", "value": "projection"},
                    ],
                    default="texture",
                ),
                attribute_definitions.BoolDef(
                    "clean_import", label="Clean import", default=False
                ),
            ],
        }

        def get_loader_defs(self, data):
            loader_name = data.get("loader") or "NoOptsLoader"
            return list(loader_option_defs.get(loader_name, []))

        def get_options(self, options=None):
            options = options or {}
            loader_name = options.get("loader") or "NoOptsLoader"
            return [
                attribute_definitions.EnumDef(
                    "loader",
                    label="Loader",
                    default=loader_name,
                    items=[
                        {"label": "No Opts", "value": "NoOptsLoader"},
                        {"label": "Rich", "value": "RichLoader"},
                    ],
                ),
                attribute_definitions.TextDef(
                    "loader_args",
                    label="Loader Arguments",
                    default=options.get("loader_args") or "",
                ),
            ]

        monkeypatch.setattr(_Plugin, "get_placeholder_options", get_options)
        monkeypatch.setattr(
            _Plugin,
            "get_placeholder_loader_option_defs",
            get_loader_defs,
        )

        # 1. Loader with no options hides sub-fields and disables raw TextDef.
        window._on_create_request()
        editor = window._editor_widget
        args_widget = editor._attrs_widget.get_attr_widget("loader_args")
        args_label = editor._attrs_widget._labels_by_id[
            args_widget.attr_def.id
        ]
        assert editor._loader_args_section.isHidden()
        assert not args_widget.isHidden()
        assert not args_label.isHidden()
        assert not args_widget.isEnabled()
        assert not args_label.isEnabled()

        # 2. Switching to RichLoader shows typed sub-fields & hides raw row.
        editor._attrs_widget.set_value({"loader": "RichLoader"})
        assert not editor._loader_args_section.isHidden()
        assert editor._loader_args_widget is not None
        assert args_widget.isHidden()
        assert args_label.isHidden()

        # Modifying multiple typed options serializes a combined dict literal.
        editor._loader_args_widget.set_value(
            {"count": 2, "clean_import": True}
        )
        assert editor.has_unsaved_changes()
        assert (
            wtb.PlaceholderLoadMixin.parse_loader_args(
                None, editor._attrs_widget.current_value()["loader_args"]
            )
            == {"count": 2, "clean_import": True}
        )

        # Switching back to NoOptsLoader clears args & hides sub-fields.
        editor._attrs_widget.set_value({"loader": "NoOptsLoader"})
        assert editor._loader_args_section.isHidden()
        assert editor._loader_args_widget is None
        assert not args_widget.isHidden()
        assert not args_widget.isEnabled()
        assert editor._attrs_widget.current_value()["loader_args"] == ""

        # 3. Saved placeholder with JSON double-quoted args opens cleanly,
        # preserves unknown extra keys, and tracks dirty/revert accurately.
        builder.nodes["node_saved"] = {
            "loader": "RichLoader",
            "loader_args": '{"count": 2, "mode": "projection", "extra": 9}',
        }
        window.refresh()
        window._placeholders_widget.select_identifier("node_saved")
        args_widget = editor._attrs_widget.get_attr_widget("loader_args")
        assert not editor._loader_args_section.isHidden()
        assert args_widget.isHidden()
        assert not editor.has_unsaved_changes()
        assert editor._loader_args_widget.current_value() == {
            "count": 2,
            "mode": "projection",
            "clean_import": False,
        }

        editor._loader_args_widget.set_value({"count": 3})
        assert editor.has_unsaved_changes()
        assert (
            wtb.PlaceholderLoadMixin.parse_loader_args(
                None, editor._attrs_widget.current_value()["loader_args"]
            )
            == {"count": 3, "mode": "projection", "extra": 9}
        )

        editor._loader_args_widget.set_value({"count": 2})
        assert not editor.has_unsaved_changes()

        editor._attrs_widget.set_value({"loader": "NoOptsLoader"})
        assert editor.has_unsaved_changes()
        assert editor._loader_args_section.isHidden()
        editor.revert_to_original()
        assert not editor.has_unsaved_changes()
        assert not editor._loader_args_section.isHidden()
        assert editor._loader_args_widget.current_value() == {
            "count": 2,
            "mode": "projection",
            "clean_import": False,
        }
        assert (
            editor._attrs_widget.current_value()["loader_args"]
            == '{"count": 2, "mode": "projection", "extra": 9}'
        )


class TestThreePageUI:
    def test_tabs_settings_no_add_create_columns_and_build_page(
        self, window, builder, qtbot, monkeypatch, answers
    ):
        from ayon_core.tools.workfile_template_build.abstract import (
            BuildContextItem,
        )
        from ayon_core.tools.workfile_template_build.ui.constants import (
            BUILD_VIEW_PAGE,
            CREATE_VIEW_PAGE,
            SETTINGS_VIEW_PAGE,
        )

        from ayon_core.ui.components import AYTabBar

        # Starts on Settings guide; nav tabs switch; Settings hides Add.
        assert isinstance(window._context_bar, AYTabBar)
        assert window._context_bar.current_tab() == "settings"
        assert window._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
        assert window._pages_widget.currentIndex() == HINT_PAGE
        assert not window._placeholders_widget._create_btn.isVisible()
        assert not window._hint_widget._pointer_widget.isVisible()
        assert window._hint_widget._go_to_create_btn.isVisible()
        assert not window._context_bar._execute_build_btn.isHidden()

        window._hint_widget._go_to_create_btn.click()
        assert window._view_stack.currentIndex() == CREATE_VIEW_PAGE
        assert window._context_bar.current_tab() == "create"

        # Create page uses a 2-column layout: grouped Create items (left)
        # and created placeholders (right).
        preset = PlaceholderPreset(
            label="camera (abc)",
            data={"name": "cam_preset"},
            description="AbcLoader · 1 product",
            group="Current folder",
        )
        monkeypatch.setattr(
            _Plugin, "get_placeholder_presets", lambda self: [preset]
        )
        window._controller._preset_items_cache = None
        window._update_presets()
        cp = window._create_page
        qtbot.waitUntil(lambda: len(window._context_preset_items) == 1)

        def _grouped(model):
            groups = []
            for r in range(model.rowCount()):
                g_idx = model.index(r, 0)
                children = [
                    model.index(c, 0, g_idx).data()
                    for c in range(model.rowCount(g_idx))
                ]
                groups.append((g_idx.data(), children))
            return groups

        assert cp._splitter.count() == 2
        assert not hasattr(cp, "_configure_btn")
        groups = _grouped(cp._presets_model)
        assert all(children for _label, children in groups)
        assert groups[0] == (
            "Fake \u2014 Current folder",
            ["camera (abc)"],
        )
        assert groups[1] == ("Other placeholders", ["Fake"])

        # Recursive filtering keeps matching group header and hides others.
        cp._presets_filter.setText("camera")
        assert _grouped(cp._presets_proxy) == [
            ("Fake \u2014 Current folder", ["camera (abc)"])
        ]
        assert cp._presets_count_label.text() == "1 of 2"
        cp._presets_filter.setText("")

        # Empty Create page shows guide on the right instead of blank list.
        assert cp._created_stack.currentWidget() is cp._created_guide
        assert not cp._created_guide._go_to_create_btn.isVisible()

        # Clicking Create creates immediately without leaving Create page.
        cp._create_btn.click()
        assert window._view_stack.currentIndex() == CREATE_VIEW_PAGE
        assert list(builder.nodes) == ["node_1"]
        assert cp._created_placeholders._model.rowCount() == 1
        assert cp._created_stack.currentWidget() is cp._created_list_panel

        # Double-clicking / Edit Settings jumps to Settings editor.
        cp._created_placeholders.select_identifier("node_1")
        cp._edit_settings_btn.click()
        assert window._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
        assert window._pages_widget.currentIndex() == EDITOR_PAGE

        # Build page displays folder & task types, switches context, and
        # removes all loaded assets.
        window._context_bar._build_page_btn.click()
        assert window._view_stack.currentIndex() == BUILD_VIEW_PAGE
        assert window._context_bar.current_tab() == "build"
        assert window._context_bar._execute_build_btn.isHidden()

        bp = window._template_build_page
        bp.set_build_context(
            BuildContextItem(
                folder_path="/assets/hero",
                task_name="lookdev",
                folder_type="Asset",
                task_type="Lookdev",
            )
        )
        assert "Folder type: Asset" in bp._context_types_label.text()
        assert "Task type: Lookdev" in bp._context_types_label.text()

        removed = []
        monkeypatch.setattr(
            window._controller, "supports_remove_loaded_assets", lambda: True
        )
        monkeypatch.setattr(
            window._controller, "get_loaded_containers_count", lambda: 2
        )
        monkeypatch.setattr(
            window._controller,
            "remove_loaded_assets",
            lambda: removed.append(True) or ActionResult(success=True),
        )
        window._update_loaded_assets_state()
        assert bp._remove_loaded_btn.isEnabled()
        assert "2 loaded assets" in bp._loaded_assets_label.text()

        # Disabled Build buttons show only the reason in their tooltip.
        bp.set_template_path(None)
        reason = "No template is set in settings for the context."
        assert bp._open_template_btn.toolTip() == reason
        assert bp._build_template_btn.toolTip() == reason

        # Context reset button uses the crosshair icon.
        assert window._context_bar._reset_btn._icon == "my_location"

        answers.queue.append(QtWidgets.QMessageBox.Yes)
        bp._remove_loaded_btn.click()
        assert removed == [True]

    def test_custom_row_opens_blank_editor_and_disables_configure(
        self, window, qtbot, monkeypatch
    ):
        from ayon_core.tools.workfile_template_build.ui.constants import (
            CREATE_VIEW_PAGE,
            SETTINGS_VIEW_PAGE,
        )

        monkeypatch.setattr(
            _Plugin, "get_placeholder_presets", lambda self: []
        )
        window._controller._preset_items_cache = None
        window._update_presets()
        qtbot.waitUntil(lambda: window._preset_worker is None)

        cp = window._create_page

        def _grouped(model):
            groups = []
            for r in range(model.rowCount()):
                g_idx = model.index(r, 0)
                children = [
                    model.index(c, 0, g_idx).data()
                    for c in range(model.rowCount(g_idx))
                ]
                groups.append((g_idx.data(), children))
            return groups

        # Plugin with a blank Default preset (data={}) must not get a
        # redundant Custom row AND must still open create mode so creation-time
        # options (e.g. Run Python Script nodetype) can be chosen first.
        assert _grouped(cp._presets_model) == [
            ("Other placeholders", ["Fake"])
        ]
        assert cp._create_btn.isEnabled()
        assert cp._create_btn.text() == "Create..."
        cp._create_btn.click()
        assert window._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
        assert window._pages_widget.currentIndex() == EDITOR_PAGE
        assert window._editor_widget.is_create_mode()

        window._on_create_cancelled()
        window.set_current_page(CREATE_VIEW_PAGE)

        # Plugin without a blank Default preset gets a Custom row under
        # "Other placeholders" (no empty groups shown).
        monkeypatch.setattr(
            window._controller, "get_default_preset_items", lambda: []
        )
        window._update_presets()
        qtbot.waitUntil(lambda: window._preset_worker is None)
        assert _grouped(cp._presets_model) == [
            ("Other placeholders", ["Custom Fake..."])
        ]
        assert cp._create_btn.isEnabled()
        assert cp._create_btn.text() == "Create..."
        assert not hasattr(cp, "_configure_btn")

        cp._create_btn.click()
        assert window._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
        assert window._pages_widget.currentIndex() == EDITOR_PAGE
        assert window._editor_widget.is_create_mode()

    def test_shared_status_bar_visible_across_all_pages(self, window):
        from ayon_core.tools.workfile_template_build.ui.constants import (
            BUILD_VIEW_PAGE,
            CREATE_VIEW_PAGE,
            SETTINGS_VIEW_PAGE,
        )

        assert window._status_bar.parent() is window
        assert window._status_bar.isHidden()

        window._set_status_text("Created 'model (abc)'")
        for page in (CREATE_VIEW_PAGE, SETTINGS_VIEW_PAGE, BUILD_VIEW_PAGE):
            window.set_current_page(page)
            assert not window._status_bar.isHidden()
            assert not window._build_status_btn.isHidden()

        window._set_busy(True, "Working...")
        assert not window._status_bar.isHidden()
        assert not window._build_progress_bar.isHidden()
        window._set_busy(False)
        assert window._build_progress_bar.isHidden()
        assert not window._status_bar.isHidden()

    def test_context_bar_visible_on_all_pages_and_synced(self, window):
        from ayon_core.tools.workfile_template_build.ui.constants import (
            BUILD_VIEW_PAGE,
            CREATE_VIEW_PAGE,
            SETTINGS_VIEW_PAGE,
        )

        window.set_current_page(CREATE_VIEW_PAGE)
        assert not window._context_bar._context_btn.isHidden()
        window.set_current_page(SETTINGS_VIEW_PAGE)
        assert not window._context_bar._context_btn.isHidden()
        window.set_current_page(BUILD_VIEW_PAGE)
        assert not window._context_bar._context_btn.isHidden()
        assert window._context_bar._reset_btn.isHidden()

        window._controller.set_build_context("/shots/sh020", "lighting")
        assert not window._context_bar._reset_btn.isHidden()
        window.set_current_page(CREATE_VIEW_PAGE)
        assert not window._context_bar._context_btn.isHidden()
        assert not window._context_bar._reset_btn.isHidden()

    def test_transient_status_clears_on_workfile_change_and_no_report(
        self, window, monkeypatch
    ):
        workfile = {"name": "a.ma"}
        monkeypatch.setattr(
            window._controller,
            "get_workfile_name",
            lambda: workfile["name"],
        )
        window.refresh()
        window._set_status_text("Created 'model (abc)'")
        assert not window._status_bar.isHidden()
        assert not window._status_has_report

        window._on_show_build_report()
        assert getattr(window, "_build_report_dialog", None) is None

        workfile["name"] = "b.ma"
        window.refresh()
        assert window._status_bar.isHidden()
        assert window._build_status_btn.text() == ""

    def test_no_starter_presets_and_selection_preserved_on_async_load(
        self, window, qtbot, monkeypatch
    ):
        context_presets = [
            PlaceholderPresetItem(
                plugin_identifier="fake",
                plugin_label="Fake",
                label="model (abc)",
                data={
                    "builder_type": "context_folder",
                    "product_base_type": "model",
                    "representation": "abc",
                },
                group="Current folder",
            ),
            PlaceholderPresetItem(
                plugin_identifier="fake",
                plugin_label="Fake",
                label="rig (ma)",
                data={
                    "builder_type": "context_folder",
                    "product_base_type": "rig",
                    "representation": "ma",
                },
                group="Current folder",
            ),
        ]
        default_presets = [
            PlaceholderPresetItem(
                plugin_identifier="fake",
                plugin_label="Fake",
                label="model (Current folder)",
                data={
                    "builder_type": "context_folder",
                    "product_base_type": "model",
                    "representation": "",
                },
                group="Default",
            ),
        ]
        monkeypatch.setattr(
            window._controller,
            "get_default_preset_items",
            lambda: list(default_presets),
        )

        def _grouped(model):
            groups = []
            for r in range(model.rowCount()):
                g_idx = model.index(r, 0)
                children = [
                    model.index(c, 0, g_idx).data()
                    for c in range(model.rowCount(g_idx))
                ]
                groups.append((g_idx.data(), children))
            return groups

        cp = window._create_page
        window._context_preset_items = []
        window._sync_create_page_presets()
        # Non-blank Default presets are ignored (no Starter presets group).
        assert _grouped(cp._presets_proxy) == [
            ("Other placeholders", ["Custom Fake..."]),
        ]

        window._create_page.set_presets_loading(True)
        assert not cp._presets_loading_label.isHidden()
        window._on_presets_loaded(window._preset_generation, context_presets)
        assert cp._presets_loading_label.isHidden()

        assert _grouped(cp._presets_model) == [
            (
                "Fake \u2014 Current folder",
                ["model (abc)", "rig (ma)"],
            ),
            ("Other placeholders", ["Custom Fake..."]),
        ]
        rig_idx = cp._presets_proxy.index(1, 0, cp._presets_proxy.index(0, 0))
        cp._presets_view.setCurrentIndex(rig_idx)
        window._on_presets_loaded(window._preset_generation, context_presets)
        assert cp._presets_view.currentIndex().data() == "rig (ma)"

    def test_switching_page_guards_unsaved_changes_and_pending_create(
        self, window, answers
    ):
        from ayon_core.tools.workfile_template_build.ui.constants import (
            CREATE_VIEW_PAGE,
            SETTINGS_VIEW_PAGE,
        )

        window._on_create_request("fake")
        assert window._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
        assert window._editor_widget.is_create_mode()
        window._editor_widget._attrs_widget.set_value({"name": "draft"})
        assert window._editor_widget.has_unsaved_changes()

        # Cancel keeps user on Settings with pending draft intact.
        answers.queue.append(QtWidgets.QMessageBox.Cancel)
        window.set_current_page(CREATE_VIEW_PAGE)
        assert window._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
        assert window._context_bar._settings_page_btn.isChecked()
        assert window._editor_widget.is_create_mode()

        # Discard switches to Create and clears pending create mode.
        answers.queue.append(QtWidgets.QMessageBox.Discard)
        window.set_current_page(CREATE_VIEW_PAGE)
        assert window._view_stack.currentIndex() == CREATE_VIEW_PAGE
        assert window._pages_widget.currentIndex() == HINT_PAGE
        assert not window._editor_widget.has_unsaved_changes()
        assert window._placeholders_widget._pending_plugin_item is None
