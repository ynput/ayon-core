"""Tests for the project roots check of IntegrateAsset transfers."""
from __future__ import annotations

import pytest

from ayon_core.pipeline.anatomy.roots import AnatomyRoot
from ayon_core.pipeline.publish import PublishError
from ayon_core.plugins.publish.integrate import IntegrateAsset

ROOT = "P:/projects"


class _FakeAnatomy:
    def __init__(self) -> None:
        self.root = AnatomyRoot(
            None,
            {"windows": ROOT, "linux": ROOT, "darwin": ROOT},
            "work",
        )

    def find_root_template_from_path(self, path: str) -> tuple[bool, str]:
        return self.root.find_root_template_from_path(path)


def test_transfer_inside_project_roots_passes():
    IntegrateAsset()._validate_path_in_project_roots(
        _FakeAnatomy(), f"{ROOT}/demo/publish/texture.tx"
    )


def test_transfer_outside_project_roots_fails():
    with pytest.raises(PublishError):
        IntegrateAsset()._validate_path_in_project_roots(
            _FakeAnatomy(), "D:/somewhere/else/texture.tx"
        )
