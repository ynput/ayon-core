"""Next workfile version never targets an existing workfile.

A workfile entity can store another version than its filename, e.g. when
the Save As dialog stored a stale version.
"""
from __future__ import annotations

import functools
import os
import tempfile
from unittest import mock

import pytest

from ayon_core.host import IWorkfileHost, WorkfileInfo
from ayon_core.host.interfaces import (
    CopyWorkfileOptionalData,
    SaveWorkfileOptionalData,
)
from ayon_core.host.interfaces import workfiles as workfiles_interface
from ayon_core.lib import StringTemplate
from ayon_core.pipeline.workfile import utils as workfile_utils

FILE_TEMPLATE = (
    "{folder[name]}_{task[name]}_v{version:0>3}<_{comment}>.{ext}"
)
TEMPLATE_DATA = {"folder": {"name": "sh020"}, "task": {"name": "anim"}}
ROOTLESS_WORKDIR = "{root[work]}/sh020/work/anim"


class _Workdir(str):
    """Stand-in for the filled workdir template result."""
    rootless = ROOTLESS_WORKDIR


class _PathTemplate(StringTemplate):
    """Stand-in for the anatomy 'path' template with rootless result."""
    def format_strict(self, data):
        result = super().format_strict(data)
        result.rootless = result
        return result


def _filename(version):
    return f"sh020_anim_v{version:03}.ma"


@pytest.fixture
def workdir(tmp_path):
    # Own folder per test, 'tmp_path' may be shared by test plugins
    workdir = tempfile.mkdtemp(dir=tmp_path)
    # Workfiles v001-v004 exist, the entity of v004 stores version 2
    for version in range(1, 5):
        open(os.path.join(workdir, _filename(version)), "w").close()
    return workdir


@pytest.fixture
def host(workdir, mocker):
    entities = [
        {
            "path": f"{ROOTLESS_WORKDIR}/{_filename(file_version)}",
            "attrib": {},
            "data": {"version": entity_version},
        }
        for file_version, entity_version in ((1, 1), (2, 2), (3, 3), (4, 2))
    ]
    anatomy = mock.Mock()
    anatomy.fill_root.side_effect = lambda path: path.replace(
        ROOTLESS_WORKDIR, workdir
    )
    anatomy.get_template_item.side_effect = (
        lambda category, template_key, name: (
            _PathTemplate(f"{workdir}/{FILE_TEMPLATE}")
            if name == "path"
            else StringTemplate(FILE_TEMPLATE)
        )
    )
    mocker.patch.object(
        workfiles_interface,
        "get_list_workfiles_context",
        return_value=mock.Mock(
            workfile_entities=entities,
            anatomy=anatomy,
            template_key="default",
        ),
    )
    mocker.patch(
        "ayon_core.pipeline.template_data.get_template_data",
        return_value=TEMPLATE_DATA,
    )
    mocker.patch(
        "ayon_core.pipeline.workfile.path_resolving"
        ".get_workdir_with_workdir_data",
        return_value=_Workdir(workdir),
    )
    mocker.patch.object(
        workfile_utils.ayon_api,
        "get_folder_by_path",
        return_value={"id": "folder-1", "name": "sh020"},
    )
    mocker.patch.object(
        workfile_utils.ayon_api,
        "get_task_by_name",
        return_value={"id": "task-1", "name": "anim", "taskType": "Anim"},
    )
    mocker.patch.object(
        workfile_utils, "get_workfile_template_key", return_value="default"
    )
    mocker.patch.object(
        workfile_utils,
        "get_template_data",
        side_effect=lambda *args, **kwargs: dict(TEMPLATE_DATA),
    )
    mocker.patch.object(
        workfile_utils, "get_workdir", return_value=_Workdir(workdir)
    )
    mocker.patch.object(
        workfile_utils, "get_versioning_start", return_value=1
    )

    host = mock.MagicMock(spec=IWorkfileHost)
    host.name = "maya"
    host.anatomy = anatomy
    host.get_current_project_name.return_value = "test"
    host.get_current_context.return_value = {
        "project_name": "test",
        "folder_path": "/sh020",
        "task_name": "anim",
    }
    host.get_current_workfile.return_value = os.path.join(
        workdir, _filename(2)
    )
    host.get_workfile_extensions.return_value = [".ma"]
    host.get_workfile_save_extensions.return_value = [".ma"]
    host.list_workfiles.side_effect = functools.partial(
        IWorkfileHost.list_workfiles, host
    )
    mocker.patch(
        "ayon_core.pipeline.context_tools.registered_host",
        return_value=host,
    )
    return host


def _workfile_info(workdir, version):
    filename = _filename(version)
    return WorkfileInfo.new(
        os.path.join(workdir, filename),
        f"{ROOTLESS_WORKDIR}/{filename}",
        version=version,
        comment=None,
        available=True,
        workfile_entity={},
    )


def _save_next_version(host):
    workfile_utils.save_next_version(
        prepared_data=SaveWorkfileOptionalData(
            project_entity={"name": "test"},
            anatomy=host.anatomy,
            project_settings={},
        )
    )
    host.save_workfile_with_context.assert_called_once()
    call = host.save_workfile_with_context.call_args
    return os.path.basename(call.args[0]), call.kwargs["version"]


def _copy_workfile_to_context(host, workdir):
    workfile_utils.copy_workfile_to_context(
        os.path.join(workdir, _filename(2)),
        {"id": "folder-1", "name": "sh020"},
        {"id": "task-1", "name": "anim", "taskType": "Anim"},
        prepared_data=CopyWorkfileOptionalData(
            project_entity={"name": "test"},
            anatomy=host.anatomy,
            project_settings={},
        ),
    )
    host.copy_workfile.assert_called_once()
    call = host.copy_workfile.call_args
    return os.path.basename(call.args[1]), call.kwargs["version"]


def test_list_workfiles_version_not_lower_than_filename(host):
    items = host.list_workfiles("test", {}, {"id": "task-1"})

    assert sorted(item.version for item in items) == [1, 2, 3, 4]
    for item in items:
        assert os.path.basename(item.filepath) == _filename(item.version)


def test_save_next_version_with_entity_version_mismatch(host):
    assert _save_next_version(host) == (_filename(5), 5)


def test_copy_workfile_to_context_with_entity_version_mismatch(
    host, workdir
):
    assert _copy_workfile_to_context(host, workdir) == (_filename(5), 5)


def test_save_next_version_skips_unlisted_existing_file(host, workdir):
    # Host listing does not know about v004
    host.list_workfiles.side_effect = None
    host.list_workfiles.return_value = [
        _workfile_info(workdir, version) for version in (1, 2, 3)
    ]
    assert _save_next_version(host) == (_filename(5), 5)


def test_copy_workfile_to_context_skips_unlisted_existing_file(
    host, workdir
):
    host.list_workfiles.side_effect = None
    host.list_workfiles.return_value = [
        _workfile_info(workdir, version) for version in (1, 2, 3)
    ]
    assert _copy_workfile_to_context(host, workdir) == (_filename(5), 5)


def test_save_next_version_template_without_version(host, workdir):
    # Template without version always targets the same file
    filename = "sh020_anim.ma"
    host.anatomy.get_template_item.side_effect = (
        lambda *args: StringTemplate("{folder[name]}_{task[name]}.{ext}")
    )
    open(os.path.join(workdir, filename), "w").close()
    host.list_workfiles.side_effect = None
    host.list_workfiles.return_value = []

    assert _save_next_version(host) == (filename, 1)
