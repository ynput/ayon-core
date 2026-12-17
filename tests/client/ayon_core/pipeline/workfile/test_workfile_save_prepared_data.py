"""Workfile save helpers pass the data they fetched on to the host.

Each value the host has to fetch again is a server request while the DCC
is blocked.
"""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.host import IWorkfileHost
from ayon_core.host.interfaces import (
    CopyWorkfileOptionalData,
    SaveWorkfileOptionalData,
)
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
