"""Tests of custom template keys in 'copy_workfile_to_context'."""
from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest

from ayon_core.host.interfaces import CopyWorkfileOptionalData
from ayon_core.lib import StringTemplate
from ayon_core.pipeline.workfile import utils

TEMPLATE_DATA = {
    "project": {"name": "demo", "code": "demo"},
    "folder": {"name": "sh010"},
    "task": {"name": "anim", "type": "Animation"},
}


class _PathResult(str):
    @property
    def rootless(self):
        return f"{{root[work]}}/{self}"


def _copy(file_template, workfiles, version=None, custom_data=None):
    host = mock.Mock()
    host.name = "testhost"
    host.get_current_project_name.return_value = "demo"
    host.get_workfile_extensions.return_value = [".ma"]
    host.list_workfiles.return_value = [
        SimpleNamespace(version=version, custom_data=data)
        for version, data in workfiles
    ]

    def _get_template_item(category, template_key, name):
        if name == "file":
            return StringTemplate(file_template)
        return mock.Mock(format_strict=lambda data: _PathResult(
            StringTemplate.format_strict_template(file_template, data)
        ))

    anatomy = mock.Mock(get_template_item=_get_template_item)
    prepared_data = CopyWorkfileOptionalData(
        project_entity={"name": "demo"},
        anatomy=anatomy,
        project_settings={},
        custom_data=custom_data,
    )
    with mock.patch(
        "ayon_core.pipeline.context_tools.registered_host",
        return_value=host,
    ), mock.patch.object(
        utils, "get_workfile_template_key", return_value="default"
    ), mock.patch.object(
        utils,
        "get_template_data",
        side_effect=lambda *args: dict(TEMPLATE_DATA),
    ):
        path = utils.copy_workfile_to_context(
            "/src/file.ma",
            {"name": "sh010"},
            {"name": "anim", "taskType": "Animation"},
            version=version,
            open_workfile=False,
            prepared_data=prepared_data,
        )
    return path, host, prepared_data


@pytest.mark.parametrize(
    "custom_data, expected_path, expected_data",
    [
        # Values of the last workfile are used
        (
            None,
            "sh010_anim_r02_v004_hero.ma",
            {"revision": 2, "variant": "hero"},
        ),
        # Passed values are used as they are
        ({"revision": 1}, "sh010_anim_r01_v004.ma", {"revision": 1}),
    ],
)
def test_copy_workfile_custom_keys(custom_data, expected_path, expected_data):
    template = (
        "{folder[name]}_{task[name]}_r{revision:0>2}_v{version:0>3}"
        "<_{variant}>.{ext}"
    )
    path, host, prepared_data = _copy(
        template,
        [
            (3, {"revision": 2, "variant": "hero"}),
            (1, {"revision": 1}),
        ],
        custom_data=custom_data,
    )
    assert path == expected_path
    assert prepared_data.custom_data == expected_data
    assert prepared_data.rootless_path == f"{{root[work]}}/{expected_path}"
    host.copy_workfile.assert_called_once()


def test_copy_workfile_custom_keys_first_workfile():
    template = (
        "{folder[name]}_{task[name]}_r{revision:0>2}_v{version:0>3}.{ext}"
    )
    path, _, prepared_data = _copy(template, [], version=1)
    assert path == "sh010_anim_r01_v001.ma"
    assert prepared_data.custom_data == {"revision": 1}


def test_copy_workfile_without_custom_keys():
    template = "{folder[name]}_{task[name]}_v{version:0>3}.{ext}"
    path, host, prepared_data = _copy(template, [], version=7)
    assert path == "sh010_anim_v007.ma"
    host.list_workfiles.assert_not_called()
    assert prepared_data.custom_data is None
