"""Tests for the Browser double click and space bar default actions."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from qtpy import QtCore, QtGui

from ayon_core.tools.browser.abstract import ActionItem, LoadersGrouping
from ayon_core.tools.browser.models.actions import (
    LOADER_PLUGIN_ID,
    LoaderActionsModel,
    find_action_item_by_name,
)
from ayon_core.tools.browser.ui.browser_widget import BrowserWidget


def _action_item(
    identifier: str,
    label: str,
    group_label: str | None = None,
    order: int = 0,
    data: dict[str, Any] | None = None,
) -> ActionItem:
    return ActionItem(
        identifier,
        label=label,
        group_label=group_label,
        icon=None,
        tooltip=None,
        order=order,
        data=data,
        options=None,
        alternative_launch_items=[],
    )


def _make_action_items() -> list[ActionItem]:
    """Action items as the model gives them with grouped loaders."""
    return [
        _action_item("core.open-file", "h264", "Open file", order=30),
        _action_item("core.open-file", "exr", "Open file", order=30),
        _action_item(
            LOADER_PLUGIN_ID,
            "exr",
            "Load image",
            order=10,
            data={"loader": "LoadImage"},
        ),
        _action_item("core.copy-file", "Copy file path", order=20),
    ]


@pytest.mark.parametrize(
    "name, expected_label",
    [
        # Group label uses the first item in the context menu order
        ("Open file", "Open file / exr"),
        ("open FILE ", "Open file / exr"),
        ("Open file / h264", "Open file / h264"),
        ("core.open-file", "Open file / exr"),
        ("Copy file path", "Copy file path"),
        # Loader entries match the grouped and the ungrouped menu label
        ("Load image", "Load image / exr"),
        ("Load image / exr", "Load image / exr"),
        ("Load image (exr)", "Load image / exr"),
        ("LoadImage", "Load image / exr"),
        # The label of a submenu entry alone is ambiguous
        ("exr", None),
        ("Open file (exr)", None),
        ("Missing action", None),
        ("", None),
        # Internal identifier shared by all loader plugins
        (LOADER_PLUGIN_ID, None),
    ],
)
def test_find_action_item_by_name(
    name: str, expected_label: str | None
) -> None:
    item = find_action_item_by_name(_make_action_items(), name)
    label = None if item is None else item.full_label
    assert label == expected_label


DEFAULT_PROFILE = {
    "host_names": [],
    "task_types": [],
    "task_names": [],
    "product_base_types": [],
    "double_click_actions": [],
    "spacebar_actions": ["Open file"],
}
RENDER_PROFILE = {
    "host_names": ["maya"],
    "task_types": [],
    "task_names": [],
    "product_base_types": ["render"],
    "double_click_actions": ["Load model"],
    "spacebar_actions": [],
}


FOLDER_TASKS = [
    SimpleNamespace(name="lighting", task_type="Lighting"),
    SimpleNamespace(name="comp", task_type="Compositing"),
]


class FakeController:
    """Provide settings and context to the model and collect its events."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.profiles: list[dict[str, Any]] = [DEFAULT_PROFILE]
        self.host_name = ""
        # Task the tool runs in
        self.task_name: str | None = None

    def get_host_name(self) -> str:
        return self.host_name

    def get_current_context(self) -> dict[str, str | None]:
        return {
            "project_name": "demo",
            "folder_id": "f1",
            "task_name": self.task_name,
        }

    def get_task_items(
        self,
        project_name: str,
        folder_ids: list[str],
        sender: str | None = None,
    ) -> list[SimpleNamespace]:
        assert (project_name, folder_ids) == ("demo", ["f1"])
        return FOLDER_TASKS

    def get_project_settings(self, project_name: str) -> dict[str, Any]:
        browser_settings = {"default_action_profiles": self.profiles}
        return {"core": {"tools": {"browser": browser_settings}}}

    def emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> None:
        self.events.append((topic, data or {}))


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> LoaderActionsModel:
    model = LoaderActionsModel(FakeController())
    contexts = {
        "v1": {
            "product": {"productBaseType": "render", "productType": "x"},
            "version": {"id": "v1", "taskId": "t1"},
        },
        "v2": {
            "product": {"productBaseType": "model", "productType": "model"},
            "version": {"id": "v2", "taskId": None},
        },
    }
    monkeypatch.setattr(
        model,
        "_contexts_for_versions",
        lambda _project_name, version_ids: (
            {
                version_id: contexts[version_id]
                for version_id in version_ids
                if version_id in contexts
            },
            {},
        ),
    )

    def _get_action_items(
        project_name: str,
        entity_ids: list[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        # Names in settings must not depend on the user's menu grouping
        assert loaders_grouping is LoadersGrouping.GROUPED
        return _make_action_items()

    monkeypatch.setattr(model, "_get_action_items", _get_action_items)
    return model


def test_default_profile_spacebar_opens_file(
    model: LoaderActionsModel,
) -> None:
    action = model.get_default_action("demo", "v1", "spacebar")
    assert action is not None
    assert action.names == ["Open file"]
    assert action.item is not None
    assert action.item.full_label == "Open file / exr"

    # Double click is not set in the default profile
    assert model.get_default_action("demo", "v1", "double_click") is None


def test_no_profiles_in_settings(model: LoaderActionsModel) -> None:
    model._controller.profiles = []
    assert model.get_default_action("demo", "v1", "spacebar") is None


def test_more_specific_profile_is_used(model: LoaderActionsModel) -> None:
    controller = model._controller
    controller.profiles = [DEFAULT_PROFILE, RENDER_PROFILE]
    controller.host_name = "maya"

    action = model.get_default_action("demo", "v1", "double_click")
    assert action is not None
    # The action is set but no available action item has that name
    assert action.names == ["Load model"]
    assert action.item is None
    assert model.get_default_action("demo", "v1", "spacebar") is None

    # Other host, no host (tray) and other product base type use
    #   the default profile
    for version_id, host_name in (
        ("v1", "nuke"),
        ("v1", ""),
        ("v2", "maya"),
    ):
        controller.host_name = host_name
        action = model.get_default_action("demo", version_id, "spacebar")
        assert action is not None
        assert action.names == ["Open file"]


@pytest.mark.parametrize(
    "host_name, expected_names",
    [
        ("", ["Copy file path"]),
        ("maya", ["Open file"]),
    ],
)
def test_profile_for_no_host(
    model: LoaderActionsModel,
    host_name: str,
    expected_names: list[str],
) -> None:
    """Profile with an empty host name targets tray, with no host."""
    tray_profile = dict(
        DEFAULT_PROFILE,
        host_names=[""],
        spacebar_actions=["Copy file path"],
    )
    model._controller.profiles = [DEFAULT_PROFILE, tray_profile]
    model._controller.host_name = host_name

    action = model.get_default_action("demo", "v1", "spacebar")
    assert action is not None
    assert action.names == expected_names


@pytest.mark.parametrize(
    "names, expected_label",
    [
        (["Open file / exr", "Open file", "Copy file path"], "exr"),
        (["Open file / mov", "Open file", "Copy file path"], "exr"),
        (["Open file / mov", "Copy file path", "Open file"], "Copy file path"),
        (["Open file / mov", " "], None),
    ],
)
def test_actions_order_of_preference(
    model: LoaderActionsModel,
    names: list[str],
    expected_label: str | None,
) -> None:
    model._controller.profiles = [
        dict(DEFAULT_PROFILE, spacebar_actions=names)
    ]
    action = model.get_default_action("demo", "v1", "spacebar")
    assert action is not None
    label = None if action.item is None else action.item.label
    assert label == expected_label


@pytest.mark.parametrize(
    "task_name, profile_filter, matches",
    [
        ("lighting", {"task_names": ["lighting"]}, True),
        ("lighting", {"task_types": ["Lighting"]}, True),
        ("comp", {"task_names": ["lighting"]}, False),
        ("comp", {"task_types": ["Lighting"]}, False),
        # No task, e.g. in tray
        (None, {"task_names": ["lighting"]}, False),
        (None, {"task_types": ["Lighting"]}, False),
        (None, {}, True),
    ],
)
def test_task_filters_match_current_task(
    model: LoaderActionsModel,
    task_name: str | None,
    profile_filter: dict[str, list[str]],
    matches: bool,
) -> None:
    """Task filters match the task the tool runs in, not the version's."""
    model._controller.profiles = [dict(DEFAULT_PROFILE, **profile_filter)]
    model._controller.task_name = task_name
    # Version 'v1' has a task, 'v2' has none
    for version_id in ("v1", "v2"):
        action = model.get_default_action("demo", version_id, "spacebar")
        assert (action is not None) is matches


def test_unknown_version_has_no_default_action(
    model: LoaderActionsModel,
) -> None:
    assert model.get_default_action("demo", "missing", "spacebar") is None


def test_trigger_default_action_emits_event_and_triggers(
    model: LoaderActionsModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    triggered: list[dict[str, Any]] = []
    monkeypatch.setattr(
        model, "trigger_action_item", lambda **kwargs: triggered.append(kwargs)
    )
    events = model._controller.events

    # No action set for the trigger, the UI handles it on its own
    assert not model.trigger_default_action("demo", "v1", "double_click")
    assert not events
    assert not triggered

    assert model.trigger_default_action("demo", "v1", "spacebar")
    assert events == [(
        "default_action.triggered",
        {
            "project_name": "demo",
            "version_id": "v1",
            "trigger": "spacebar",
            "action_names": ["Open file"],
            "action_label": "Open file / exr",
        },
    )]
    assert len(triggered) == 1
    assert triggered[0]["identifier"] == "core.open-file"
    assert triggered[0]["selected_ids"] == ["v1"]
    assert triggered[0]["selected_entity_type"] == "version"
    assert triggered[0]["alternative_identifier"] is None


def test_trigger_unavailable_default_action_only_emits_event(
    model: LoaderActionsModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    triggered: list[dict[str, Any]] = []
    monkeypatch.setattr(
        model, "trigger_action_item", lambda **kwargs: triggered.append(kwargs)
    )
    model._controller.profiles = [
        dict(DEFAULT_PROFILE, spacebar_actions=["Missing action"])
    ]

    assert model.trigger_default_action("demo", "v1", "spacebar")
    topic, data = model._controller.events[-1]
    assert topic == "default_action.triggered"
    assert data["action_names"] == ["Missing action"]
    assert data["action_label"] is None
    assert not triggered


class BrowserWidgetStub:
    """Run the double click handling of 'BrowserWidget' on its own."""

    _get_index_row = staticmethod(BrowserWidget._get_index_row)
    _get_row_version_id = staticmethod(BrowserWidget._get_row_version_id)
    _is_versions_group_row = staticmethod(
        BrowserWidget._is_versions_group_row
    )
    _get_focused_version_id = BrowserWidget._get_focused_version_id
    _on_double_click = BrowserWidget._on_double_click
    eventFilter = BrowserWidget.eventFilter

    def __init__(self) -> None:
        self.triggered: list[tuple[str | None, str]] = []
        self.selected_rows: list[dict[str, Any]] = []
        self._table = SimpleNamespace(active_view=object())

    def _get_selected_rows(self) -> list[dict[str, Any]]:
        return self.selected_rows

    def _trigger_default_action(
        self, version_id: str | None, trigger: str
    ) -> bool:
        self.triggered.append((version_id, trigger))
        return True


@pytest.mark.parametrize(
    "row_dict, expected",
    [
        ({"id": "v1", "entityType": "Version"}, [("v1", "double_click")]),
        # Row of a version in a folder hierarchy
        (
            {"id": "f1:v1", "_version_id": "v1", "entityType": "Version"},
            [("v1", "double_click")],
        ),
        # Folders have no version to act on
        ({"id": "f1", "entityType": "Folder"}, [(None, "double_click")]),
        # Group headers expand or collapse on double click
        (
            {
                "id": "grp:product:p1",
                "_product_id": "p1",
                "_version_id": "v1",
                "_action_version_id": "hero1",
            },
            [],
        ),
        ({"id": "grp:status:Approved"}, []),
    ],
)
def test_double_click_row(
    qtbot, row_dict: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    model = QtGui.QStandardItemModel()
    item = QtGui.QStandardItem()
    item.setData(row_dict, QtCore.Qt.ItemDataRole.UserRole)
    model.appendRow([item, QtGui.QStandardItem()])
    widget = BrowserWidgetStub()

    # Any column of the row can be double clicked
    widget._on_double_click(model.index(0, 1))

    assert widget.triggered == expected


VERSION_ROW = {"id": "v1", "entityType": "Version"}
PRODUCT_HEADER_ROW = {
    "id": "grp:product:p1",
    "_product_id": "p1",
    "_product_ids": ["p1"],
    "_version_id": "v1",
    "_action_version_id": "hero1",
}
MERGED_PRODUCT_HEADER_ROW = {
    "id": "grp:product:renderMain",
    "_product_ids": ["p1", "p2"],
    "_version_id": "v1",
}


@pytest.mark.parametrize(
    "selected_rows, expected",
    [
        ([VERSION_ROW], "v1"),
        # Product header acts on its featured version, hero if featured
        ([PRODUCT_HEADER_ROW], "hero1"),
        # Header of products in more folders has no single version
        ([MERGED_PRODUCT_HEADER_ROW], None),
        # The current row does not count when it is not selected
        ([], None),
        ([VERSION_ROW, {"id": "v2", "entityType": "Version"}], None),
        ([VERSION_ROW, PRODUCT_HEADER_ROW], None),
    ],
)
def test_focused_version_id(
    selected_rows: list[dict[str, Any]], expected: str | None
) -> None:
    widget = BrowserWidgetStub()
    widget.selected_rows = selected_rows

    assert widget._get_focused_version_id() == expected


def _space_event(
    event_type: QtCore.QEvent.Type,
    modifiers: QtCore.Qt.KeyboardModifier = (
        QtCore.Qt.KeyboardModifier.NoModifier
    ),
    autorepeat: bool = False,
) -> QtGui.QKeyEvent:
    event = QtGui.QKeyEvent(
        event_type, QtCore.Qt.Key.Key_Space, modifiers, " ", autorepeat
    )
    event.ignore()
    return event


def test_space_bar_is_taken_by_the_view(qtbot) -> None:
    widget = BrowserWidgetStub()
    view = widget._table.active_view
    shortcut_override = QtCore.QEvent.Type.ShortcutOverride
    key_press = QtCore.QEvent.Type.KeyPress

    # Also without a version to act on, the host must not get the key
    override = _space_event(shortcut_override)
    assert widget.eventFilter(view, override)
    assert override.isAccepted()
    assert widget.eventFilter(view, _space_event(key_press))
    assert widget.triggered == [(None, "spacebar")]

    widget.selected_rows = [VERSION_ROW]
    assert widget.eventFilter(view, _space_event(key_press))
    # Holding the key down does not run the action again
    assert widget.eventFilter(view, _space_event(key_press, autorepeat=True))
    assert widget.triggered == [(None, "spacebar"), ("v1", "spacebar")]
