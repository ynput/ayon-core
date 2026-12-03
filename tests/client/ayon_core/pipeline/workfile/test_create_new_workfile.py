"""Starting a new workfile through the pipeline helper."""
from __future__ import annotations

from unittest import mock

from ayon_core.host.interfaces import NewWorkfileContext
from ayon_core.pipeline.workfile import create_new_workfile
from ayon_core.pipeline.workfile import utils as workfile_utils

FOLDER_ENTITY = {"id": "folder-1", "path": "/shots/sh020"}
TASK_ENTITY = {"id": "task-1", "folderId": "folder-1", "name": "comp"}


def _create_host():
    host = mock.MagicMock()
    host.get_current_context.return_value = {
        "project_name": "test_project",
        "folder_path": "/shots/sh020",
        "task_name": "comp",
    }
    return host


def test_create_new_workfile_uses_current_context():
    host = _create_host()
    anatomy = mock.Mock()
    with (
        mock.patch(
            "ayon_core.pipeline.context_tools.registered_host",
            return_value=host,
        ),
        mock.patch.object(workfile_utils, "ayon_api") as utils_api,
        mock.patch(
            "ayon_core.host.interfaces.workfiles.ayon_api.get_project",
            return_value={"name": "test_project"},
        ),
        mock.patch(
            "ayon_core.host.interfaces.workfiles.get_project_settings",
            return_value={"core": {}},
        ),
        mock.patch("ayon_core.pipeline.Anatomy", return_value=anatomy),
        mock.patch(
            "ayon_core.pipeline.workfile.path_resolving.get_workdir",
            return_value="/work/sh020/comp",
        ) as get_workdir,
    ):
        utils_api.get_folder_by_path.return_value = FOLDER_ENTITY
        utils_api.get_task_by_name.return_value = TASK_ENTITY
        create_new_workfile()

    utils_api.get_folder_by_path.assert_called_once_with(
        "test_project", "/shots/sh020"
    )
    utils_api.get_task_by_name.assert_called_once_with(
        "test_project", "folder-1", "comp"
    )
    get_workdir.assert_called_once_with(
        {"name": "test_project"},
        FOLDER_ENTITY,
        TASK_ENTITY,
        host.name,
        anatomy=anatomy,
        project_settings={"core": {}},
    )
    args, kwargs = host.create_new_workfile_with_context.call_args
    assert args == (FOLDER_ENTITY, TASK_ENTITY)
    prepared_data = kwargs["prepared_data"]
    assert prepared_data.project_entity == {"name": "test_project"}
    assert prepared_data.anatomy is anatomy
    assert prepared_data.project_settings == {"core": {}}
    assert prepared_data.workdir == "/work/sh020/comp"


def test_create_new_workfile_with_passed_context():
    host = _create_host()
    new_workfile_context = NewWorkfileContext(
        data_version=1,
        project_name="test_project",
        project_entity={"name": "test_project"},
        folder_entity=FOLDER_ENTITY,
        task_entity=TASK_ENTITY,
        anatomy=mock.Mock(),
        project_settings={"core": {}},
        workdir="/work/sh020/comp",
    )
    with (
        mock.patch(
            "ayon_core.pipeline.context_tools.registered_host",
            return_value=host,
        ),
        mock.patch.object(workfile_utils, "ayon_api") as utils_api,
    ):
        create_new_workfile(new_workfile_context)

    utils_api.get_folder_by_path.assert_not_called()
    host.get_current_context.assert_not_called()
    args, kwargs = host.create_new_workfile_with_context.call_args
    assert args == (FOLDER_ENTITY, TASK_ENTITY)
    prepared_data = kwargs["prepared_data"]
    assert prepared_data.project_entity is (
        new_workfile_context.project_entity
    )
    assert prepared_data.anatomy is new_workfile_context.anatomy
    assert prepared_data.project_settings is (
        new_workfile_context.project_settings
    )
    assert prepared_data.workdir == new_workfile_context.workdir
