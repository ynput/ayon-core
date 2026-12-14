"""Tests for 'PreferencesModel'."""
from __future__ import annotations

import copy
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

import ayon_api
import pytest

from ayon_core.lib import local_settings
from ayon_core.tools.common_models import PreferencesModel

KEY = "io.ynput.core.tests"


class FakeResponse:
    def __init__(self, status_code: int, data: dict | None = None):
        self.status_code = status_code
        self.data = data or {}
        self.detail = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300


class FakeServer:
    """Global preferences API of AYON server.

    Args:
        status_code: Status code of every request, e.g. 404 of a server
            without the preferences API.

    """
    def __init__(self, status_code: int | None = None) -> None:
        self.status_code = status_code
        self.preferences: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str, Any]] = []
        # Holds back requests until set
        self.release = threading.Event()
        self.release.set()

    def raw_get(self, endpoint: str, **kwargs) -> FakeResponse:
        return self._handle("get", endpoint, kwargs)

    def raw_patch(self, endpoint: str, **kwargs) -> FakeResponse:
        return self._handle("patch", endpoint, kwargs)

    def _handle(self, method: str, endpoint: str, kwargs) -> FakeResponse:
        self.release.wait(10)
        parsed = urlparse(endpoint)
        body = copy.deepcopy(kwargs.get("json"))
        self.calls.append((method, parsed.path, body))
        if self.status_code is not None:
            return FakeResponse(self.status_code)
        if method == "get":
            prefix = parse_qs(parsed.query)["key_prefix"][0]
            return FakeResponse(200, {"preferences": [
                {"key": key, "data": copy.deepcopy(data)}
                for key, data in self.preferences.items()
                if key.startswith(prefix)
            ]})
        key = parsed.path.split("/", 1)[1]
        self.preferences.setdefault(key, {}).update(body)
        return FakeResponse(204)


@pytest.fixture
def server(monkeypatch) -> FakeServer:
    server = FakeServer()
    monkeypatch.setattr(
        ayon_api, "get_base_url", lambda: "http://ayon.server"
    )
    monkeypatch.setattr(local_settings._ServerSupport, "by_url", {})
    monkeypatch.setattr(ayon_api, "raw_get", server.raw_get)
    monkeypatch.setattr(ayon_api, "raw_patch", server.raw_patch)
    return server


def wait_for_changes(model: PreferencesModel) -> None:
    model._executor.shutdown(wait=True)


def test_preferences_are_received_with_one_request(server):
    server.preferences[KEY] = {
        "folders": {"thumbnails": False},
        "my_tasks": True,
    }
    model = PreferencesModel()

    assert model.get_item(KEY, "folders") == {"thumbnails": False}
    assert model.get_item(KEY, "my_tasks") is True
    assert model.get_item(KEY, "tasks") is None
    assert [call[0] for call in server.calls] == ["get"]

    # Other preference is received separately
    assert model.get_item("io.ynput.core.other", "folders") is None
    assert [call[0] for call in server.calls] == ["get", "get"]


def test_change_keeps_other_items(server):
    server.preferences[KEY] = {
        "folders": {"row_height": 48},
        "recent_actions": [{"identifier": "maya"}],
    }
    model = PreferencesModel()

    model.set_item(KEY, "folders", {"thumbnails": False})
    wait_for_changes(model)

    # Only the item is sent
    assert server.calls[-1] == (
        "patch", f"preferences/{KEY}", {"folders": {"thumbnails": False}}
    )
    assert server.preferences[KEY] == {
        "folders": {"thumbnails": False},
        "recent_actions": [{"identifier": "maya"}],
    }


def test_changes_do_not_wait_and_keep_order(server):
    model = PreferencesModel()
    server.release.clear()

    # Returns while the server does not respond
    for row_height in (32, 48, None):
        model.set_item(KEY, "folders", {"row_height": row_height})
    model.set_item(KEY, "my_tasks", True)
    assert server.calls == []

    server.release.set()
    wait_for_changes(model)

    methods = [call[0] for call in server.calls]
    assert methods == ["get", "patch", "patch", "patch", "patch"]
    assert server.preferences[KEY] == {
        "folders": {"row_height": None},
        "my_tasks": True,
    }


def test_server_without_preferences_api(server):
    server.status_code = 404
    model = PreferencesModel()

    assert model.get_item(KEY, "folders") is None
    model.set_item(KEY, "folders", {"thumbnails": False})
    wait_for_changes(model)

    assert model.get_item(KEY, "folders") is None
    # Asked once, then known as not supported
    assert [call[0] for call in server.calls] == ["get"]
