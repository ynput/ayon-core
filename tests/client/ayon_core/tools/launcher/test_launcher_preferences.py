"""Preferences of the Launcher stored on this machine."""
from __future__ import annotations

import time

import pytest

from ayon_core.lib import (
    JSONSettingRegistry,
    LocalPreferences,
    get_launcher_local_dir,
)
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.tools.common_models import ProjectItem
from ayon_core.tools.launcher.control import BaseLauncherController


@pytest.fixture
def local_dir(tmp_path_factory, monkeypatch) -> str:
    # 'tmp_path' of pytest-ayon is shared by the whole session
    tmp_path = tmp_path_factory.mktemp("local_dir")
    monkeypatch.setenv("AYON_LAUNCHER_LOCAL_DIR", str(tmp_path))
    return str(tmp_path)


@pytest.mark.unit
def test_grouped_hosts_of_previous_versions_are_used(local_dir):
    # What the Launcher stored before it used local preferences
    registry = JSONSettingRegistry("launcher", get_launcher_local_dir("tools"))
    registry.set_item("grouped_hosts", '["maya", null]')

    controller = BaseLauncherController()
    assert controller.get_grouped_host_names() == ["maya", None]

    controller.set_grouped_host_names(["nuke"])
    assert BaseLauncherController().get_grouped_host_names() == ["nuke"]
    # The registry is left as it was, for older versions of core
    registry = JSONSettingRegistry("launcher", get_launcher_local_dir("tools"))
    assert registry.get_item("grouped_hosts") == '["maya", null]'


def _wait_for_last_context(expected) -> None:
    """Context is stored in a background thread."""
    end = time.monotonic() + 5
    preferences = LocalPreferences("launcher")
    while preferences.get_item("last_context", default=None) != expected:
        assert time.monotonic() < end, "Last context was not stored"
        time.sleep(0.01)


def _create_controller(monkeypatch, project_names) -> BaseLauncherController:
    controller = BaseLauncherController()
    project_items = [
        ProjectItem(name, True, False, MaterialSymbolsIcon("map"))
        for name in project_names
    ]
    monkeypatch.setattr(
        controller._projects_model,
        "get_project_items",
        lambda sender: project_items,
    )
    return controller


@pytest.mark.unit
def test_last_context_is_restored(local_dir, monkeypatch):
    controller = _create_controller(monkeypatch, ["demo"])
    assert not controller.restore_last_context()

    controller.set_selected_project("demo")
    controller.set_selected_folder("folder-id")
    controller.set_selected_task("task-id", "layout")
    expected = {
        "project_name": "demo",
        "folder_id": "folder-id",
        "task_name": "layout",
    }
    _wait_for_last_context(expected)

    controller = _create_controller(monkeypatch, ["demo"])
    # Widgets deselect on start, that doesn't replace the stored context
    controller.set_selected_folder(None)
    controller.set_selected_task(None, None)
    changes = []
    # Event system keeps only a weak reference to the callback
    on_change = changes.append
    controller.register_event_callback(
        "expected_selection_changed", on_change
    )

    assert controller.restore_last_context()
    # The UI selects the context, like a recent action's context
    assert changes
    assert controller.get_selected_project_name() is None
    data = controller.get_expected_selection_data()
    assert data["project"] == {
        "name": "demo", "current": True, "selected": False
    }
    assert data["folder"]["id"] == "folder-id"
    assert data["task"]["name"] == "layout"

    # As the window does, then folder and task follow once loaded
    controller.set_selected_project("demo")
    controller.expected_project_selected("demo")
    data = controller.get_expected_selection_data()
    assert data["folder"] == {
        "id": "folder-id", "current": True, "selected": False
    }


@pytest.mark.unit
def test_last_context_of_unavailable_project(local_dir, monkeypatch):
    controller = _create_controller(monkeypatch, ["demo"])
    controller.set_selected_project("demo")
    _wait_for_last_context(
        {"project_name": "demo", "folder_id": None, "task_name": None}
    )

    controller = _create_controller(monkeypatch, ["other"])
    assert not controller.restore_last_context()
    assert controller.get_selected_project_name() is None
