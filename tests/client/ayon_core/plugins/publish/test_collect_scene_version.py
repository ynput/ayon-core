"""Workfile names without a version number are reported by a validator."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import pyblish.api
import pytest

from ayon_core.pipeline.publish import PublishValidationError
from ayon_core.plugins.publish.collect_scene_version import (
    CollectSceneVersion,
)

# 'validate_file_saved' imports Qt tools that need vendored 'qargparse'
VENDOR_ROOT = (
    Path(__file__).resolve().parents[5]
    / "client" / "ayon_core" / "vendor" / "python"
)
if str(VENDOR_ROOT) not in sys.path:
    sys.path.append(str(VENDOR_ROOT))

from ayon_core.plugins.publish.validate_file_saved import (  # noqa: E402
    ValidateSceneVersion,
)


def _collect(filepath: str) -> pyblish.api.Context:
    context = pyblish.api.Context()
    context.data["hostName"] = "maya"
    context.data["currentFile"] = filepath
    CollectSceneVersion().process(context)
    return context


def test_version_collected_from_filename():
    context = _collect("/work/sh010_comp_v012.ma")

    assert context.data["version"] == 12
    assert "sceneVersionMissing" not in context.data
    ValidateSceneVersion().process(context)


def test_filename_without_version_fails_validation(caplog):
    with caplog.at_level(logging.WARNING):
        context = _collect("/work/sh010_comp_final.ma")

    assert "version" not in context.data
    assert "sh010_comp_final.ma" in caplog.text

    with pytest.raises(PublishValidationError, match="sh010_comp_final.ma"):
        ValidateSceneVersion().process(context)


def test_validation_skipped_when_version_not_collected():
    context = pyblish.api.Context()
    context.data["currentFile"] = "/work/sh010_comp_final.ma"

    ValidateSceneVersion().process(context)
