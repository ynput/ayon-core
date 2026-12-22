"""Workfile save helpers pass the data they fetched on to the host.

Each value the host has to fetch again is a server request while the DCC
is blocked.
"""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.host import HostBase, IWorkfileHost
from ayon_core.host.interfaces import (
    CopyWorkfileContext,
    CopyWorkfileOptionalData,
    SaveWorkfileContext,
    SaveWorkfileOptionalData,
)
from ayon_core.host.interfaces import workfiles as workfiles_interface
from ayon_core.lib import StringTemplate
from ayon_core.pipeline.workfile import utils as workfile_utils

FILE_TEMPLATE = "{folder[name]}_{task[name]}_v{version:0>3}.{ext}"
FOLDER_ENTITY = {"id": "folder-1", "name": "sh010", "path": "/sh010"}
TASK_ENTITY = {"id": "task-1", "name": "fx", "taskType": "FX"}
WORKFILE_ENTITIES = [
    {"id": "workfile-1", "path": "{root[work]}/test/sh010_fx_v001.ma"},
]
PROJECT_SETTINGS = {"core": {}}


class _TemplateResult(str):
    """Stand-in for a filled anatomy template result."""
    rootless = "{root[work]}/test/sh010/work/fx"
    used_values = {}


class _Host(HostBase, IWorkfileHost):
    name = "maya"

    def get_current_project_name(self):
        return "test"

    def get_current_context(self):
        return {
            "project_name": "test",
            "folder_path": FOLDER_ENTITY["path"],
            "task_name": TASK_ENTITY["name"],
        }

    def save_workfile(self, dst_path=None):
        pass

    def open_workfile(self, filepath):
        pass

    def get_current_workfile(self):
        return None

    def get_workfile_extensions(self):
        return [".ma"]


def _get_save_context(dst_path):
    return SaveWorkfileContext(
        data_version=1,
        project_name="test",
        project_entity={"name": "test"},
        folder_entity=FOLDER_ENTITY,
        task_entity=TASK_ENTITY,
        anatomy=mock.Mock(),
        project_settings=PROJECT_SETTINGS,
        dst_path=dst_path,
        rootless_path="{root[work]}/test/sh010_fx_v001.ma",
        workfile_entities=list(WORKFILE_ENTITIES),
    )


@pytest.fixture
def host(mocker, tmp_path):
    host = mock.MagicMock(spec=IWorkfileHost)
    host.name = "maya"
    host.get_current_project_name.return_value = "test"
    host.get_current_context.return_value = {
        "project_name": "test",
        "folder_path": FOLDER_ENTITY["path"],
        "task_name": TASK_ENTITY["name"],
    }
    host.get_current_workfile.return_value = None
    host.get_workfile_extensions.return_value = [".ma"]
    host.get_workfile_save_extensions.return_value = [".ma"]
    host.list_workfiles.return_value = []
    mocker.patch(
        "ayon_core.pipeline.context_tools.registered_host",
        return_value=host,
    )
    mocker.patch.object(
        workfile_utils.ayon_api,
        "get_folder_by_path",
        return_value=FOLDER_ENTITY,
    )
    mocker.patch.object(
        workfile_utils.ayon_api,
        "get_task_by_name",
        return_value=TASK_ENTITY,
    )
    mocker.patch.object(
        workfile_utils, "get_workfile_template_key", return_value="default"
    )
    mocker.patch.object(
        workfile_utils,
        "get_template_data",
        return_value={"folder": {"name": "sh010"}, "task": {"name": "fx"}},
    )
    mocker.patch.object(
        workfile_utils, "get_workdir", return_value=_TemplateResult(tmp_path)
    )
    mocker.patch.object(
        workfile_utils, "get_versioning_start", return_value=1
    )
    return host


@pytest.fixture
def get_workfiles_info(mocker):
    return mocker.patch.object(
        workfile_utils.ayon_api,
        "get_workfiles_info",
        side_effect=lambda *args, **kwargs: iter(WORKFILE_ENTITIES),
    )


def _get_anatomy():
    anatomy = mock.Mock()
    anatomy.get_template_item.return_value = StringTemplate(FILE_TEMPLATE)
    return anatomy


