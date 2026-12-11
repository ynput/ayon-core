"""ExtractReview '{timecode}' fill data tests with real ffmpeg."""
from __future__ import annotations

import os
import subprocess

import pyblish.api
import pytest

from ayon_core.lib import get_ffmpeg_tool_args, get_ffmpeg_tool_path
from ayon_core.plugins.publish.extract_review import (
    ExtractReview,
    frame_to_timecode,
)

FRAME_START = 1001
FRAME_END = 1003
HANDLES = 2
FPS = 25.0


def _has_ffmpeg() -> bool:
    try:
        return bool(get_ffmpeg_tool_path("ffmpeg"))
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _has_ffmpeg(), reason="ffmpeg is not available"
)


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Give every test its own directory.

    The `pytest-ayon` plugin replaces the built-in `tmp_path` fixture with a
    session-scoped one, which would share files between tests.
    """
    return tmp_path_factory.mktemp("test")


def _render_source_sequence(staging_dir: str) -> list[str]:
    filenames = []
    for frame in range(FRAME_START - HANDLES, FRAME_END + HANDLES + 1):
        filename = f"render.{frame:04d}.png"
        subprocess.run(
            get_ffmpeg_tool_args(
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=gray:s=16x16:d=1",
                "-frames:v", "1",
                os.path.join(staging_dir, filename),
            ),
            check=True,
        )
        filenames.append(filename)
    return filenames


def _output_def(tags: list[str]) -> dict:
    return {
        "name": "review",
        "ext": "png",
        "tags": tags,
        "burnins": [],
        "ffmpeg_args": {
            "video_filters": [],
            "audio_filters": [],
            "input": [],
            "output": ["-metadata timecode={timecode}"],
        },
        "filter": {
            "families": [],
            "product_names": [],
            "custom_tags": [],
            "single_frame_filter": "everytime",
        },
        "overscan_crop": "",
        "overscan_color": [0, 0, 0, 0.0],
        "width": 0,
        "height": 0,
        "scale_pixel_aspect": True,
        "bg_color": [0, 0, 0, 0.0],
        "letter_box": {
            "enabled": False,
            "ratio": 0.0,
            "fill_color": [0, 0, 0, 1.0],
            "line_thickness": 0,
            "line_color": [255, 0, 0, 1.0],
        },
        "fill_missing_frames": "closest_existing",
    }


def _run_extract_review(staging_dir: str, tags: list[str]) -> dict:
    context = pyblish.api.Context()
    context.data["hostName"] = "traypublisher"
    context.data["projectName"] = "test"
    context.data["cleanupFullPaths"] = []
    context.data["project_settings"] = {
        "core": {"reviewable_layers": {"review_layers": []}}
    }
    instance = context.create_instance("renderMain")
    instance.data.update({
        "family": "render",
        "families": ["review"],
        "productName": "renderMain",
        "productType": "render",
        "anatomyData": {"task": {"name": "comp", "type": "Compositing"}},
        "frameStart": FRAME_START,
        "frameEnd": FRAME_END,
        "handleStart": HANDLES,
        "handleEnd": HANDLES,
        "fps": FPS,
        "review": True,
        "representations": [{
            "name": "png",
            "ext": "png",
            "files": _render_source_sequence(staging_dir),
            "stagingDir": staging_dir,
            "tags": ["review"],
        }],
    })

    plugin = ExtractReview()
    plugin.profiles = [{
        "product_base_types": [],
        "host_names": [],
        "task_types": [],
        "outputs": [_output_def(tags)],
    }]
    plugin.process(instance)

    new_repres = [
        repre
        for repre in instance.data["representations"]
        if repre.get("outputName")
    ]
    assert len(new_repres) == 1
    return new_repres[0]


@pytest.mark.parametrize(
    "tags, first_frame",
    [
        ([], FRAME_START - HANDLES),
        (["no-handles"], FRAME_START),
    ],
)
def test_review_timecode_matches_output_first_frame(
    tmp_path, tags, first_frame
):
    """'{timecode}' must be the timecode of the first output frame."""
    repre = _run_extract_review(str(tmp_path), tags)
    expected = frame_to_timecode(first_frame, FPS)
    assert f"timecode={expected}" in repre["ffmpeg_cmd"]
