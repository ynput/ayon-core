"""Which template presets 'build_template' accepts.

A preset passed in by the caller only needs an existing template path.
'TemplateProfileNotFound' is raised only when the builder looks the preset
up from settings and no profile matches the current context.
"""
from __future__ import annotations

import pytest

from ayon_core.pipeline.workfile.workfile_template_builder import (
    AbstractTemplateBuilder,
    TemplateLoadFailed,
    TemplatePreset,
    TemplateProfileNotFound,
)


class _Builder(AbstractTemplateBuilder):
    def __init__(self, profiles):
        super().__init__(host=object())
        self._profiles = profiles
        self.imported = []
        self.populated = []

    def _get_build_profiles(self):
        return self._profiles

    def resolve_template_path(self, path, fill_data=None):
        return path

    def import_template(self, template_path):
        self.imported.append(template_path)

    def populate_scene_placeholders(
        self, level_limit=None, keep_placeholders=None
    ):
        self.populated.append(keep_placeholders)


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setenv("AYON_PROJECT_NAME", "test_project")
    monkeypatch.setenv("AYON_FOLDER_PATH", "/sq010/sh031")
    monkeypatch.setenv("AYON_TASK_NAME", "comp")


@pytest.fixture
def template_path(tmp_path):
    path = tmp_path / "template.ma"
    path.write_text("")
    return str(path)


def _profile(path):
    return {
        "task_types": [],
        "task_names": [],
        "folder_types": [],
        "folder_paths": [],
        "path": path,
        "keep_placeholder": False,
    }


def test_passed_preset_without_profile_builds(context, template_path):
    builder = _Builder([])
    preset = TemplatePreset(path=template_path, keep_placeholder=True)

    builder.build_template(preset=preset)

    assert builder.imported == [template_path]
    assert builder.populated == [True]


def test_passed_empty_preset_fails_on_path(context):
    with pytest.raises(TemplateLoadFailed):
        _Builder([]).build_template(preset=TemplatePreset())


def test_looked_up_preset_builds(context, template_path):
    builder = _Builder([_profile(template_path)])

    builder.build_template(preset=None)

    assert builder.imported == [template_path]
    assert builder.populated == [False]


@pytest.mark.parametrize(
    "profiles",
    [[], [{**_profile("template.ma"), "task_names": ["other_task"]}]],
    ids=["no_profiles", "no_match"],
)
def test_looked_up_preset_without_match_raises(context, profiles):
    with pytest.raises(TemplateProfileNotFound):
        _Builder(profiles).build_template(preset=None)


def test_legacy_build_without_match_raises_profile_not_found(context):
    with pytest.raises(TemplateProfileNotFound):
        _Builder([]).build_template(workfile_creation_enabled=True)
