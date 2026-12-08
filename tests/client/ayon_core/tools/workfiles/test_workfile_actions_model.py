"""Tests of workfile actions model of workfiles tool."""
from __future__ import annotations

import os
from unittest import mock

import pytest

from ayon_core.host import IWorkfileHost, WorkfileInfo
from ayon_core.pipeline.actions import (
    ActionClipboard,
    WorkfileActionResult,
)
from ayon_core.tools.workfiles.abstract import (
    ActionItem,
    ActionSelectionData,
)
from ayon_core.tools.utils import set_action_clipboard
from ayon_core.tools.workfiles.control import BaseWorkfileController

PROJECT_NAME = "test_project"
FOLDER_ENTITY = {"id": "folder-1", "path": "/shots/sh010"}
TASK_ENTITY = {
    "id": "task-1",
    "folderId": "folder-1",
    "name": "comp",
    "taskType": "Compositing",
}
ROOTLESS_PATH = "{root[work]}/sh010/work/comp/sh010_comp_v001.ma"


class _FakeAddonsManager:
    addons = []


@pytest.fixture
def controller(tmp_path):
    host = mock.MagicMock(spec=IWorkfileHost)
    host.name = "testhost"
    host.get_workfile_extensions.return_value = [".ma"]

    controller = BaseWorkfileController(host=host)
    controller._current_project_name = PROJECT_NAME
    # Avoid server calls
    controller._project_anatomy = mock.Mock()
    controller._settings_model._settings[PROJECT_NAME] = {"core": {}}
    controller.get_project_entity = lambda *_: {"name": PROJECT_NAME}
    controller.get_folder_entity = lambda *_: FOLDER_ENTITY
    controller.get_task_entity = lambda *_: TASK_ENTITY
    controller.get_workfile_entities = lambda *_: [{"id": "workfile-1"}]
    controller._actions_model._context._addons_manager = _FakeAddonsManager()

    workfile_path = tmp_path / "sh010_comp_v001.ma"
    workfile_path.write_text("")
    workfiles_model = controller._workfiles_model
    workfiles_model._workdir_by_context = {
        "folder-1": {"task-1": str(tmp_path)}
    }
    workfiles_model._workarea_file_items_mapping = {
        "task-1": {
            ROOTLESS_PATH: WorkfileInfo.new(
                str(workfile_path),
                ROOTLESS_PATH,
                version=1,
                comment=None,
                available=True,
                workfile_entity={"id": "workfile-1", "attrib": {}},
            )
        }
    }
    controller.set_selected_folder("folder-1")
    controller.set_selected_task("task-1", "comp")
    controller.set_selected_workfile_path(
        ROOTLESS_PATH, str(workfile_path), "workfile-1"
    )
    return controller


def test_selection_and_action_items(controller):
    selection = controller.get_workfile_action_selection(False)
    assert selection.rootless_path == ROOTLESS_PATH
    assert selection.workfile_entity_id == "workfile-1"
    assert selection == controller.get_workfile_action_selection(False)

    items = controller.get_workfile_action_items(selection)
    assert [item.identifier for item in items] == [
        "core.increment-and-open",
        "core.duplicate-workfile",
        "core.copy-file",
        "core.copy-file",
        "core.explore-here",
    ]

    # Selection related only to the work area
    area_selection = controller.get_workfile_action_selection(
        False, with_workfile=False
    )
    assert area_selection.filepath is None
    assert area_selection != selection
    items = controller.get_workfile_action_items(area_selection)
    assert [item.identifier for item in items] == ["core.explore-here"]

    # Published workfile is not selected
    published_selection = controller.get_workfile_action_selection(True)
    assert published_selection == ActionSelectionData(
        published=True, folder_id="folder-1", task_id="task-1"
    )
    assert controller.get_workfile_action_items(published_selection) == []


def test_action_items_are_converted_for_ui(controller):
    selection = controller.get_workfile_action_selection(False)
    items = controller.get_workfile_action_items(selection)
    assert all(isinstance(item, ActionItem) for item in items)

    quick_actions = {item.identifier: item.quick_action for item in items}
    assert quick_actions == {
        "core.explore-here": True,
        "core.increment-and-open": True,
        "core.duplicate-workfile": False,
        "core.copy-file": False,
    }
    # Items can be converted to data and back
    assert [ActionItem.from_data(item.to_data()) for item in items] == items


def test_plugins_are_discovered_once(controller):
    selection = controller.get_workfile_action_selection(False)
    context = controller._actions_model._context
    with mock.patch.object(
        context, "_get_plugins", wraps=context._get_plugins
    ):
        items = controller.get_workfile_action_items(selection)
        assert items
        plugins = context._plugins
        assert controller.get_workfile_action_items(selection) == items
        assert context._plugins is plugins

    # Reset of the model does discover plugins again
    controller._actions_model.reset()
    assert controller.get_workfile_action_items(selection) == items
    assert context._plugins is not plugins


