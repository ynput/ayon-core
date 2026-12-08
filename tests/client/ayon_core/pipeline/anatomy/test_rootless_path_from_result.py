"""Tests for 'AnatomyTemplates.get_rootless_path_from_result'."""
from __future__ import annotations

import pytest

from ayon_core.lib.path_templates import StringTemplate
from ayon_core.pipeline.anatomy import templates


def test_rootless_path_uses_forward_slashes_on_windows(monkeypatch):
    monkeypatch.setattr(templates, "_IS_WINDOWS", True)
    result = StringTemplate("{root[work]}/{folder}/file.ext").format({
        "root": {"work": "P:/projects"},
        "folder": r"demo\shots",
    })

    rootless = templates.AnatomyTemplates.get_rootless_path_from_result(
        result
    )

    assert rootless == "{root[work]}/demo/shots/file.ext"


@pytest.mark.parametrize(
    "root, project_name, expected",
    [
        (
            "/proj",
            "projectA",
            "{root[work]}/projectA/shots/sh010/work/comp/sh010.ma",
        ),
        (
            "/work",
            "demo",
            "{root[work]}/demo/shots/sh010/work/comp/sh010.ma",
        ),
    ],
)
def test_rootless_path_replaces_only_root_prefix(
    monkeypatch, root, project_name, expected
):
    monkeypatch.setattr(templates, "_IS_WINDOWS", False)
    result = StringTemplate(
        "{root[work]}/{project[name]}/shots/sh010/work/comp/sh010.ma"
    ).format({
        "root": {"work": root},
        "project": {"name": project_name},
    })

    rootless = templates.AnatomyTemplates.get_rootless_path_from_result(
        result
    )

    assert rootless == expected
