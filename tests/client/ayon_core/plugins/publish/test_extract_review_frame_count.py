"""Tests for how ExtractReview limits ffmpeg output to the frame range."""
from __future__ import annotations

from pathlib import Path

import pyblish.api
import pytest

from ayon_core.plugins.publish import extract_review
from ayon_core.plugins.publish.extract_review import ExtractReview


def _ffmpeg_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: list[str] | str,
    output_ext: str,
    tags: list[str],
    handles: int = 0,
) -> list[str]:
    monkeypatch.setattr(
        extract_review, "get_ffmpeg_tool_args", lambda tool: [tool]
    )
    monkeypatch.setattr(
        ExtractReview, "rescaling_filters", lambda *args, **kwargs: []
    )

    context = pyblish.api.Context()
    instance = context.create_instance("review")
    instance.data.update({
        "fps": 25.0,
        "frameStart": 1001,
        "frameEnd": 1050,
        "handleStart": handles,
        "handleEnd": handles,
    })
    repre = {
        "name": "review",
        "ext": "exr",
        "files": files,
        "stagingDir": str(tmp_path / "input"),
    }
    output_def = {
        "ext": output_ext,
        "tags": tags,
        "filename_suffix": "review",
        "ffmpeg_args": {},
    }
    new_repre = {"stagingDir": str(tmp_path / "output"), "tags": tags}

    plugin = ExtractReview()
    temp_data = plugin.prepare_temp_data(instance, repre, output_def)
    return plugin._ffmpeg_arguments(
        output_def, instance, new_repre, temp_data, {}, None
    )


def _option_value(args: list[str], option: str) -> str | None:
    if option not in args:
        return None
    return args[args.index(option) + 1]


def test_sequence_to_video_limits_output_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Video made from a sequence stops after the instance frame range.

    The input `-to` duration alone is ignored by ffmpeg when the resolution
    changes mid-sequence, e.g. leftover frames from an older render.
    """
    files = [f"render.{frame}.exr" for frame in range(1001, 1101)]
    args = _ffmpeg_args(tmp_path, monkeypatch, files, "mp4", [])

    assert _option_value(args, "-t") == "2.0"
    assert "-frames:v" not in args


def test_sequence_to_sequence_limits_output_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [f"render.{frame}.exr" for frame in range(1001, 1101)]
    args = _ffmpeg_args(tmp_path, monkeypatch, files, "png", [])

    assert _option_value(args, "-frames:v") == "50"
    assert "-t" not in args


def test_sequence_to_video_without_handles_limits_output_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [f"render.{frame}.exr" for frame in range(996, 1056)]
    args = _ffmpeg_args(
        tmp_path, monkeypatch, files, "mp4", ["no-handles"], handles=5
    )

    assert args.count("-t") == 1
    assert _option_value(args, "-t") == "2.0"


def test_video_input_does_not_limit_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = _ffmpeg_args(tmp_path, monkeypatch, "review.mov", "mp4", [])

    assert "-t" not in args
    assert "-frames:v" not in args
