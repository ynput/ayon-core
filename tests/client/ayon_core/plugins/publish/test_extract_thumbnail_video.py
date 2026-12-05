"""ExtractThumbnail when a frame can't be extracted from a video."""
from __future__ import annotations

import pyblish.api

from ayon_core.plugins.publish import extract_thumbnail
from ayon_core.plugins.publish.extract_thumbnail import (
    ExtractThumbnail,
    _InstanceResult,
)

PROFILE = {
    "product_base_types": [],
    "host_names": [],
    "task_types": [],
    "task_names": [],
    "product_names": [],
    "integrate_thumbnail": True,
    "target_size": {"type": "source"},
    "duration_split": 0.5,
    "oiiotool_defaults": {
        "type": "colorspace",
        "colorspace": "color_picking",
    },
    "ffmpeg_args": {"input": [], "output": []},
}


def test_failed_video_frame_skips_representation(
    tmp_path_factory, monkeypatch
):
    """The next representation is used for the thumbnail."""
    staging_dir = tmp_path_factory.mktemp("staging")
    monkeypatch.setattr(extract_thumbnail, "is_oiio_supported", lambda: False)
    monkeypatch.setattr(
        ExtractThumbnail,
        "_create_frame_from_video",
        lambda *args, **kwargs: None,
    )
    sources = []

    def _create_thumbnail_ffmpeg(self, src_path, dst_path, *args):
        sources.append(src_path)
        with open(dst_path, "wb") as stream:
            stream.write(b"jpg")
        return True

    monkeypatch.setattr(
        ExtractThumbnail, "_create_thumbnail_ffmpeg", _create_thumbnail_ffmpeg
    )

    context = pyblish.api.Context()
    context.data["hostName"] = "traypublisher"
    context.data["project_settings"] = {
        "core": {"reviewable_layers": {"review_layers": []}}
    }
    instance = context.create_instance("renderMain")
    instance.data.update({
        "family": "render",
        "families": [],
        "productName": "renderMain",
        "productType": "render",
        "anatomyData": {"task": {"name": "comp", "type": "Compositing"}},
        "representations": [
            {
                "name": "mov",
                "ext": "mov",
                "files": "review.mov",
                "stagingDir": str(staging_dir),
                "tags": ["review"],
            },
            {
                "name": "exr",
                "ext": "exr",
                "files": ["a.1001.exr", "a.1002.exr"],
                "stagingDir": str(staging_dir),
                "tags": ["review"],
            },
        ],
    })
    plugin = ExtractThumbnail()
    plugin.profiles = [PROFILE]
    result = _InstanceResult(instance, plugin.log)

    plugin._main_process(instance, result, result.log)

    assert [repre["files"] for repre in result.representations] == [
        "a.1002_thumb.jpg"
    ]
