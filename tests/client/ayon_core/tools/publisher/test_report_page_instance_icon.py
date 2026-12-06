"""Publish report page uses the icon of instances created in publishing."""
from __future__ import annotations

from unittest import mock

import pyblish.api

from ayon_core.pipeline.publish.report import (
    PublishInstanceInfo,
    LogsSummary,
)
from ayon_core.tools.publisher.widgets import report_page


def _make_instance(**data):
    context = pyblish.api.Context()
    instance = context.create_instance(name=data["label"])
    instance.data.update(data)
    return instance


def test_report_page_prefers_instance_icon(qapp):
    runtime = PublishInstanceInfo.from_instance(
        _make_instance(label="usdShot", family="usd", icon="link")
    )
    created = PublishInstanceInfo.from_instance(
        _make_instance(
            label="modelMain", family="model",
            creator_identifier="io.test.model",
        )
    )
    report = mock.Mock()
    report.context.label = "Context"
    report.instances_by_id = {runtime.id: runtime, created.id: created}
    report.get_logs_summary.return_value = LogsSummary(set(), set(), set())
    controller = mock.Mock()
    controller.get_creator_icon.side_effect = (
        lambda identifier: {"io.test.model": "cube"}.get(identifier)
    )
    controller.publish_can_continue.return_value = True

    icons_by_label = {}

    class CardWidget(report_page.PublishInstanceCardWidget):
        def __init__(self, instance_id, label, icon, *args):
            icons_by_label[label] = icon
            super().__init__(instance_id, label, icon, *args)

    widget = report_page.PublishInstancesViewWidget(controller, None)
    with mock.patch.object(
        report_page, "PublishInstanceCardWidget", CardWidget
    ):
        widget.set_report(report)

    assert icons_by_label["usdShot"] == "link"
    assert icons_by_label["modelMain"] == "cube"
