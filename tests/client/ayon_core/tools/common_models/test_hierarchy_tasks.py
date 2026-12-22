"""Tests for task items of 'HierarchyModel'."""

from __future__ import annotations

import threading
from typing import Any
from unittest.mock import Mock

import pytest

from ayon_core.tools.common_models import hierarchy
from ayon_core.tools.common_models.hierarchy import HierarchyModel

PROJECT_NAME = "demo"
TASKS_BY_FOLDER_ID = {
    "sh010": ["animation", "lighting"],
    "sh020": ["animation"],
    "empty": [],
}


def _task(folder_id: str, name: str) -> dict[str, Any]:
    return {
        "id": f"{folder_id}_{name}",
        "name": name,
        "label": None,
        "folderId": folder_id,
        "type": "Generic",
        "tags": [],
        "status": "open",
    }


@pytest.fixture
def get_tasks(monkeypatch) -> Mock:
    def _get_tasks(project_name, folder_ids, fields):
        return [
            _task(folder_id, name)
            for folder_id in folder_ids
            for name in TASKS_BY_FOLDER_ID[folder_id]
        ]

    mock = Mock(side_effect=_get_tasks)
    monkeypatch.setattr(hierarchy.ayon_api, "get_tasks", mock)
    return mock


def _model() -> HierarchyModel:
    controller = Mock()
    task_type = Mock()
    task_type.name = "Generic"
    controller.get_task_type_items.return_value = [task_type]
    return HierarchyModel(controller)


def _queried_folder_ids(get_tasks: Mock) -> list[set[str]]:
    return [
        set(call.kwargs["folder_ids"]) for call in get_tasks.call_args_list
    ]


def _names(task_items) -> list[str]:
    return sorted(task_item.name for task_item in task_items)


def test_tasks_of_folders_are_queried_at_once(get_tasks):
    model = _model()

    items = model.get_task_items_by_folder_ids(
        PROJECT_NAME, ["sh020", "sh010", "empty", None], None
    )

    assert list(items) == ["sh020", "sh010", "empty", None]
    assert _names(items["sh010"]) == ["animation", "lighting"]
    assert _names(items["sh020"]) == ["animation"]
    assert items["empty"] == []
    assert items[None] == []
    assert _queried_folder_ids(get_tasks) == [{"sh010", "sh020", "empty"}]


def test_only_folders_without_cache_are_queried(get_tasks):
    model = _model()
    model.get_task_items(PROJECT_NAME, "sh010", None)
    model.get_task_items(PROJECT_NAME, "empty", None)

    items = model.get_task_items_by_folder_ids(
        PROJECT_NAME, ["sh010", "sh020", "empty"], None
    )

    assert _names(items["sh020"]) == ["animation"]
    assert _queried_folder_ids(get_tasks) == [
        {"sh010"}, {"empty"}, {"sh020"}
    ]


def test_refresh_events_are_emitted_per_folder(get_tasks):
    model = _model()
    model.get_task_items_by_folder_ids(
        PROJECT_NAME, ["sh010", "sh020"], "sender"
    )

    events = [
        (call.args[0], call.args[1]["folder_id"], call.args[1]["sender"])
        for call in model._controller.emit_event.call_args_list
    ]
    assert sorted(events) == [
        ("tasks.refresh.finished", "sh010", "sender"),
        ("tasks.refresh.finished", "sh020", "sender"),
        ("tasks.refresh.started", "sh010", "sender"),
        ("tasks.refresh.started", "sh020", "sender"),
    ]


@pytest.mark.parametrize(
    "task, expected_icon",
    [({"type": "Generic"}, "task"), ({"type": "Removed"}, None), (None, None)],
)
def test_fetch_task_type_item(monkeypatch, task, expected_icon):
    monkeypatch.setattr(
        hierarchy.ayon_api, "get_task_by_name", Mock(return_value=task)
    )
    model = _model()
    model._controller.get_project_entity.return_value = {
        "taskTypes": [{"name": "Generic", "shortName": "", "icon": "task"}]
    }

    item = model.fetch_task_type_item(PROJECT_NAME, "sh010", "animation")

    assert (item.icon if item else None) == expected_icon
    # It is called from a background thread
    model._controller.emit_event.assert_not_called()
    model._controller.get_task_type_items.assert_not_called()


def _run_with_blocked_first_query(
    model: HierarchyModel, get_tasks: Mock, fail: bool
) -> dict[str, Any]:
    """First thread queries 'sh010', second asks for 'sh010' and 'sh020'.

    The first query is blocked until the second thread queried 'sh020',
    which it does before it starts to wait for 'sh010'.
    """
    first_started = threading.Event()
    second_done = threading.Event()
    query = get_tasks.side_effect

    def _query(*args, **kwargs):
        call_index = get_tasks.call_count
        if call_index == 1:
            first_started.set()
            assert second_done.wait(5)
            if fail:
                raise ConnectionError("Server is not available")
        output = query(*args, **kwargs)
        if call_index == 2:
            second_done.set()
        return output

    get_tasks.side_effect = _query

    results = {}

    def _first():
        try:
            results["first"] = model.get_task_items(
                PROJECT_NAME, "sh010", None
            )
        except ConnectionError as exc:
            results["first"] = exc

    def _second():
        results["second"] = model.get_task_items_by_folder_ids(
            PROJECT_NAME, ["sh010", "sh020"], None
        )

    first = threading.Thread(target=_first)
    first.start()
    assert first_started.wait(5)
    second = threading.Thread(target=_second)
    second.start()
    first.join(5)
    second.join(5)
    return results


def test_concurrent_callers_query_each_folder_once(get_tasks):
    model = _model()

    results = _run_with_blocked_first_query(model, get_tasks, fail=False)

    assert _queried_folder_ids(get_tasks) == [{"sh010"}, {"sh020"}]
    assert _names(results["first"]) == ["animation", "lighting"]
    assert _names(results["second"]["sh010"]) == ["animation", "lighting"]
    assert _names(results["second"]["sh020"]) == ["animation"]


def test_waiting_caller_queries_again_when_other_query_fails(get_tasks):
    model = _model()

    results = _run_with_blocked_first_query(model, get_tasks, fail=True)

    assert isinstance(results["first"], ConnectionError)
    assert _queried_folder_ids(get_tasks) == [
        {"sh010"}, {"sh020"}, {"sh010"}
    ]
    assert _names(results["second"]["sh010"]) == ["animation", "lighting"]


def test_refresh_event_callback_does_not_deadlock(get_tasks):
    model = _model()
    nested = []

    def _emit_event(topic, *_args, **_kwargs):
        # Callbacks run in the refreshing thread and may ask for tasks
        if topic == "tasks.refresh.started":
            nested.append(model.get_task_items(PROJECT_NAME, "sh010", None))

    model._controller.emit_event.side_effect = _emit_event

    items = model.get_task_items(PROJECT_NAME, "sh010", None)
    assert _names(items) == ["animation", "lighting"]
    assert nested == [[]]
    assert get_tasks.call_count == 1
