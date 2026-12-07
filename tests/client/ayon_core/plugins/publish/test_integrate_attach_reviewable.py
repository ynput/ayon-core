import os

import pyblish.api
import pytest

from ayon_core.pipeline import PublishError
from ayon_core.plugins.publish.extract_burnin import ExtractBurnin
from ayon_core.plugins.publish.extract_review_slate import ExtractReviewSlate
from ayon_core.plugins.publish.integrate_attach_reviewable import (
    AttachReviewables,
)


def _context(tmp_path):
    context = pyblish.api.Context()
    context.data.update({
        "cleanupFullPaths": [],
        "projectName": "test_project",
        "version": 2,
    })

    staging_dir = tmp_path / "review"
    staging_dir.mkdir(exist_ok=True)
    source_file = staging_dir / "review.mov"
    source_file.write_bytes(b"review")

    source = context.create_instance("review")
    source.data.update({
        "families": ["review"],
        "instance_id": "review-id",
        "frameStart": 1001,
        "frameEnd": 1100,
        "handleStart": 10,
        "handleEnd": 12,
        "slateFrames": {"*": "slate.png"},
        "publish_attributes": {
            "AttachReviewables": {"attach": ["target-a", "target-b"]}
        },
        "representations": [{
            "name": "review_mov",
            "files": source_file.name,
            "stagingDir": str(staging_dir),
            "tags": ["review", "burnin"],
            "reviewFrameStart": 1001,
            "reviewFrameEnd": 1100,
            "reviewHandleStart": 10,
            "reviewHandleEnd": 12,
        }],
    })

    target_a = context.create_instance("targetA")
    target_a.data.update({
        "instance_id": "target-a",
        "families": ["model"],
        "version": 5,
    })
    target_b = context.create_instance("targetB")
    target_b.data.update({
        "instance_id": "target-b",
        "families": ["render"],
        "version": 8,
    })
    return context, source, target_a, target_b, source_file


def test_attach_copies_files_to_each_target(tmp_path):
    context, source, target_a, target_b, source_file = _context(tmp_path)

    AttachReviewables().process(source)

    assert source.data["representations"] == []
    assert source.data["integrate"] is False
    target_repres = [
        target_a.data["representations"][0],
        target_b.data["representations"][0],
    ]
    assert target_repres[0]["reviewFrameStart"] == 1001
    assert target_repres[0]["reviewFrameEnd"] == 1100
    assert "frameStart" not in target_repres[0]
    assert target_a.data["slateFrames"] == {"*": "slate.png"}
    assert target_b.data["slateFrames"] == {"*": "slate.png"}
    assert target_repres[0]["stagingDir"] != target_repres[1]["stagingDir"]
    assert all(
        os.path.isfile(os.path.join(repre["stagingDir"], repre["files"]))
        for repre in target_repres
    )
    assert source_file.read_bytes() == b"review"
    assert all(
        os.path.join(repre["stagingDir"], repre["files"])
        in context.data["cleanupFullPaths"]
        for repre in target_repres
    )


def test_attach_keeps_non_review_source_representations(tmp_path):
    _, source, target_a, _, _ = _context(tmp_path)
    source.data["representations"].append({
        "name": "render",
        "files": "render.exr",
        "tags": ["render"],
    })

    AttachReviewables().process(source)

    assert len(source.data["representations"]) == 1
    assert source.data.get("integrate") is not False
    assert len(target_a.data["representations"]) == 1


def test_attach_copies_frame_fallback_from_source_instance(tmp_path):
    _, source, target_a, _, _ = _context(tmp_path)
    for key in (
        "reviewFrameStart",
        "reviewFrameEnd",
        "reviewHandleStart",
        "reviewHandleEnd",
    ):
        source.data["representations"][0].pop(key)

    AttachReviewables().process(source)

    attached = target_a.data["representations"][0]
    assert attached["reviewFrameStart"] == 1001
    assert attached["reviewFrameEnd"] == 1100
    assert attached["reviewHandleStart"] == 10
    assert attached["reviewHandleEnd"] == 12


def test_attach_rejects_missing_files(tmp_path):
    context, source, _, _, _ = _context(tmp_path)
    source.data["representations"][0]["files"] = []

    with pytest.raises(PublishError, match="without files"):
        AttachReviewables().process(source)

    assert not context.data["cleanupFullPaths"]


def test_attach_rejects_duplicate_staging_filenames(tmp_path):
    context, source, _, _, source_file = _context(tmp_path)
    other_file = source_file.parent / "other" / source_file.name
    other_file.parent.mkdir()
    other_file.write_bytes(b"other")
    source.data["representations"][0]["files"] = [
        source_file.name,
        str(other_file),
    ]

    with pytest.raises(PublishError, match="same staging filename"):
        AttachReviewables().process(source)

    assert not context.data["cleanupFullPaths"]


def test_burnin_prefers_representation_frame_data():
    context = pyblish.api.Context()
    context.data.update({"version": 2, "handleStart": 1, "handleEnd": 2})
    instance = context.create_instance("target")
    instance.data.update({
        "families": ["model"],
        "version": 5,
        "comment": "",
        "anatomyData": {"version": 5},
        "frameStart": 1,
        "frameEnd": 2,
    })

    burnin_data, temp_data = ExtractBurnin().prepare_basic_data(
        instance,
        {
            "reviewFrameStart": 1001,
            "reviewFrameEnd": 1100,
            "reviewHandleStart": 10,
            "reviewHandleEnd": 12,
        },
    )

    assert burnin_data["version"] == 5
    assert temp_data["frame_start"] == 1001
    assert temp_data["frame_end"] == 1100
    assert temp_data["frame_start_handle"] == 991
    assert temp_data["frame_end_handle"] == 1112


def test_plugins_run_without_review_family_filter():
    assert AttachReviewables.order < ExtractBurnin.order
    assert ExtractBurnin.families == ["*"]
    assert ExtractReviewSlate.families == ["*"]
