"""Tests for output file cleanup of ExtractReviewSlate."""
from __future__ import annotations

import os
from pathlib import Path

import pyblish.api
import pytest

from ayon_core.plugins.publish import extract_review_slate
from ayon_core.plugins.publish.extract_review_slate import ExtractReviewSlate

VIDEO_STREAMS = [{
    "codec_type": "video",
    "width": 1920,
    "height": 1080,
    "r_frame_rate": "25/1",
}]


@pytest.fixture
def work_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("review_slate")


@pytest.fixture
def fake_ffmpeg(monkeypatch, work_dir):
    """Fake ffprobe/ffmpeg calls, ffmpeg only writes its output file."""
    slate_path = work_dir / "slate.png"
    slate_path.write_bytes(b"png")

    def _run_subprocess(args, **kwargs):
        # Slate video is rendered with a shell command string
        if isinstance(args, str):
            output_path = str(slate_path.with_suffix(".mov"))
        else:
            output_path = args[-1]
        Path(output_path).write_bytes(b"mov")

    monkeypatch.setattr(
        extract_review_slate, "get_ffprobe_streams", lambda *a: VIDEO_STREAMS
    )
    monkeypatch.setattr(
        extract_review_slate,
        "get_ffmpeg_tool_args",
        lambda tool, *args: [tool, *args],
    )
    monkeypatch.setattr(
        extract_review_slate, "run_subprocess", _run_subprocess
    )
    monkeypatch.setattr(
        ExtractReviewSlate,
        "_get_format_codec_args",
        lambda self, repre: ([], []),
    )
    return str(slate_path)


def _create_instance(
    staging_dir: Path, slate_path: str
) -> pyblish.api.Instance:
    staging_dir.mkdir()
    (staging_dir / "review_h264.mov").write_bytes(b"mov")

    context = pyblish.api.Context()
    context.data["cleanupFullPaths"] = []
    instance = context.create_instance("reviewMain")
    instance.data.update({
        "family": "review",
        "families": [],
        "fps": 25.0,
        "slateFrames": {"*": slate_path},
        "representations": [{
            "name": "h264",
            "ext": "mov",
            "files": "review_h264.mov",
            "stagingDir": str(staging_dir),
            "tags": ["review", "slate-frame"],
            "outputDef": {"input": []},
        }],
    })
    return instance


def test_slate_output_is_marked_for_cleanup(work_dir, fake_ffmpeg):
    """Slated review file is cleaned up after publish like other reviews."""
    staging_dir = work_dir / "staging"
    instance = _create_instance(staging_dir, fake_ffmpeg)

    ExtractReviewSlate().process(instance)

    repre = instance.data["representations"][0]
    assert repre["files"] == "review_h264_slate.mov"
    output_path = os.path.join(str(staging_dir), "review_h264_slate.mov")
    assert os.path.exists(output_path)
    assert output_path in instance.context.data["cleanupFullPaths"]


@pytest.mark.parametrize("persistent_on", ["instance", "representation"])
def test_slate_output_in_persistent_staging_dir_is_kept(
    work_dir, fake_ffmpeg, persistent_on
):
    """Files in a persistent staging dir are not marked for cleanup."""
    instance = _create_instance(work_dir / "staging", fake_ffmpeg)
    if persistent_on == "instance":
        instance.data["stagingDir_persistent"] = True
    else:
        instance.data["representations"][0]["stagingDir_persistent"] = True

    ExtractReviewSlate().process(instance)

    assert instance.context.data["cleanupFullPaths"] == []
