"""Tests for 'find_workfile_rootless_path'."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ayon_core.pipeline.workfile import utils as workfile_utils

ROOT = "P:/proj"


class _FakeAnatomy:
    roots = {"work": ROOT}

    def get_template_item(self, *_args):
        return SimpleNamespace(
            format=lambda _data: SimpleNamespace(
                used_values={"root": {"work": ROOT}}
            )
        )

    def find_root_template_from_path(self, path):
        return False, path


@pytest.mark.parametrize(
    "workfile_path, expected",
    [
        (
            f"{ROOT}/demo/sh010/work/sh010_comp_v001.ma",
            "{root[work]}/demo/sh010/work/sh010_comp_v001.ma",
        ),
        (
            "P:/project_old/sh010/work/sh010_comp_v001.ma",
            "P:/project_old/sh010/work/sh010_comp_v001.ma",
        ),
    ],
)
def test_root_is_replaced_only_as_whole_directory(
    monkeypatch, workfile_path, expected
):
    monkeypatch.setattr(
        workfile_utils, "get_workfile_template_key", lambda *a, **kw: "work"
    )
    result = workfile_utils.find_workfile_rootless_path(
        workfile_path,
        "demo",
        {"name": "sh010"},
        {"taskType": "Compositing"},
        "maya",
        project_settings={},
        anatomy=_FakeAnatomy(),
    )
    assert result == expected
