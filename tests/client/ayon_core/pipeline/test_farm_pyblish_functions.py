"""Tests for farm publish helpers."""

from __future__ import annotations

import pyblish.api
import pytest

from ayon_core.pipeline.farm.pyblish_functions import (
    _collect_expected_files_for_aov,
    convert_frames_str_to_list,
    create_skeleton_instance,
    create_skeleton_instance_cache,
)
from ayon_core.pipeline.publish import PublishError


class _Anatomy:
    def find_root_template_from_path(self, path):
        return True, path


def _make_instance(families: list[str]) -> pyblish.api.Instance:
    context = pyblish.api.Context()
    context.data["anatomy"] = _Anatomy()
    instance = context.create_instance("renderMain")
    instance.data.update({
        "productName": "renderMain",
        "productType": "render",
        "productBaseType": "render",
        "task": "lighting",
        "folderPath": "/shots/sh010",
        "families": families,
        "frameStart": 1001,
        "frameEnd": 1010,
        "handleStart": 0,
        "handleEnd": 0,
        "fps": 25.0,
        "source": "/work/sh010_lighting_v001.ma",
    })
    return instance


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
    ("source_families", "families_transfer", "expected"),
    [
        (["render.farm", "ftrack"], None, ["render", "ftrack"]),
        (["render.farm", "ftrack"], ["ftrack"], ["render", "ftrack"]),
        (
            ["render.farm", "slate", "ftrack"],
            ["slate"],
            ["render", "slate", "ftrack"],
        ),
        (["render.farm"], None, ["render"]),
    ],
)
def test_create_skeleton_instance_transfers_ftrack_family(
    source_families: list[str],
    families_transfer: list[str] | None,
    expected: list[str],
) -> None:
    """Keep 'ftrack' from the source instance without passing it in."""
    skeleton = create_skeleton_instance(
        _make_instance(source_families),
        families_transfer=families_transfer,
    )
    assert skeleton["families"] == expected


@pytest.mark.parametrize(
    ("source_families", "expected"),
    [
        (["ftrack"], ["render", "pointcache", "ftrack"]),
        ([], ["render", "pointcache"]),
    ],
)
def test_create_skeleton_instance_cache_transfers_ftrack_family(
    source_families: list[str],
    expected: list[str],
) -> None:
    """Keep 'ftrack' from the source instance for farm caches."""
    instance = _make_instance(source_families)
    instance.data["productType"] = "pointcache"
    instance.data["productBaseType"] = "pointcache"
    skeleton = create_skeleton_instance_cache(instance)
    assert skeleton["families"] == expected


@pytest.mark.parametrize(
    ("frames", "expected"),
    [
        ("1001", [1001]),
        ("1002,1004", [1002, 1004]),
        ("1003-1005", [1003, 1004, 1005]),
        ("1001-1021x5", [1001, 1006, 1011, 1016, 1021]),
        ("1001-1011x5,1020-1022", [1001, 1006, 1011, 1020, 1021, 1022]),
        (" 1001 , 1003-1004 ", [1001, 1003, 1004]),
    ],
)
def test_convert_frames_str_to_list(frames: str, expected: list[int]) -> None:
    """A step applies only to its own range."""
    assert convert_frames_str_to_list(frames) == expected


@pytest.mark.parametrize("frames", ["-5", "-2-2", "-5--3", "1-x", "a"])
def test_convert_frames_str_to_list_rejects_invalid(frames: str) -> None:
    """Negative or malformed frames fail the publish with a clear message."""
    with pytest.raises(PublishError, match="Invalid frames"):
        convert_frames_str_to_list(frames)
