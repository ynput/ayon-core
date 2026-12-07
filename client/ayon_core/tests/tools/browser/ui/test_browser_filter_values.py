"""Tests for the values the Browser's filters offer."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

if "qargparse" not in sys.modules:
    sys.modules["qargparse"] = types.ModuleType("qargparse")

from ayon_core.tools.browser.ui._browser_table import BrowserTable


def _filter_values(project_info: dict) -> dict:
    table = SimpleNamespace(
        _controller=SimpleNamespace(project_info=project_info)
    )
    return BrowserTable._enum_filter_values(table)


def _project_info(statuses: list[dict], task_types: list[str]) -> dict:
    return {
        "statuses": statuses,
        "by_name": {
            "statuses": {status["name"]: status for status in statuses},
            "taskTypes": {name: {"name": name} for name in task_types},
        },
    }


def test_statuses_and_task_types_keep_the_project_order():
    statuses = [
        {"name": "Not ready", "scope": ["version", "task"]},
        {"name": "In progress", "scope": ["version", "task"]},
        {"name": "Approved", "scope": ["version"]},
    ]
    values = _filter_values(
        _project_info(statuses, ["Modeling", "Animation", "Compositing"])
    )

    assert [option.value for option in values["status"]] == [
        "Not ready", "In progress", "Approved",
    ]
    assert [option.value for option in values["taskStatus"]] == [
        "Not ready", "In progress",
    ]
    assert [option.value for option in values["folderStatus"]] == [
        "Not ready", "In progress", "Approved",
    ]
    assert values["taskType"] == ["Modeling", "Animation", "Compositing"]
