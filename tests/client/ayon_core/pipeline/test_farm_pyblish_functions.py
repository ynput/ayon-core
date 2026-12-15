"""Tests for farm publish file collection."""

from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.pipeline.farm import pyblish_functions
from ayon_core.pipeline.farm.pyblish_functions import (
    _collect_expected_files_for_aov,
    copy_extend_frames,
)


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (["renderMain.1001.exr"], ["renderMain.1001.exr"]),
        (["renderMain_1001.exr"], ["renderMain_1001.exr"]),
        (["sh010.exr"], "sh010.exr"),
        (["1.exr"], "1.exr"),
        (["renderMain.exr"], "renderMain.exr"),
        (
            ["renderMain.1002.exr", "renderMain.1001.exr"],
            ["renderMain.1001.exr", "renderMain.1002.exr"],
        ),
    ],
)
def test_collect_expected_files_for_aov(
    files: list[str],
    expected: list[str] | str,
) -> None:
    """Keep frame sequences as lists and non-sequence files as strings."""
    assert _collect_expected_files_for_aov(files) == expected


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([], "Only one image sequence type is expected"),
        (
            ["beauty.exr", "depth.exr"],
            "Found multiple non related files",
        ),
        (
            [
                "beauty.1001.exr",
                "beauty.1002.exr",
                "depth.1001.exr",
                "depth.1002.exr",
            ],
            "Only one image sequence type is expected",
        ),
    ],
)
def test_collect_expected_files_for_aov_rejects_invalid_files(
    files: list[str],
    message: str,
) -> None:
    """Reject unrelated files and multiple sequences as before."""
    with pytest.raises(ValueError, match=message):
        _collect_expected_files_for_aov(files)


@pytest.mark.parametrize(
    ("override_existing", "expected_copied"),
    [
        (True, [1001, 1002]),
        (False, [1001, 1002, 1003, 1004]),
    ],
)
def test_copy_extend_frames(
    tmp_path_factory, override_existing: bool, expected_copied: list[int]
) -> None:
    """Frames of previous version are copied and added to representation.

    Previous version has frames 1001-1004, the new render 1003-1006.
    """
    tmp_path = tmp_path_factory.mktemp("extend_frames")
    publish_dir = tmp_path / "publish"
    publish_dir.mkdir()
    for frame in range(1001, 1005):
        (publish_dir / f"sh010_renderMain_v001.{frame}.exr").write_text(
            f"previous {frame}"
        )
    render_dir = tmp_path / "render"

    anatomy = mock.Mock()
    anatomy.fill_root.side_effect = lambda path: path.format(
        root={"work": str(tmp_path)}
    )
    instance_data = {
        "folderPath": "/shots/sh010",
        "productName": "renderMain",
        "overrideExistingFrame": override_existing,
    }
    representation = {
        "ext": "exr",
        "files": [f"render.{frame}.exr" for frame in range(1003, 1007)],
        "stagingDir": "{root[work]}/render",
        "frameStart": 1003,
        "frameEnd": 1006,
    }
    src_repre_entity = {
        "context": {"ext": "exr"},
        "files": [
            {"path": "{root[work]}/publish/" + path.name}
            for path in publish_dir.iterdir()
        ],
    }
    with mock.patch.object(pyblish_functions, "ayon_api") as ayon_api:
        ayon_api.get_folder_by_path.return_value = {"id": "folder"}
        ayon_api.get_last_version_by_product_name.return_value = {
            "id": "version"
        }
        ayon_api.get_representations.return_value = [src_repre_entity]
        copy_extend_frames(instance_data, representation, "test", anatomy)

    assert representation["files"] == [
        f"render.{frame}.exr" for frame in range(1001, 1007)
    ]
    assert representation["frameStart"] == 1001
    assert representation["frameEnd"] == 1006
    assert sorted(path.name for path in render_dir.iterdir()) == [
        f"render.{frame}.exr" for frame in expected_copied
    ]
    assert (render_dir / "render.1001.exr").read_text() == "previous 1001"
