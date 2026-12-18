"""Tests for destination frame numbers and paths of IntegrateAsset."""
from __future__ import annotations

import re

import pyblish.api
import pytest

from ayon_core.pipeline.anatomy import AnatomyStringTemplate
from ayon_core.pipeline.anatomy.roots import AnatomyRoot
from ayon_core.pipeline.anatomy.templates import AnatomyTemplates
from ayon_core.plugins.publish.integrate import IntegrateAsset

RENDER_ROOT = "P:/projects/renders"


class _FakeAnatomy:
    def __init__(self) -> None:
        self.roots = {
            "render": AnatomyRoot(
                None,
                {
                    "windows": RENDER_ROOT,
                    "linux": RENDER_ROOT,
                    "darwin": RENDER_ROOT,
                },
                "render",
            )
        }
        self.templates_obj = type("_T", (), {"frame_padding": 4})()

    def find_root_template_from_path(self, path: str) -> tuple[bool, str]:
        return self.roots["render"].find_root_template_from_path(path)


class _FakeAnatomyTemplates:
    def __init__(self, anatomy: _FakeAnatomy) -> None:
        self.anatomy = anatomy

    get_rootless_path_from_result = (
        AnatomyTemplates.get_rootless_path_from_result
    )


def _make_plugin(monkeypatch: pytest.MonkeyPatch) -> IntegrateAsset:
    plugin = IntegrateAsset()
    monkeypatch.setattr(
        plugin, "_get_attributes_for_type", lambda *_args: {}
    )
    return plugin


def _make_instance(anatomy: _FakeAnatomy) -> pyblish.api.Instance:
    context = pyblish.api.Context()
    context.data["anatomy"] = anatomy
    instance = context.create_instance("test")
    instance.data["anatomyData"] = {
        "project": {"name": "demo"},
        "product": {"name": "renderMain"},
        "user": {"name": "tester"},
    }
    instance.data["publishDir"] = f"{RENDER_ROOT}/demo"
    return instance


def _make_publish_template(anatomy: _FakeAnatomy, path: str) -> dict:
    templates = _FakeAnatomyTemplates(anatomy)
    return {"path": AnatomyStringTemplate(templates, path)}


TEMPLATE = "{root[render]}/{project[name]}/{product[name]}.{frame}.{ext}"


def _destination_frames(
    monkeypatch: pytest.MonkeyPatch, files: list[str], frame_start: int
) -> list[int]:
    anatomy = _FakeAnatomy()
    instance = _make_instance(anatomy)
    plugin = _make_plugin(monkeypatch)
    prepared = plugin.prepare_representation(
        {
            "name": "exr",
            "ext": "exr",
            "files": files,
            "frameStart": frame_start,
        },
        _make_publish_template(anatomy, TEMPLATE),
        existing_repres_by_name={},
        version_entity={"id": "a" * 32, "version": 1},
        instance_stagingdir="C:/staging",
        instance=instance,
    )
    return [
        int(re.search(r"\.(\d+)\.exr$", str(dst)).group(1))
        for _, dst in prepared.transfers
    ]


def test_sequence_is_shifted_to_frame_start(monkeypatch):
    """Sanity check: a sequence is moved to start at 'frameStart'."""
    files = ["render.0001.exr", "render.0002.exr", "render.0003.exr"]
    assert _destination_frames(monkeypatch, files, 1001) == [1001, 1002, 1003]


def test_stepped_sequence_keeps_frame_step(monkeypatch):
    """A render with frame step 2 must keep its frame numbers.

    The destination frames are renumbered to consecutive frames starting at
    'frameStart', so frames 1001, 1003, 1005 are published as 1001-1003.
    """
    files = ["render.1001.exr", "render.1003.exr", "render.1005.exr"]
    assert _destination_frames(monkeypatch, files, 1001) == [1001, 1003, 1005]
