"""Tests for 'ayon_core.pipeline.colorspace'."""
from __future__ import annotations

import os
from unittest import mock

import pytest

from ayon_core.pipeline import colorspace


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Give every test its own directory.

    The `pytest-ayon` plugin replaces the built-in `tmp_path` fixture with a
    session-scoped one, which would share files between tests.
    """
    return tmp_path_factory.mktemp("test")


def _get_config_preset_with_host_override(host_paths: list[str]) -> dict:
    project_settings = {
        "core": {
            "imageio": {
                "activate_global_color_management": True,
                "ocio_config_profiles": [],
                "file_rules": {
                    "activate_global_file_rules": False,
                    "rules": [],
                },
            },
        },
        "nuke": {
            "imageio": {
                "activate_host_color_management": True,
                "ocio_config": {
                    "override_global_config": True,
                    "filepath": host_paths,
                },
            },
        },
    }
    anatomy = mock.Mock()
    anatomy.roots = {}
    return colorspace.get_imageio_config_preset(
        "project",
        "/shots/sh010",
        "comp",
        "nuke",
        anatomy=anatomy,
        project_settings=project_settings,
        template_data={"project": {"name": "project"}},
        env={},
    )


def test_host_override_ocio_config_returns_path(tmp_path):
    config_path = tmp_path / "config.ocio"
    config_path.write_text("ocio_profile_version: 2\n")

    result = _get_config_preset_with_host_override([str(config_path)])

    assert result == {
        "path": os.path.normpath(str(config_path)),
        "template": str(config_path),
    }


def test_host_override_ocio_config_missing_path_raises(tmp_path):
    with pytest.raises(FileExistsError):
        _get_config_preset_with_host_override(
            [str(tmp_path / "missing.ocio")]
        )
