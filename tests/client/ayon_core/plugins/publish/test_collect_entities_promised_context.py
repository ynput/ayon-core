"""Missing entities of instances with promised context are not a warning."""
from __future__ import annotations

import logging
from unittest.mock import patch

import pyblish.api
import pytest

from ayon_core.plugins.publish.collect_anatomy_instance_data import (
    CollectAnatomyInstanceData,
)
from ayon_core.plugins.publish.collect_instance_entities import (
    CollectInstanceEntities,
)

PROJECT_NAME = "project"
FOLDER_ENTITY = {"id": "folder_id", "path": "/shots/sh010"}
TASK_ENTITY = {"id": "task_id", "name": "comp", "folderId": "folder_id"}


def _get_folders(project_name, folder_paths=None, **kwargs):
    if FOLDER_ENTITY["path"] in folder_paths:
        yield dict(FOLDER_ENTITY)


def _get_tasks(project_name, folder_ids=None, task_names=None, **kwargs):
    if TASK_ENTITY["folderId"] in folder_ids and "comp" in task_names:
        yield dict(TASK_ENTITY)


def _fill_instance_entities(context):
    plugin = CollectInstanceEntities()
    plugin.fill_folder_entities(context)
    plugin.fill_task_entities(context)


def _fill_anatomy_instance_data(context):
    plugin = CollectAnatomyInstanceData()
    plugin.fill_missing_folder_entities(context, PROJECT_NAME)
    plugin.fill_missing_task_entities(context, PROJECT_NAME)


@pytest.fixture(params=[_fill_instance_entities, _fill_anatomy_instance_data])
def collect(request, caplog):
    def _collect(instances_data):
        context = pyblish.api.Context()
        context.data["projectName"] = PROJECT_NAME
        for idx, (folder_path, task_name, promised) in enumerate(
            instances_data
        ):
            instance = context.create_instance(f"instance{idx}")
            instance.data.update({
                "folderPath": folder_path,
                "task": task_name,
                "transientData": {"has_promised_context": promised},
            })

        with patch.multiple(
            "ayon_api", get_folders=_get_folders, get_tasks=_get_tasks
        ), caplog.at_level(logging.DEBUG):
            request.param(context)

        return {
            level: [
                record.getMessage()
                for record in caplog.records
                if (
                    record.levelno == level
                    and "Not found" in record.getMessage()
                )
            ]
            for level in (logging.WARNING, logging.DEBUG)
        }

    return _collect


@pytest.mark.parametrize(
    "instances_data, warning_path, debug_path",
    (
        ([("/shots/sh999", "comp", False)], "/shots/sh999", None),
        ([("/shots/sh999", "comp", True)], None, "/shots/sh999"),
        (
            [("/shots/sh999", "comp", True), ("/shots/sh999", "comp", False)],
            "/shots/sh999",
            None,
        ),
        ([("/shots/sh010", "light", False)], "/shots/sh010/light", None),
        ([("/shots/sh010", "light", True)], None, "/shots/sh010/light"),
    ),
)
def test_not_found_entities_log_level(
    collect, instances_data, warning_path, debug_path
):
    messages = collect(instances_data)

    for level, path in (
        (logging.WARNING, warning_path),
        (logging.DEBUG, debug_path),
    ):
        if path is None:
            assert messages[level] == []
        else:
            assert len(messages[level]) == 1
            assert f"\"{path}\"" in messages[level][0]


def test_found_entities_are_not_logged(collect):
    messages = collect([("/shots/sh010", "comp", True)])

    assert messages == {logging.WARNING: [], logging.DEBUG: []}
