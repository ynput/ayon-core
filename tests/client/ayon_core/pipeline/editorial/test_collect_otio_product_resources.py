from __future__ import annotations

import os
from unittest import mock

import opentimelineio as otio
import pyblish.api
import pytest

from ayon_core.plugins.publish import collect_otio_product_resources
from ayon_core.plugins.publish.integrate import IntegrateAsset


_RESOURCE_DIR = os.path.join(
    os.path.dirname(__file__),
    "resources"
)


def _collect_resources(otio_clip: otio.schema.Clip) -> pyblish.api.Instance:
    context = pyblish.api.Context()
    instance = context.create_instance("plateVideo_1")
    instance.data.update({
        "otioClip": otio_clip,
        "productType": "plate",
        "families": ["plate", "otio.clip.resources"],
        "handleStart": 10,
        "handleEnd": 10,
        "frameStart": 1001,
    })
    template = mock.Mock(
        template="{root[work]}/{product[name]}<.{frame:0>4}>.{ext}"
    )
    plugin = collect_otio_product_resources.CollectOTIOProductResources()
    with mock.patch.object(
        collect_otio_product_resources,
        "get_publish_template_object",
        return_value={"path": template},
    ), mock.patch.object(plugin, "set_representation_colorspace"):
        plugin.process(instance)
    return instance


@pytest.mark.parametrize(
    "freeze_effect",
    [
        otio.schema.FreezeFrame,
        lambda: otio.schema.LinearTimeWarp(time_scalar=0.0),
    ],
    ids=["FreezeFrame", "LinearTimeWarp_0"],
)
def test_img_sequence_frozen_frame_publishes_frozen_frame(freeze_effect):
    """
    Img sequence clip (Resolve, no timecode)
    available files = 1000-1100
    available_range = 0-101 25fps
    source_range = 0-99 25fps
    speed = 0.0

    Only the frozen source frame is published, and the integrator
    accepts the representation files.
    """
    file_path = os.path.join(
        _RESOURCE_DIR, "img_seq_freeze_frame_resolve.json"
    )
    otio_clip = otio.schema.Clip.from_json_file(file_path)
    otio_clip.effects[0] = freeze_effect()

    instance = _collect_resources(otio_clip)

    repre, = instance.data["representations"]
    files = repre["files"]
    is_sequence = isinstance(files, (list, tuple))
    IntegrateAsset()._validate_repre_files(files, is_sequence)

    assert (files if is_sequence else [files]) == ["output.1000.tif"]
    assert repre["stagingDir"] == "C:\\img_seq_tif"
    assert {
        "speed": 0.0,
        "frameStart": 1001,
        "frameEnd": 1001,
    }.items() <= instance.data["versionData"].items()
