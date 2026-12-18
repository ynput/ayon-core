"""ExtractOIIOTranscode output with an empty 'extension' setting."""
from __future__ import annotations

import pyblish.api
import pytest

from ayon_core.plugins.publish import extract_color_transcode
from ayon_core.plugins.publish.extract_color_transcode import (
    ExtractOIIOTranscode,
)


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Give every test its own directory.

    The `pytest-ayon` plugin replaces the built-in `tmp_path` fixture with a
    session-scoped one, which would share files between tests.
    """
    return tmp_path_factory.mktemp("test")


def _run_transcode(tmp_path, monkeypatch, output_defs, delete_original):
    monkeypatch.setattr(
        extract_color_transcode, "is_oiio_supported", lambda: True
    )
    monkeypatch.setattr(
        extract_color_transcode,
        "get_representation_ocio_config_path",
        lambda *args, **kwargs: "config.ocio",
    )
    monkeypatch.setattr(
        extract_color_transcode,
        "get_temp_dir",
        lambda *args, **kwargs: str(tmp_path),
    )
    monkeypatch.setattr(
        extract_color_transcode,
        "oiio_color_convert",
        lambda *args, **kwargs: None,
    )

    context = pyblish.api.Context()
    context.data["hostName"] = "nuke"
    context.data["projectName"] = "test"
    context.data["anatomy"] = None
    context.data["cleanupFullPaths"] = []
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
        "representations": [{
            "name": "exr",
            "ext": "exr",
            "files": ["render.1001.exr", "render.1002.exr"],
            "stagingDir": str(tmp_path),
            "tags": [],
            "colorspaceData": {
                "colorspace": "ACES - ACEScg",
                "config": {"path": "config.ocio"},
            },
        }],
    })

    plugin = ExtractOIIOTranscode()
    plugin.profiles = [{
        "product_base_types": [],
        "host_names": [],
        "task_types": [],
        "task_names": [],
        "product_names": [],
        "representation_names": [],
        "delete_original": delete_original,
        "outputs": output_defs,
    }]
    plugin.process(instance)
    return instance.data["representations"]


def _output_def(name: str, colorspace: str) -> dict:
    return {
        "name": name,
        "extension": "",
        "transcoding_type": "colorspace",
        "colorspace": colorspace,
        "display_view": {"display": "", "view": ""},
        "oiiotool_args": {"additional_command_args": []},
        "tags": [],
        "custom_tags": [],
    }


def _publish_identity(repre: dict) -> tuple:
    """Values that make the integrated file path unique."""
    return repre["ext"], repre.get("outputName")


def test_kept_original_and_transcode_have_distinct_outputs(
    tmp_path, monkeypatch
):
    """Original kept + transcode with empty extension must not clash.

    With an empty 'extension' the transcoded representation does not get
    'outputName', so it fills the same publish path as the original.
    """
    repres = _run_transcode(
        tmp_path,
        monkeypatch,
        [_output_def("srgb", "sRGB")],
        delete_original=False,
    )
    assert len(repres) == 2
    identities = [_publish_identity(repre) for repre in repres]
    assert len(set(identities)) == 2, identities


def test_two_transcodes_with_empty_extension_have_distinct_outputs(
    tmp_path, monkeypatch
):
    repres = _run_transcode(
        tmp_path,
        monkeypatch,
        [_output_def("srgb", "sRGB"), _output_def("rec709", "Rec.709")],
        delete_original=True,
    )
    new_repres = [repre for repre in repres if repre["name"] != "exr"]
    assert len(new_repres) == 2
    identities = [_publish_identity(repre) for repre in new_repres]
    assert len(set(identities)) == 2, identities