def test_save_next_version_reuses_workfile_entities(
    host, get_workfiles_info
):
    workfile_utils.save_next_version(
        prepared_data=SaveWorkfileOptionalData(
            project_entity={"name": "test"},
            anatomy=_get_anatomy(),
            project_settings=PROJECT_SETTINGS,
        )
    )

    get_workfiles_info.assert_called_once()
    list_data = host.list_workfiles.call_args.kwargs["prepared_data"]
    save_data = host.save_workfile_with_context.call_args.kwargs[
        "prepared_data"
    ]
    assert list_data.workfile_entities == WORKFILE_ENTITIES
    assert save_data.workfile_entities is list_data.workfile_entities
    versioning_start_call = workfile_utils.get_versioning_start.call_args
    assert versioning_start_call.kwargs["project_settings"] is (
        PROJECT_SETTINGS
    )


def test_copy_workfile_to_context_reuses_workfile_entities(
    host, get_workfiles_info
):
    anatomy = mock.Mock()
    anatomy.get_template_item.return_value.format_strict.return_value = (
        _TemplateResult("/work/sh010_fx_v002.ma")
    )
    workfile_utils.copy_workfile_to_context(
        "/src/sh010_fx_v001.ma",
        FOLDER_ENTITY,
        TASK_ENTITY,
        prepared_data=CopyWorkfileOptionalData(
            project_entity={"name": "test"},
            anatomy=anatomy,
            project_settings=PROJECT_SETTINGS,
        ),
    )

    get_workfiles_info.assert_called_once()
    list_data = host.list_workfiles.call_args.kwargs["prepared_data"]
    copy_data = host.copy_workfile.call_args.kwargs["prepared_data"]
    assert list_data.workfile_entities == WORKFILE_ENTITIES
    assert copy_data.workfile_entities is list_data.workfile_entities
    versioning_start_call = workfile_utils.get_versioning_start.call_args
    assert versioning_start_call.kwargs["project_settings"] is (
        PROJECT_SETTINGS
    )


def test_after_save_extra_folders_use_context_settings(mocker, tmp_path):
    create_extra_folders = mocker.patch(
        "ayon_core.pipeline.workfile.path_resolving"
        ".create_workdir_extra_folders"
    )

    _Host()._after_workfile_save(
        _get_save_context(str(tmp_path / "sh010_fx_v001.ma"))
    )

    create_extra_folders.assert_called_once()
    assert create_extra_folders.call_args.kwargs["project_settings"] is (
        PROJECT_SETTINGS
    )


def test_copied_workfile_opens_with_context_data(mocker, tmp_path):
    mocker.patch.object(workfiles_interface.shutil, "copy")
    mocker.patch(
        "ayon_core.pipeline.workfile.path_resolving"
        ".create_workdir_extra_folders"
    )
    mocker.patch.object(_Host, "_save_workfile_entity")
    open_workfile = mocker.patch.object(_Host, "open_workfile_with_context")
    save_context = _get_save_context(str(tmp_path / "sh010_fx_v002.ma"))
    copy_context = CopyWorkfileContext(
        **vars(save_context),
        src_path=str(tmp_path / "sh010_fx_v001.ma"),
        version=2,
        comment=None,
        description=None,
        open_workfile=True,
    )

    _Host()._copy_workfile(
        copy_context,
        version=2,
        comment=None,
        description=None,
        open_workfile=True,
    )

    open_workfile.assert_called_once()
    open_data = open_workfile.call_args.kwargs["prepared_data"]
    assert open_data.project_entity is copy_context.project_entity
    assert open_data.anatomy is copy_context.anatomy
    assert open_data.project_settings is PROJECT_SETTINGS


def test_save_workfile_info_adds_created_entity(mocker):
    mocker.patch.object(workfile_utils, "OperationsSession")
    workfile_entities = list(WORKFILE_ENTITIES)
    rootless_path = "{root[work]}/test/sh010_fx_v002.ma"

    workfile_entity = workfile_utils.save_workfile_info(
        "test",
        TASK_ENTITY["id"],
        rootless_path,
        "maya",
        version=2,
        username="artist",
        workfile_entities=workfile_entities,
    )

    assert workfile_entity["path"] == rootless_path
    assert workfile_entities == [*WORKFILE_ENTITIES, workfile_entity]