@pytest.fixture
def clipboard(qapp):
    """Application clipboard which is cleared after the test.

    On 'offscreen' and 'minimal' Qt platforms the clipboard content lives
    in a global static object which is destroyed after the Python
    interpreter is finalized. PySide6 then crashes (exit code 139) while
    deleting the 'QMimeData' created from Python, so the content must be
    removed while the interpreter is still alive.
    """
    clipboard = qapp.clipboard()
    clipboard.clear()
    yield clipboard
    clipboard.clear()


def test_copy_file_to_clipboard(controller, clipboard):
    selection = controller.get_workfile_action_selection(False)
    filepath = os.path.normpath(selection.filepath)
    events = []

    def _on_event(event):
        events.append(event)

    controller.register_event_callback("workfile_action.finished", _on_event)

    # The action returns clipboard content, the tool window fills
    #   the clipboard, so the action works in a process without Qt
    controller.trigger_workfile_action(
        "core.copy-file", selection, {"action": "copy-path"}, {}
    )
    assert events[-1]["crashed"] is False
    result = events[-1]["result"]
    assert result.success is True
    assert result.clipboard == ActionClipboard(text=filepath)
    assert set_action_clipboard(result.clipboard) is True
    assert clipboard.text() == filepath

    controller.trigger_workfile_action(
        "core.copy-file", selection, {"action": "copy-file"}, {}
    )
    assert events[-1]["crashed"] is False
    result = events[-1]["result"]
    assert result.clipboard == ActionClipboard(file_paths=[filepath])
    assert set_action_clipboard(result.clipboard) is True
    urls = clipboard.mimeData().urls()
    assert [os.path.normpath(url.toLocalFile()) for url in urls] == [filepath]


def test_selection_passes_cached_data_to_plugins(controller):
    selection_data = controller.get_workfile_action_selection(False)
    selection = controller._actions_model._create_selection(selection_data)

    assert selection.is_workarea()
    assert selection.has_workfile()
    assert selection.workfile_info.version == 1
    assert selection.get_folder_entity() == FOLDER_ENTITY
    assert selection.get_task_entity() == TASK_ENTITY
    assert selection.get_workfile_entity() == {"id": "workfile-1"}
    assert selection.get_workdir() == os.path.dirname(selection_data.filepath)


def test_trigger_action_emits_events(controller):
    events = []

    # Event system keeps only weak reference to the callback
    def _on_event(event):
        events.append(event)

    for topic in ("workfile_action.started", "workfile_action.finished"):
        controller.register_event_callback(topic, _on_event)

    selection = controller.get_workfile_action_selection(False)
    with mock.patch("subprocess.Popen") as popen, mock.patch(
        "os.startfile", create=True
    ) as startfile:
        controller.trigger_workfile_action(
            "core.explore-here", selection, None, {}
        )
    assert popen.called or startfile.called

    assert [event.topic for event in events] == [
        "workfile_action.started", "workfile_action.finished"
    ]
    finished_event = events[-1]
    assert finished_event["crashed"] is False
    assert finished_event["result"] == WorkfileActionResult()
    # Events contain only data that can be serialized
    assert finished_event["selection"] == selection.to_data()
    assert ActionSelectionData.from_data(
        finished_event["selection"]
    ) == selection

    # Unknown plugin does not crash the tool
    events.clear()
    controller.trigger_workfile_action("unknown", selection, None, {})
    assert events[-1]["crashed"] is True
    assert events[-1]["result"] is None


def test_selection_lists_workfiles_if_not_cached(controller):
    """Workfile info is available even if the cache was cleared."""
    selection_data = controller.get_workfile_action_selection(False)
    workfiles_model = controller._workfiles_model
    mapping = workfiles_model._workarea_file_items_mapping
    cached = mapping.pop("task-1")

    def _cache_file_items(_folder_id, task_id):
        mapping[task_id] = cached

    with mock.patch.object(
        workfiles_model, "_cache_file_items", side_effect=_cache_file_items
    ) as cache_mock:
        selection = controller._actions_model._create_selection(
            selection_data
        )
    cache_mock.assert_called_once_with("folder-1", "task-1")
    assert selection.workfile_info is cached[ROOTLESS_PATH]


def test_published_representation_is_listed_if_not_cached(controller):
    workfiles_model = controller._workfiles_model
    repre_entity = {"id": "repre-1", "versionId": "version-1"}

    def _list_published(_folder_id, _task_id):
        workfiles_model._repre_by_id["repre-1"] = repre_entity
        return []

    with mock.patch.object(
        workfiles_model, "get_published_file_items",
        side_effect=_list_published,
    ) as list_mock:
        assert controller.get_published_representation_entity(
            "folder-1", "repre-1"
        ) == repre_entity
    list_mock.assert_called_once_with("folder-1", None)
    assert controller.get_published_representation_entity(
        "folder-1", None
    ) is None
