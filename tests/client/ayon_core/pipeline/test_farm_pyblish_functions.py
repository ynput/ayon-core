"""Tests for farm publish file collection."""

from __future__ import annotations

import pytest

from ayon_core.pipeline.farm.pyblish_functions import (
    _collect_expected_files_for_aov,
    convert_frames_str_to_list,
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
    ("frames", "expected"),
    [
        ("1001", [1001]),
        ("1002,1004", [1002, 1004]),
        ("1003-1005", [1003, 1004, 1005]),
        ("1001-1021x5", [1001, 1006, 1011, 1016, 1021]),
        ("-2-2x1", [-2, -1, 0, 1, 2]),
        ("-5--3", [-5, -4, -3]),
        ("1001-1011x5,1020-1022", [1001, 1006, 1011, 1020, 1021, 1022]),
    ],
)
def test_convert_frames_str_to_list(frames: str, expected: list[int]) -> None:
    """Negative ranges work and a step applies only to its own range."""
    assert convert_frames_str_to_list(frames) == expected
