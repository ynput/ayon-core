"""Webactions handled by AYON launcher, run from the Launcher tool."""
from __future__ import annotations

import sys
import types
from unittest.mock import Mock

import pytest

from ayon_core.tools.launcher.models import actions as actions_module
from ayon_core.tools.launcher.models.actions import ActionsModel

SERVER_URL = "https://ayon.example.com"
ACTION_TOKEN = "a" * 64
URI = (
    "ayon-launcher://action"
    f"?server_url=https%3A%2F%2Fayon.example.com&token={ACTION_TOKEN}"
)
ACTION_ARGS = [
    "addon", "applications", "launch-by-id",
    "--app", "maya/2026",
    "--project", "demo",
    "--task-id", "b" * 32,
]


@pytest.fixture
def launcher(monkeypatch):
    """Fake AYON launcher, server and connection of the tray process."""
    state = types.SimpleNamespace(
        stored_token="user-token",
        variant="production",
        taken=[],
        processes=[],
    )

    credentials = types.ModuleType("ayon_common.connection.credentials")
    credentials.load_token = lambda url: (
        state.stored_token if url == SERVER_URL else None
    )
    monkeypatch.setitem(
        sys.modules, "ayon_common", types.ModuleType("ayon_common")
    )
    monkeypatch.setitem(
        sys.modules,
        "ayon_common.connection",
        types.ModuleType("ayon_common.connection"),
    )
    monkeypatch.setitem(
        sys.modules, "ayon_common.connection.credentials", credentials
    )

    def get(endpoint):
        state.taken.append(endpoint)
        return Mock(data={
            "eventId": "event-id",
            "args": list(ACTION_ARGS),
            "variant": state.variant,
            "userName": "artist",
        })

    connection = Mock(access_token="user-token")
    monkeypatch.setattr(actions_module.ayon_api, "get", get)
    monkeypatch.setattr(
        actions_module.ayon_api,
        "get_server_api_connection",
        lambda: connection,
    )
    monkeypatch.setattr(
        actions_module,
        "run_detached_ayon_launcher_process",
        lambda *args, env: state.processes.append((list(args), env)),
    )

    monkeypatch.setenv("AYON_SERVER_URL", "http://127.0.0.1:5000")
    monkeypatch.setenv("AYON_API_KEY", "user-token")
    monkeypatch.setenv("AYON_BUNDLE_NAME", "Production")
    monkeypatch.setenv("AYON_STUDIO_BUNDLE_NAME", "Production")
    monkeypatch.setenv("AYON_USE_STAGING", "1")
    monkeypatch.setenv("PYTHONPATH", "addons")
    monkeypatch.setenv("AYON_IN_LOGIN_MODE", "0")
    return state


@pytest.mark.unit
def test_action_is_taken_with_launcher_environment(launcher):
    ActionsModel(Mock())._run_launcher_action(URI)

    assert launcher.taken == [f"actions/take/{ACTION_TOKEN}"]
    (args, env), = launcher.processes
    assert args == ACTION_ARGS
    assert env["AYON_SERVER_URL"] == SERVER_URL
    assert env["AYON_IN_LOGIN_MODE"] == "1"
    assert env["AYON_WA_INTERNAL_EVENT_ID"] == "event-id"
    for key in (
        "AYON_API_KEY",
        "AYON_BUNDLE_NAME",
        "AYON_STUDIO_BUNDLE_NAME",
        "AYON_USE_STAGING",
        "AYON_USE_DEV",
        "PYTHONPATH",
    ):
        assert key not in env


@pytest.mark.unit
@pytest.mark.parametrize(
    "variant, expected_env",
    [
        ("staging", {"AYON_USE_STAGING": "1"}),
        ("Dev", {"AYON_USE_DEV": "1", "AYON_BUNDLE_NAME": "Dev"}),
    ],
)
def test_action_variant_selects_bundle(launcher, variant, expected_env):
    launcher.variant = variant
    ActionsModel(Mock())._run_launcher_action(URI)

    (_, env), = launcher.processes
    assert {key: env.get(key) for key in expected_env} == expected_env


@pytest.mark.unit
@pytest.mark.parametrize("stored_token", [None, "other-user-token"])
def test_launcher_uri_is_used_for_other_stored_token(launcher, stored_token):
    launcher.stored_token = stored_token
    ActionsModel(Mock())._run_launcher_action(URI)

    assert launcher.taken == []
    (args, env), = launcher.processes
    assert args == [URI]
    assert "AYON_BUNDLE_NAME" not in env
    assert "PYTHONPATH" not in env


@pytest.mark.unit
def test_launcher_uri_is_used_outside_of_launcher(launcher, monkeypatch):
    monkeypatch.delitem(sys.modules, "ayon_common.connection.credentials")
    monkeypatch.setitem(sys.modules, "ayon_common.connection", None)
    ActionsModel(Mock())._run_launcher_action(URI)

    assert launcher.taken == []
    (args, _), = launcher.processes
    assert args == [URI]
