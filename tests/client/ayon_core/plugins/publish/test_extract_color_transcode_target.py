"""Target colorspace, display and view of ExtractOIIOTranscode outputs."""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.plugins.publish import extract_color_transcode
from ayon_core.plugins.publish.extract_color_transcode import (
    ExtractOIIOTranscode,
)


def _target(output_values: dict) -> tuple:
    plugin = ExtractOIIOTranscode()
    output_def = {
        "name": "out",
        "extension": "jpg",
        "colorspace": "",
        "display_view": {"display": "", "view": ""},
        "oiiotool_args": {"additional_command_args": []},
        "tags": [],
        **output_values,
    }
    profile = {
        "outputs": [output_def],
        "delete_original": False,
        "representation_names": [],
    }
    instance = mock.MagicMock()
    instance.data = {
        "representations": [{
            "name": "exr",
            "ext": "exr",
            "files": "file.exr",
            "stagingDir": "/staging",
            "colorspaceData": {"colorspace": "ACES - ACEScg"},
        }],
        "families": [],
        "sceneDisplay": "sRGB",
        "sceneView": "ACES 1.0 - SDR Video",
    }
    instance.context.data = {
        "hostName": "nuke",
        "projectName": "project",
        "project_settings": {},
        "cleanupFullPaths": [],
        "anatomy": mock.MagicMock(),
    }
    plugin.profiles = [profile]
    module = extract_color_transcode
    with mock.patch.object(
        module, "is_oiio_supported", return_value=True
    ), mock.patch.object(
        plugin, "_get_profile", return_value=profile
    ), mock.patch.object(
        module, "get_default_reviewable_layers", return_value=[]
    ), mock.patch.object(
        module, "get_representation_ocio_config_path",
        return_value="config.ocio",
    ), mock.patch.object(
        module, "get_temp_dir", return_value="/tmp/out"
    ), mock.patch.object(module, "oiio_color_convert") as convert:
        plugin.process(instance)

    kwargs = convert.call_args.kwargs
    return (
        kwargs["target_colorspace"],
        kwargs["target_display"],
        kwargs["target_view"],
    )


@pytest.mark.parametrize(
    "output_values, expected",
    [
        (
            {"transcoding_type": "scene_display_view"},
            (None, "sRGB", "ACES 1.0 - SDR Video"),
        ),
        # Display&View values in settings are ignored for the scene option
        (
            {
                "transcoding_type": "scene_display_view",
                "display_view": {"display": "P3", "view": "Raw"},
            },
            (None, "sRGB", "ACES 1.0 - SDR Video"),
        ),
        (
            {
                "transcoding_type": "display_view",
                "display_view": {"display": "P3", "view": "Raw"},
            },
            (None, "P3", "Raw"),
        ),
        (
            {"transcoding_type": "colorspace", "colorspace": "sRGB"},
            ("sRGB", None, None),
        ),
    ],
)
def test_transcode_target(output_values, expected):
    assert _target(output_values) == expected
