"""'copy_workfile_to_context' must work without 'prepared_data'."""
from __future__ import annotations

from unittest.mock import Mock, patch

from ayon_core.pipeline.workfile import utils

PROJECT_ENTITY = {"name": "test", "code": "test"}
FOLDER_ENTITY = {"id": "folder-id", "name": "sh010", "path": "/sh010"}
TASK_ENTITY = {"id": "task-id", "name": "edit", "taskType": "Edit"}


class _WorkfilePath(str):
    rootless = "{root[work]}/test/sh010/work/edit/sh010_edit_v003.ma"


def test_copy_workfile_to_context_without_prepared_data():
    host = Mock()
    host.name = "maya"
    host.get_current_project_name.return_value = "test"
    host.get_workfile_extensions.return_value = [".ma"]

    workfile_path = _WorkfilePath("C:/work/sh010_edit_v003.ma")
    anatomy = Mock()
    template_item = anatomy.get_template_item.return_value
    template_item.format_strict.return_value = workfile_path

    with patch(
        "ayon_core.pipeline.context_tools.registered_host",
        return_value=host,
    ), patch(
        "ayon_core.pipeline.Anatomy", return_value=anatomy
    ), patch.object(
        utils.ayon_api, "get_project", return_value=PROJECT_ENTITY
    ), patch.object(
        utils, "get_project_settings", return_value={}
    ), patch.object(
        utils, "get_workfile_template_key", return_value="default"
    ), patch.object(
        utils, "get_template_data", return_value={}
    ) as get_template_data:
        result = utils.copy_workfile_to_context(
            "C:/src/source_v001.ma",
            FOLDER_ENTITY,
            TASK_ENTITY,
            version=3,
            open_workfile=False,
        )

    assert result == workfile_path
    assert get_template_data.call_args.args[0] == PROJECT_ENTITY
    anatomy.get_template_item.assert_called_once_with(
        "work", "default", "path"
    )
    host.copy_workfile.assert_called_once()
    args, kwargs = host.copy_workfile.call_args
    assert args[:4] == (
        "C:/src/source_v001.ma",
        workfile_path,
        FOLDER_ENTITY,
        TASK_ENTITY,
    )
    assert kwargs["version"] == 3
    assert kwargs["open_workfile"] is False
    assert kwargs["prepared_data"].rootless_path == workfile_path.rootless
