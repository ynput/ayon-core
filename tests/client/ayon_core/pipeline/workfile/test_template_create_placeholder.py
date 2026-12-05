"""Create placeholder must report why the instance was not created."""
from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from ayon_core.pipeline.workfile import workfile_template_builder
from ayon_core.pipeline.workfile.workfile_template_builder import (
    AbstractTemplateBuilder,
    PlaceholderPlugin,
    PlaceholderCreateMixin,
    CreatePlaceholderItem,
)


class _Builder(AbstractTemplateBuilder):
    def __init__(self, create_context):
        super().__init__(host=object())
        self._create_context = create_context
        self._creators_by_name = {"test.creator": MagicMock()}

    def import_template(self, template_path):
        pass


class _CreatePlaceholderPlugin(PlaceholderCreateMixin, PlaceholderPlugin):
    identifier = "test.create.placeholder"

    def create_placeholder(self, placeholder_data):
        pass

    def update_placeholder(self, placeholder_item, placeholder_data):
        pass

    def collect_placeholders(self):
        return []

    def populate_placeholder(self, placeholder):
        self.populate_create_placeholder(placeholder)


@pytest.fixture
def builder(monkeypatch):
    monkeypatch.setenv("AYON_PROJECT_NAME", "test_project")
    monkeypatch.setenv("AYON_FOLDER_PATH", "/sq010/sh010")
    monkeypatch.setenv("AYON_TASK_NAME", "comp")
    monkeypatch.setattr(
        workfile_template_builder,
        "get_folder_by_path",
        lambda project_name, folder_path: {"id": "folder-id"},
    )
    monkeypatch.setattr(
        workfile_template_builder,
        "get_task_by_name",
        lambda project_name, folder_id, task_name: {"id": "task-id"},
    )
    create_context = MagicMock()
    create_context.create.side_effect = RuntimeError(
        "Creator exploded: missing render layer"
    )
    return _Builder(create_context)


def test_failed_create_placeholder_is_logged(builder, caplog):
    plugin = _CreatePlaceholderPlugin(builder)
    placeholder = CreatePlaceholderItem(
        "placeholder_1",
        {"creator": "test.creator", "create_variant": "Main"},
        plugin,
    )

    with caplog.at_level(logging.DEBUG):
        plugin.populate_placeholder(placeholder)

    assert "Creator exploded" in caplog.text
