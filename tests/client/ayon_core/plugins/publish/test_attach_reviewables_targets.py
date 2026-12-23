"""Target handling of the AttachReviewables plugin."""
from __future__ import annotations

import pyblish.api
import pytest

from ayon_core.plugins.publish.integrate_attach_reviewable import (
    AttachReviewables,
)


def _create_instance(
    context: pyblish.api.Context,
    name: str,
    product_base_type: str | None,
    representations: list[dict],
) -> pyblish.api.Instance:
    instance = context.create_instance(name)
    instance.data["instance_id"] = name
    instance.data["productBaseType"] = product_base_type
    instance.data["representations"] = representations
    return instance


def _repre(name: str, files: str, tags: list[str] | None = None) -> dict:
    return {"name": name, "files": files, "tags": tags or []}


def _files(instance: pyblish.api.Instance) -> list[str]:
    return [repre["files"] for repre in instance.data["representations"]]


def _review_repres(name: str) -> list[dict]:
    return [
        _repre("png", f"{name}.1001.png", ["review", "delete"]),
        _repre("h264", f"{name}_h264.mp4", ["review"]),
        {"name": "thumbnail", "files": f"{name}_thumb.jpg", "thumbnail": True},
    ]


def test_attach_nested_review_keeps_product() -> None:
    """Product with a nested review attaches only its review media.

    Maya merges a review whose members contain a model instance into that
    model instance, including the review's 'attach' targets. The model's own
    files must not move to the targets, e.g. its '.ma' would clash with the
    workfile's '.ma', and the model must still publish.
    """
    context = pyblish.api.Context()
    ass = _create_instance(context, "assMain", "ass", [
        _repre("ass", "assMain.ass"),
    ])
    workfile = _create_instance(context, "workfileMain", "workfile", [
        _repre("ma", "workfile.ma"),
    ])
    model = _create_instance(context, "modelMain", "model", [
        _repre("ma", "modelMain.ma"),
        _repre("abc", "modelMain.abc"),
        *_review_repres("modelMain"),
    ])
    model.data["families"] = ["model", "review"]
    model.data["publish_attributes"] = {
        "AttachReviewables": {
            "attach": ["assMain", "modelMain", "workfileMain"]
        }
    }

    AttachReviewables().process(model)

    review_files = [
        "modelMain.1001.png", "modelMain_h264.mp4", "modelMain_thumb.jpg"
    ]
    assert _files(ass) == ["assMain.ass", *review_files]
    assert _files(workfile) == ["workfile.ma", *review_files]
    assert _files(model) == ["modelMain.ma", "modelMain.abc", *review_files]
    assert model.data.get("integrate", True)
    assert not any(
        "delete" in repre["tags"]
        for repre in model.data["representations"]
        if repre["name"] in {"ma", "abc"}
    )


@pytest.mark.parametrize(
    "product_base_type, product_type",
    [("review", "review"), (None, "render")],
)
def test_attach_review_to_multiple_products(
    product_base_type, product_type
) -> None:
    """Review product attaches all its representations to every target."""
    context = pyblish.api.Context()
    workfile = _create_instance(context, "workfileMain", "workfile", [
        _repre("ma", "workfile.ma"),
    ])
    model = _create_instance(context, "modelMain", "model", [
        _repre("ma", "modelMain.ma"),
    ])
    review = _create_instance(
        context, "reviewMain", product_base_type, _review_repres("reviewMain")
    )
    review.data["productType"] = product_type
    review.data["publish_attributes"] = {
        "AttachReviewables": {"attach": ["modelMain", "workfileMain"]}
    }

    AttachReviewables().process(review)

    review_files = [
        "reviewMain.1001.png", "reviewMain_h264.mp4", "reviewMain_thumb.jpg"
    ]
    assert _files(workfile) == ["workfile.ma", *review_files]
    assert _files(model) == ["modelMain.ma", *review_files]
    assert review.data["integrate"] is False
    assert all(
        "delete" in repre["tags"]
        for repre in review.data["representations"]
    )
