"""Tests for error info of failed publish plugins."""
from __future__ import annotations

import pyblish.api

from ayon_core.pipeline.publish import PublishValidationError
from ayon_core.pipeline.publish.logic import PublishLogic


class CollectItem(pyblish.api.ContextPlugin):
    order = pyblish.api.CollectorOrder

    def process(self, context):
        instance = context.create_instance("itemA")
        instance.data["family"] = "test"


class ValidateMessageOnly(pyblish.api.InstancePlugin):
    order = pyblish.api.ValidatorOrder
    families = ["test"]

    def process(self, instance):
        raise PublishValidationError("First line.\nSecond line.")


class ValidateWithDescription(pyblish.api.InstancePlugin):
    order = pyblish.api.ValidatorOrder
    families = ["test"]

    def process(self, instance):
        raise PublishValidationError(
            "Short message.", description="## Heading\n\n**Bold**"
        )


def test_message_only_description_is_not_markdown():
    logic = PublishLogic(reset=False)
    logic.set_strict_validation_error_handling(False)
    logic.reset(
        "test",
        plugins=[CollectItem, ValidateMessageOnly, ValidateWithDescription],
        project_settings={},
    )
    for task in logic.publish_iter():
        task()

    assert {
        info.description: info.description_is_markdown
        for info in logic.get_validation_errors_info()
    } == {
        "First line.\nSecond line.": False,
        "## Heading\n\n**Bold**": True,
    }
