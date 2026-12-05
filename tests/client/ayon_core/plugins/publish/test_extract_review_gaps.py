"""Review of a sequence with gaps keeps the rendered frame numbers."""
from __future__ import annotations

import os

import pyblish.api
import pytest

from ayon_core.plugins.publish import extract_review
from ayon_core.plugins.publish.extract_burnin import ExtractBurnin
from ayon_core.plugins.publish.extract_review import ExtractReview

RENDERED_FRAMES = [1003, 1005, 1007]


def _create_instance() -> pyblish.api.Instance:
    context = pyblish.api.Context()
    context.data.update({
        "cleanupFullPaths": [],
        "cleanupEmptyDirs": [],
    })
    instance = context.create_instance("renderMain")
    instance.data.update({
        "families": ["render", "review"],
        "frameStart": 1003,
        "frameEnd": 1008,
        "handleStart": 0,
        "handleEnd": 0,
        "fps": 25.0,
        "anatomyData": {},
        "representations": [],
    })
    return instance


def test_only_rendered_review_stores_rendered_frames(tmp_path, monkeypatch):
    """Review made only from rendered frames records their frame numbers.

    The frames are stored in the same order as the files are passed to
    ffmpeg, so a burnin can show the real frame number for each frame.
    """
    instance = _create_instance()
    staging_dir = str(tmp_path)
    src_repre = {
        "name": "exr",
        "ext": "exr",
        "files": [
            f"render.{frame}.exr" for frame in reversed(RENDERED_FRAMES)
        ],
        "stagingDir": staging_dir,
        "tags": ["review"],
    }
    output_def = {
        "name": "h264",
        "ext": "mp4",
        "filename_suffix": "h264",
        "tags": ["burnin"],
        "burnins": [],
        "fill_missing_frames": "only_rendered",
    }

    ffmpeg_input_paths = []

    def _ffmpeg_arguments(
        self, output_def, instance, new_repre, temp_data, *args
    ):
        ffmpeg_input_paths.extend(temp_data.explicit_input_paths)
        new_repre["ext"] = "mp4"
        new_repre["files"] = "render_h264.mp4"
        return ["ffmpeg"]

    monkeypatch.setattr(ExtractReview, "_ffmpeg_arguments", _ffmpeg_arguments)
    monkeypatch.setattr(
        extract_review, "run_subprocess", lambda *args, **kwargs: None
    )

    ExtractReview()._render_output_definitions(
        instance, src_repre, staging_dir, [output_def], ""
    )

    (review_repre,) = instance.data["representations"]
    assert review_repre["frames"] == RENDERED_FRAMES
    assert [os.path.basename(path) for path in ffmpeg_input_paths] == [
        f"render.{frame}.exr" for frame in RENDERED_FRAMES
    ]


def test_burnin_current_frame_uses_representation_frames():
    """Burnin shows the representation's frames instead of counting up."""
    instance = _create_instance()
    temp_data = {
        "frame_start": 1003,
        "frame_end": 1008,
        "frame_start_handle": 1003,
        "frame_end_handle": 1008,
    }

    burnin_data = {}
    repre = {"name": "h264", "tags": [], "frames": RENDERED_FRAMES}
    ExtractBurnin().prepare_repre_data(
        instance, repre, burnin_data, dict(temp_data)
    )
    assert burnin_data["current_frame"] == RENDERED_FRAMES

    burnin_data = {}
    repre = {"name": "h264", "tags": []}
    ExtractBurnin().prepare_repre_data(
        instance, repre, burnin_data, dict(temp_data)
    )
    assert "current_frame" not in burnin_data


@pytest.mark.parametrize("fill_missing_frames", [
    "only_rendered",
    "closest_existing",
])
def test_gaps_are_filled_from_converted_input(
    tmp_path_factory, monkeypatch, fill_missing_frames
):
    """Gaps are filled from the converted files that ffmpeg reads.

    Inputs ffmpeg can't read directly (e.g. DWAA compressed exr) are
    converted to a temporary folder, which becomes the source
    representation's staging dir while the outputs are rendered.
    """
    instance = _create_instance()
    src_staging_dir = str(tmp_path_factory.mktemp("render"))
    converted_dir = tmp_path_factory.mktemp("converted")
    files = [f"render.{frame}.exr" for frame in RENDERED_FRAMES]
    for filename in files:
        (converted_dir / filename).write_bytes(b"")

    src_repre = {
        "name": "exr",
        "ext": "exr",
        "files": files,
        "stagingDir": str(converted_dir),
        "tags": ["review"],
    }
    output_def = {
        "name": "h264",
        "ext": "mp4",
        "filename_suffix": "h264",
        "tags": [],
        "burnins": [],
        "fill_missing_frames": fill_missing_frames,
    }

    ffmpeg_input_paths = []

    def _ffmpeg_arguments(
        self, output_def, instance, new_repre, temp_data, *args
    ):
        ffmpeg_input_paths.extend(temp_data.explicit_input_paths)
        ffmpeg_input_paths.extend(temp_data.filled_files.values())
        new_repre["ext"] = "mp4"
        new_repre["files"] = "render_h264.mp4"
        return ["ffmpeg"]

    monkeypatch.setattr(ExtractReview, "_ffmpeg_arguments", _ffmpeg_arguments)
    monkeypatch.setattr(
        extract_review, "run_subprocess", lambda *args, **kwargs: None
    )

    ExtractReview()._render_output_definitions(
        instance, src_repre, src_staging_dir, [output_def], ""
    )

    assert ffmpeg_input_paths
    for path in ffmpeg_input_paths:
        assert os.path.dirname(os.path.abspath(path)) == str(converted_dir)
    assert os.listdir(src_staging_dir) == []
