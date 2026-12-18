"""Read the published colorspace from a representation entity."""
from __future__ import annotations

import pytest

from ayon_core.pipeline.colorspace import (
    RepresentationColorspace,
    get_representation_colorspace,
)


@pytest.mark.parametrize(
    "data, expected, label",
    [
        (
            {
                "colorspace": "ACEScg",
                "config": {
                    "path": "C:/ocio/config.ocio",
                    "template": "{root[work]}/ocio/config.ocio",
                },
            },
            RepresentationColorspace(
                colorspace="ACEScg",
                display=None,
                view=None,
                config_path="C:/ocio/config.ocio",
                config_template="{root[work]}/ocio/config.ocio",
            ),
            "ACEScg",
        ),
        (
            {
                "display": "sRGB",
                "view": "ACES 1.0 - SDR Video",
                "config": {"path": "C:/ocio/config.ocio"},
            },
            RepresentationColorspace(
                colorspace=None,
                display="sRGB",
                view="ACES 1.0 - SDR Video",
                config_path="C:/ocio/config.ocio",
                config_template=None,
            ),
            "sRGB / ACES 1.0 - SDR Video",
        ),
    ],
)
def test_get_representation_colorspace(data, expected, label):
    colorspace = get_representation_colorspace(
        {"data": {"colorspaceData": data}}
    )
    assert colorspace == expected
    assert colorspace.label == label


@pytest.mark.parametrize(
    "representation", [{}, {"data": None}, {"data": {}}]
)
def test_get_representation_colorspace_missing(representation):
    assert get_representation_colorspace(representation) is None
