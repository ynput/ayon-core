"""Tests of Scene Inventory running over IPC.

The backend runs with a fake host, the frontend talks to it over a real
socket. Only methods that don't need AYON server are used.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

import pytest

from ayon_core.ipc_communication import IPCClient, IPCServer
from ayon_core.ipc_communication.json_encoding import (
    DataDecoder,
    DataEncoder,
)
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.pipeline import (
    InventoryAction,
    deregister_inventory_action,
    register_inventory_action,
)
from ayon_core.pipeline.load import HeroVersionType
from ayon_core.tools.ipc_utils.json_types import register_tools_json_types
from ayon_core.tools.sceneinventory import control as control_module
from ayon_core.tools.sceneinventory.abstract import (
    ContainerItem,
    InventoryActionItem,
    InventoryActionResult,
    RepresentationInfo,
    SwitchLoaderItem,
    VersionItem,
)
from ayon_core.tools.sceneinventory.control import SceneInventoryController
from ayon_core.tools.sceneinventory.ipc_backend_control import (
    IPC_METHODS,
    MAIN_THREAD_METHODS,
    IPCSceneInventoryBackend,
)

REPRE_ID = "0123456789abcdef0123456789abcdef"
CONTAINERS = [
    {
        "representation": REPRE_ID,
        "loader": "FakeLoader",
        "namespace": "ns_a",
        "objectName": "object_a",
        # Host objects can't be passed via IPC
        "host_object": object(),
    },
    {
        "representation": REPRE_ID,
        "loader": "FakeLoader",
        "namespace": "ns_b",
        "objectName": "object_b",
        "version_locked": True,
    },
]


class FakeHost:
    name = "fakehost"

    def __init__(self) -> None:
        self.main_thread_calls: list[str] = []

    def get_current_context(self) -> dict[str, Any]:
        return {
            "project_name": "fake_project",
            "folder_path": None,
            "task_name": None,
        }

    def ls(self) -> list[dict[str, Any]]:
        return list(CONTAINERS)

    def execute_in_main_thread(self, func: Callable, *args, **kwargs):
        self.main_thread_calls.append(func.__name__)
        return func(*args, **kwargs)


class SelectAction(InventoryAction):
    label = "Select"
    icon = "refresh"
    color = "#ff0000"
    order = 5
    processed = []

    def process(self, containers):
        SelectAction.processed.append(containers)
        return {
            "objectNames": [c["objectName"] for c in containers],
            "options": {"mode": "toggle"},
        }


class NeverAction(InventoryAction):
    label = "Never"

    @staticmethod
    def is_compatible(container):
        return False


def _round_trip(value: Any) -> Any:
    return json.loads(json.dumps(value, cls=DataEncoder), cls=DataDecoder)


def test_controllers_implement_interface():
    from ayon_core.tools.sceneinventory.ipc_frontend_control import (
        IPCSceneInventoryFrontend,
    )

    assert not IPCSceneInventoryFrontend.__abstractmethods__
    assert not SceneInventoryController.__abstractmethods__


def test_ipc_methods():
    assert MAIN_THREAD_METHODS <= IPC_METHODS
    assert "emit_event" not in IPC_METHODS
    assert "register_event_callback" not in IPC_METHODS
    # Raw containers can contain host objects
    assert "get_containers" not in IPC_METHODS
    assert "get_containers_by_item_ids" not in IPC_METHODS


def test_json_types_round_trip():
    register_tools_json_types()
    container_item = ContainerItem(
        REPRE_ID, "FakeLoader", "ns", "obj", "item", "project", True
    )
    repre_info = RepresentationInfo(
        "folder", "/folder", "product", "name", "model",
        MaterialSymbolsIcon("deployed_code", "#ffffff"),
        None, "version", "abc",
    )
    version_item = VersionItem("version", "product", 3, "done", True, False)
    values = [
        container_item,
        repre_info,
        version_item,
        InventoryActionItem("Action", "Label", None, 1),
        InventoryActionResult(True, ["obj"], {"mode": "select"}),
        SwitchLoaderItem("Loader", "Label", {"type": "awesome-font"}, 2),
    ]
    decoded = _round_trip(values)
    for orig, new in zip(values, decoded):
        assert type(new) is type(orig)
        assert new.to_data() == orig.to_data()
    assert decoded[1].is_valid
    assert decoded[2].is_latest

    hero = _round_trip(HeroVersionType(-1))
    assert isinstance(hero, HeroVersionType)
    assert hero.version == -1


def test_action_result_from_action_result():
    assert not InventoryActionResult.from_action_result(None).refresh
    result = InventoryActionResult.from_action_result({"a"})
    assert result.refresh and result.object_names == ["a"]
    result = InventoryActionResult.from_action_result(
        {"objectNames": ["a"], "options": {"clear": False}}
    )
    assert result.object_names == ["a"]
    assert result.options == {"clear": False}
    result = InventoryActionResult.from_action_result(True)
    assert result.refresh and result.object_names is None


@pytest.fixture
def ipc_pair(monkeypatch):
    from qtpy import QtCore

    from ayon_core.tools.ipc_utils.utils import (
        CommunicationInfo,
        start_main_thread_helper,
    )
    from ayon_core.tools.sceneinventory.ipc_frontend_control import (
        IPCSceneInventoryFrontend,
    )
    from ayon_core.tools.utils import get_ayon_qt_app

    pipeline_calls = []

    def fake_update_container(container, version=-1):
        pipeline_calls.append(("update", container["objectName"], version))

    def fake_remove_container(container):
        pipeline_calls.append(("remove", container["objectName"]))

    monkeypatch.setattr(
        control_module, "update_container", fake_update_container
    )
    monkeypatch.setattr(
        control_module, "remove_container", fake_remove_container
    )
    register_inventory_action(SelectAction)
    register_inventory_action(NeverAction)

    app = get_ayon_qt_app()
    start_main_thread_helper()
    register_tools_json_types()
    server = IPCServer()
    port = server.start()
    host = FakeHost()
    backend = IPCSceneInventoryBackend(host)
    backend.register_ipc_handler(server)
    timer = QtCore.QTimer()
    timer.setInterval(10)
    timer.timeout.connect(server.process_requests)
    timer.start()

    client = IPCClient(
        host="127.0.0.1",
        port=port,
        session_token=server.get_session_token(),
    )
    assert client.connect()
    frontend = IPCSceneInventoryFrontend(CommunicationInfo(client))

    def process_until(func: Callable[[], bool], timeout: float = 5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            app.processEvents()
            if func():
                return True
            time.sleep(0.01)
        return False

    yield {
        "frontend": frontend,
        "backend": backend,
        "host": host,
        "pipeline_calls": pipeline_calls,
        "process_until": process_until,
    }

    timer.stop()
    client.disconnect()
    server.stop()
    deregister_inventory_action(SelectAction)
    deregister_inventory_action(NeverAction)


def test_ipc_containers(ipc_pair):
    frontend = ipc_pair["frontend"]
    host = ipc_pair["host"]
    pipeline_calls = ipc_pair["pipeline_calls"]

    assert frontend.get_window_subtitle() == "fakehost"
    assert frontend.get_current_project_name() == "fake_project"

    items = frontend.get_container_items()
    assert len(items) == 2
    assert all(isinstance(item, ContainerItem) for item in items)
    assert "get_container_items" in host.main_thread_calls
    item_by_name = {item.object_name: item for item in items}
    item_a = item_by_name["object_a"]
    item_b = item_by_name["object_b"]
    assert item_a.project_name == "fake_project"
    assert item_b.version_locked

    items_by_id = frontend.get_container_items_by_id({item_a.item_id, "x"})
    assert items_by_id[item_a.item_id].object_name == "object_a"
    assert items_by_id["x"] is None

    errors = frontend.update_containers(
        [item_a.item_id, item_b.item_id, "missing"],
        [HeroVersionType(-1), 2, -1],
    )
    assert set(errors) == {"missing"}
    assert len(pipeline_calls) == 1
    _, object_name, version = pipeline_calls[0]
    assert object_name == "object_a"
    assert isinstance(version, HeroVersionType)

    pipeline_calls.clear()
    assert frontend.remove_containers([item_b.item_id]) == {}
    assert pipeline_calls == [("remove", "object_b")]
    assert {
        "update_containers", "remove_containers"
    } <= set(host.main_thread_calls)

    # Item ids change on reset
    frontend.reset()
    new_items = frontend.get_container_items()
    assert {i.item_id for i in new_items}.isdisjoint(
        {i.item_id for i in items}
    )


def test_ipc_inventory_actions(ipc_pair):
    frontend = ipc_pair["frontend"]
    host = ipc_pair["host"]

    item_a = next(
        item
        for item in frontend.get_container_items()
        if item.object_name == "object_a"
    )
    action_items = frontend.get_inventory_action_items({item_a.item_id})
    labels = {item.label for item in action_items}
    assert "Select" in labels
    assert "Never" not in labels
    action_item = next(i for i in action_items if i.label == "Select")
    assert action_item.icon == {
        "type": "awesome-font", "name": "refresh", "color": "#ff0000"
    }

    SelectAction.processed.clear()
    result = frontend.trigger_inventory_action(
        action_item.identifier, {item_a.item_id}
    )
    assert isinstance(result, InventoryActionResult)
    assert result.refresh
    assert result.object_names == ["object_a"]
    assert result.options == {"mode": "toggle"}
    # The action got the host container with host objects
    assert "host_object" in SelectAction.processed[0][0]
    assert {
        "get_inventory_action_items", "trigger_inventory_action"
    } <= set(host.main_thread_calls)

    with pytest.raises(RuntimeError):
        frontend.trigger_inventory_action("UnknownAction", set())


def test_ipc_events_forwarded(ipc_pair):
    frontend = ipc_pair["frontend"]
    backend = ipc_pair["backend"]
    events = []

    def on_event(event):
        events.append(event.data)

    frontend.register_event_callback("test.topic", on_event)
    backend.emit_event("test.topic", {"value": {"a"}})
    assert ipc_pair["process_until"](lambda: events)
    assert events[0]["value"] == {"a"}
