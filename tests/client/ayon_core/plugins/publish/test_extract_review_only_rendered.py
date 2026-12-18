"""ExtractReview 'only_rendered' tests with real ffmpeg.

Each source frame is a flat gray image whose gray value encodes the frame
number, so the output frames can be traced back to the source frames.
"""
from __future__ import annotations

import os
import subprocess

import pyblish.api
import pytest

from ayon_core.lib import get_ffmpeg_tool_args, get_ffmpeg_tool_path
from ayon_core.plugins.publish.extract_review import ExtractReview

FIRST_SOURCE_FRAME = 996
FRAME_START = 1001
FRAME_END = 1010
HANDLES = 5
LAST_SOURCE_FRAME = FRAME_END + HANDLES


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


def _gray_for_frame(frame: int) -> int:
    return (frame - FIRST_SOURCE_FRAME) * 10 + 5


def _frame_for_gray(gray: int) -> int:
    return round((gray - 5) / 10) + FIRST_SOURCE_FRAME


def _render_source_sequence(
    staging_dir: str, frames: list[int]
) -> list[str]:
    filenames = []
    for frame in frames:
        filename = f"render.{frame:04d}.png"
        gray = _gray_for_frame(frame)
        color = f"0x{gray:02X}{gray:02X}{gray:02X}"
        subprocess.run(
            get_ffmpeg_tool_args(
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", f"color=c={color}:s=64x64:d=1",
                "-frames:v", "1",
                os.path.join(staging_dir, filename),
            ),
            check=True,
        )
        filenames.append(filename)
    return filenames


def _read_gray(path: str) -> int:
    output = subprocess.run(
        get_ffmpeg_tool_args(
            "ffmpeg", "-v", "error", "-i", path,
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-",
        ),
        check=True,
        capture_output=True,
    ).stdout
    return output[len(output) // 2]


def _output_def(name: str, tags: list[str]) -> dict:
    return {
        "name": name,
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
        "fill_missing_frames": "only_rendered",
    }


def _create_instance(staging_dir: str, files: list[str]):
    context = pyblish.api.Context()
    context.data["hostName"] = "traypublisher"
    context.data["projectName"] = "test"
    context.data["cleanupFullPaths"] = []
    context.data["handleStart"] = HANDLES
    context.data["handleEnd"] = HANDLES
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
        "fps": 25.0,
        "review": True,
        "representations": [{
            "name": "png",
            "ext": "png",
            "files": files,
            "stagingDir": staging_dir,
            "tags": ["review"],
        }],
    })
    return instance


def _run_extract_review(tmp_path, tags: list[str], frames: list[int]):
    staging_dir = str(tmp_path)
    files = _render_source_sequence(staging_dir, frames)
    instance = _create_instance(staging_dir, files)

    plugin = ExtractReview()
    plugin.profiles = [{
        "product_base_types": [],
        "host_names": [],
        "task_types": [],
        "outputs": [_output_def("review", tags)],
    }]
    plugin.process(instance)

    new_repres = [
        repre
        for repre in instance.data["representations"]
        if repre.get("outputName")
    ]
    assert len(new_repres) == 1
    return new_repres[0]


def _source_frames_of_output(repre: dict) -> list[int]:
    return [
        _frame_for_gray(_read_gray(os.path.join(repre["stagingDir"], name)))
        for name in repre["files"]
    ]


@pytest.mark.parametrize(
    "frames",
    [
        # Full frame range with handles
        list(range(FIRST_SOURCE_FRAME, LAST_SOURCE_FRAME + 1)),
        # Only part of the frame range was rendered
        list(range(FRAME_START, FRAME_START + 5)),
    ],
)
def test_review_only_rendered_sequence_output(tmp_path, frames):
    """Image sequence output keeps the frame numbers of rendered frames.

    The representation must list the files ffmpeg wrote, and each output
    frame must be made from the source frame with the same number.
    """
    repre = _run_extract_review(tmp_path, tags=[], frames=frames)
    missing = [
        name
        for name in repre["files"]
        if not os.path.exists(os.path.join(repre["stagingDir"], name))
    ]
    assert not missing, (missing[:3], repre["ffmpeg_cmd"])
    assert _source_frames_of_output(repre) == frames
