"""Thumbnail handling of the AttachReviewables plugin."""
from __future__ import annotations

import pyblish.api
import pytest

from ayon_core.plugins.publish.integrate_attach_reviewable import (
    AttachReviewables,
)


def _thumbnail(source: str, tags: list[str] | None = None) -> dict:
    return {
        "name": "thumbnail",
        "files": f"{source}_thumb.jpg",
        "tags": ["thumbnail"] + (tags or []),
    }


def _create_target(
    context: pyblish.api.Context,
    representations: list[dict],
) -> pyblish.api.Instance:
    target = context.create_instance("target")
    target.data["instance_id"] = "target"
    target.data["representations"] = representations
    return target


def _attach_reviewable(
    context: pyblish.api.Context,
    name: str,
    thumbnail_tags: list[str] | None = None,
) -> pyblish.api.Instance:
    reviewable = context.create_instance(name)
    reviewable.data["publish_attributes"] = {
        "AttachReviewables": {"attach": ["target"]}
    }
    reviewable.data["representations"] = [
        {"name": "review", "files": f"{name}.mp4", "tags": []},
        _thumbnail(name, thumbnail_tags),
    ]
    AttachReviewables().process(reviewable)
    return reviewable


def _thumbnail_files(instance: pyblish.api.Instance) -> list[str]:
    return [
        repre["files"]
        for repre in instance.data["representations"]
        if repre["name"] == "thumbnail"
    ]


@pytest.mark.parametrize(
    "target_tags, reviewable_tags, expected",
    [
        ([], [], "target_thumb.jpg"),
        ([], ["delete"], "target_thumb.jpg"),
        (["delete"], ["delete"], "target_thumb.jpg"),
        (["delete"], [], "review_thumb.jpg"),
    ],
)
def test_attach_keeps_one_thumbnail(
    target_tags, reviewable_tags, expected
) -> None:
    """Target keeps its thumbnail unless only the attached one integrates."""
    context = pyblish.api.Context()
    target = _create_target(context, [
        {"name": "png", "files": "target.png", "tags": []},
        _thumbnail("target", target_tags),
    ])

    reviewable = _attach_reviewable(context, "review", reviewable_tags)

    assert _thumbnail_files(target) == [expected]
    assert "review.mp4" in [
        repre["files"] for repre in target.data["representations"]
    ]
    assert reviewable.data["integrate"] is False


def test_attach_adds_thumbnail_to_target_without_one() -> None:
    """Target without thumbnail gets the first attached thumbnail."""
    context = pyblish.api.Context()
    target = _create_target(context, [])

    for name in ("reviewA", "reviewB"):
        _attach_reviewable(context, name)

    assert _thumbnail_files(target) == ["reviewA_thumb.jpg"]
