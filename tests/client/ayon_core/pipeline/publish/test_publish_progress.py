"""Tests for progress lines printed by CLI publishing."""
from __future__ import annotations

import pyblish.api

from ayon_core.pipeline.publish.lib import _print_publish_progress
from ayon_core.pipeline.publish.logic import PublishLogic


class CollectItems(pyblish.api.ContextPlugin):
    order = pyblish.api.CollectorOrder
    label = "Collect Items"

    def process(self, context):
        for name in ("itemA", "itemB"):
            instance = context.create_instance(name)
            instance.data["family"] = "test"


class ExtractItem(pyblish.api.InstancePlugin):
    order = pyblish.api.ExtractorOrder
    families = ["test"]

    def process(self, instance):
        pass


def test_print_publish_progress(capsys):
    logic = PublishLogic(reset=False)
    logic.reset(
        "test",
        plugins=[CollectItems, ExtractItem],
        project_settings={},
    )
    for task in logic.publish_iter():
        _print_publish_progress(task)
        task()

    assert not logic.has_failed()
    assert capsys.readouterr().out.splitlines() == [
        "Progress: 0% | Collect Items",
        "Progress: 50% | ExtractItem | itemA",
        "Progress: 50% | ExtractItem | itemB",
    ]
