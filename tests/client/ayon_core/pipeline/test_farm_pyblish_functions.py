"""Tests for farm publish file collection."""

from __future__ import annotations

from unittest import mock

import pyblish.api
import pytest

from ayon_core.pipeline.farm.pyblish_functions import (
    _collect_expected_files_for_aov,
    create_skeleton_instance,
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


def _render_instance(**data) -> pyblish.api.Instance:
    context = pyblish.api.Context()
    anatomy = mock.Mock()
    anatomy.find_root_template_from_path.return_value = (
        True, "{root[work]}/shot.ma"
    )
    context.data["anatomy"] = anatomy
    instance = context.create_instance("renderMain")
    instance.data.update({
        "productName": "renderMain",
        "task": "lighting",
        "folderPath": "/shots/sh010",
        "families": ["render.farm"],
        "frameStart": 1001,
        "frameEnd": 1010,
        "handleStart": 0,
        "handleEnd": 0,
        "fps": 25.0,
        "source": "/work/shot.ma",
        **data,
    })
    return instance


def test_create_skeleton_instance_keeps_burnin_data_members() -> None:
    """Burnin data collected in the host reaches the farm publish job."""
    # Animated focal length: one value per frame
    burnin_data = {"focalLength": [35.0, 40.0, 50.0]}
    instance = _render_instance(burninDataMembers=burnin_data)

    skeleton = create_skeleton_instance(instance)

    skeleton_data = skeleton["burninDataMembers"]
    assert skeleton_data == {"focalLength": [35.0, 40.0, 50.0]}
    # The skeleton must not share the dict or its values with the source
    # instance
    assert skeleton_data is not burnin_data
    assert skeleton_data["focalLength"] is not burnin_data["focalLength"]


def test_create_skeleton_instance_without_burnin_data_members() -> None:
    """Instances without burnin data get an empty dict."""
    skeleton = create_skeleton_instance(_render_instance())

    assert skeleton["burninDataMembers"] == {}
