"""'get_template_preset' fetches folder and task only when profiles need them.

A profile key that is missing or empty matches any value, so the folder
type and task type are only needed when a profile filters on them.
"""
from __future__ import annotations

import pytest

from ayon_core.pipeline.workfile import workfile_template_builder
from ayon_core.pipeline.workfile.workfile_template_builder import (
    AbstractTemplateBuilder,
)

PROJECT_NAME = "test_project"
FOLDER_PATH = "/sq010/sh031"
TASK_NAME = "comp"


class _Builder(AbstractTemplateBuilder):
    def __init__(self, profiles):
        super().__init__(host=object())
        self._profiles = profiles

    def _get_build_profiles(self):
        return self._profiles

    def resolve_template_path(self, path, fill_data=None):
        return path

    def import_template(self, template_path):
        pass


@pytest.fixture
def fetches(monkeypatch):
    calls = []

    def get_folder_by_path(project_name, folder_path):
        calls.append("folder")
        return {"id": "folder-id", "folderType": "Shot"}

    def get_task_by_name(project_name, folder_id, task_name):
        calls.append("task")
        return {"id": "task-id", "taskType": "Compositing"}

    monkeypatch.setenv("AYON_PROJECT_NAME", PROJECT_NAME)
    monkeypatch.setenv("AYON_FOLDER_PATH", FOLDER_PATH)
    monkeypatch.setenv("AYON_TASK_NAME", TASK_NAME)
    monkeypatch.setattr(
        workfile_template_builder, "get_folder_by_path", get_folder_by_path
    )
    monkeypatch.setattr(
        workfile_template_builder, "get_task_by_name", get_task_by_name
    )
    return calls


def _profile(path, **filters):
    profile = {
        "task_types": [],
        "task_names": [],
        "folder_types": [],
        "folder_paths": [],
        "path": path,
    }
    profile.update(filters)
    return profile


def test_no_profiles(fetches):
    preset = _Builder([]).get_template_preset()

    assert preset.path is None
    assert fetches == []


@pytest.mark.parametrize(
    "filters",
    [
        {"task_names": [TASK_NAME]},
        {"folder_paths": [FOLDER_PATH]},
    ],
)
def test_profiles_without_type_filters(fetches, filters):
    profiles = [
        _profile("other", task_names=["paint"]),
        _profile("match", **filters),
    ]

    preset = _Builder(profiles).get_template_preset()

    assert preset.path == "match"
    assert fetches == []


def test_task_types_profile(fetches):
    profiles = [
        _profile("other", task_types=["Animation"]),
        _profile("match", task_types=["Compositing"]),
    ]

    preset = _Builder(profiles).get_template_preset()

    assert preset.path == "match"
    assert fetches == ["folder", "task"]


def test_folder_types_profile(fetches):
    profiles = [
        _profile("other", folder_types=["Asset"]),
        _profile("match", folder_types=["Shot"]),
    ]

    preset = _Builder(profiles).get_template_preset()

    assert preset.path == "match"
    assert fetches == ["folder"]
