"""Last workfile lookup for a file template without '{version}'."""
from __future__ import annotations

import os

from ayon_core.pipeline.workfile.path_resolving import (
    get_last_workfile,
    get_last_workfile_with_version_from_paths,
)

FILE_TEMPLATE = "{folder[name]}_{task[name]}.{ext}"
TEMPLATE_DATA = {"folder": {"name": "sh010"}, "task": {"name": "comp"}}


def test_last_workfile_from_paths_returns_full_path():
    filepath = os.path.join("work", "sh010", "sh010_comp.ma")
    result = get_last_workfile_with_version_from_paths(
        [filepath], FILE_TEMPLATE, TEMPLATE_DATA, {".ma"}
    )
    assert result == (filepath, None)


def test_get_last_workfile_full_path(tmp_path_factory):
    workdir = tmp_path_factory.mktemp("work")
    workfile = workdir / "sh010_comp.ma"
    workfile.write_text("")

    result = get_last_workfile(
        str(workdir), FILE_TEMPLATE, TEMPLATE_DATA, {".ma"}, full_path=True
    )
    assert result == os.path.normpath(str(workfile))
