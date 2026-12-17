"""Launcher caches are reset by AYON server events, not by a timer."""
from __future__ import annotations

import ayon_api
import pytest

from ayon_core.tools.common_models import settings as settings_model
from ayon_core.tools.common_models import websocket as ws_model
from ayon_core.tools.launcher.control import BaseLauncherController


class FakeConnection:
    access_token = "token"


@pytest.fixture
def event_hub(monkeypatch):
    hub = ws_model.EventHub(FakeConnection())
    monkeypatch.setattr(hub, "start", lambda: None)
    monkeypatch.setattr(ws_model._GlobalContext, "event_hub", hub)
    return hub


@pytest.fixture
def queries(monkeypatch) -> list[tuple[str, str]]:
    queries = []

    def get_project_settings(project_name):
        queries.append(("settings", project_name))
        return {}

    def get_rest_project(project_name):
        queries.append(("project", project_name))
        return {"name": project_name}

    monkeypatch.setattr(
        settings_model, "get_project_settings", get_project_settings
    )
    monkeypatch.setattr(ayon_api, "get_rest_project", get_rest_project)
    return queries


def _get_cached_data(controller: BaseLauncherController) -> None:
    controller.get_project_settings("demo")
    controller.get_project_entity("demo")


@pytest.mark.unit
def test_server_events_reset_settings_and_project(event_hub, queries):
    controller = BaseLauncherController()
    controller.process_server_events()
    _get_cached_data(controller)
    _get_cached_data(controller)
    assert queries == [("settings", "demo"), ("project", "demo")]

    event_hub.emit_event(ws_model.Event("settings.changed"))
    controller.process_server_events()
    _get_cached_data(controller)
    assert queries[2:] == [("settings", "demo")]

    event_hub.emit_event(
        ws_model.Event("entity.project.changed", project_name="demo")
    )
    controller.process_server_events()
    _get_cached_data(controller)
    assert queries[3:] == [("project", "demo")]


@pytest.mark.unit
def test_other_server_events_keep_caches(event_hub, queries):
    controller = BaseLauncherController()
    controller.process_server_events()
    _get_cached_data(controller)

    event_hub.emit_event(ws_model.Event("entity.folder.changed"))
    controller.process_server_events()
    _get_cached_data(controller)
    assert queries == [("settings", "demo"), ("project", "demo")]


@pytest.mark.unit
def test_headless_controller_does_not_connect(monkeypatch):
    hub = ws_model.EventHub(FakeConnection())
    started = []
    monkeypatch.setattr(hub, "start", lambda: started.append(True))
    monkeypatch.setattr(ws_model._GlobalContext, "event_hub", hub)

    BaseLauncherController()
    assert started == []
