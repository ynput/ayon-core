"""Tests for ExtractBurnin input conversion."""
from __future__ import annotations

import inspect

import pyblish.api
import pytest

from ayon_core.plugins.publish import extract_burnin
from ayon_core.plugins.publish.extract_burnin import ExtractBurnin


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Give every test its own directory.

    The `pytest-ayon` plugin replaces the built-in `tmp_path` fixture with a
    session-scoped one, which would share files between tests.
    """
    return tmp_path_factory.mktemp("test")


def test_burnin_converts_input_that_ffmpeg_cannot_read(tmp_path, monkeypatch):
    """Inputs that need conversion (e.g. DWAA EXR) are converted first.

    'convert_input_paths_for_ffmpeg' takes a 'logger' argument, ExtractBurnin
    passes 'log' which raises TypeError before anything is converted.
    """
    convert_dir = tmp_path / "convert"
    convert_dir.mkdir()
    monkeypatch.setattr(
        extract_burnin, "should_convert_for_ffmpeg", lambda *a, **kw: True
    )
    monkeypatch.setattr(
        extract_burnin, "get_temp_dir", lambda *a, **kw: str(convert_dir)
    )

    class _StopAfterConversion(Exception):
        pass

    class _Anatomy:
        def format_all(self, data):
            raise _StopAfterConversion()

    context = pyblish.api.Context()
    context.data["hostName"] = "nuke"
    context.data["projectName"] = "test"
    context.data["anatomy"] = _Anatomy()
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
        "frameStart": 1001,
        "frameEnd": 1002,
        "handleStart": 0,
        "handleEnd": 0,
        "version": 1,
        "comment": "",
        "representations": [{
            "name": "exr",
            "ext": "exr",
            "files": ["render.1001.exr", "render.1002.exr"],
            "stagingDir": str(tmp_path),
            "tags": ["burnin"],
        }],
    })

    plugin = ExtractBurnin()
    plugin.profiles = [{
        "product_base_types": [],
        "host_names": [],
        "task_types": [],
        "task_names": [],
        "product_names": [],
        "burnins": [{
            "name": "burnin",
            "TOP_LEFT": "{yy}-{mm}-{dd}",
            "TOP_CENTERED": "",
            "TOP_RIGHT": "",
            "BOTTOM_RIGHT": "",
            "BOTTOM_CENTERED": "",
            "BOTTOM_LEFT": "",
            "filter": {"families": [], "tags": []},
        }],
    }]

    converted = []
    signature = inspect.signature(
        extract_burnin.convert_input_paths_for_ffmpeg
    )

    def _convert(*args, **kwargs):
        # Bind to the real signature so wrong keyword arguments still fail
        bound = signature.bind(*args, **kwargs)
        converted.extend(bound.arguments["input_paths"])

    monkeypatch.setattr(
        extract_burnin, "convert_input_paths_for_ffmpeg", _convert
    )

    try:
        plugin.main_process(instance)
    except _StopAfterConversion:
        pass

    assert len(converted) == 2
