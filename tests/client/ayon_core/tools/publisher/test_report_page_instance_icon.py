"""Publish report page uses the icon of instances created in publishing."""
from __future__ import annotations

from unittest import mock

import pyblish.api

from ayon_core.pipeline.publish.report import (
    PublishInstanceInfo,
    LogsSummary,
    CONTEXT_ID,
)
from ayon_core.tools.publisher.models.publish import PublishModel
from ayon_core.tools.publisher.widgets import report_page


def _make_instance(context, **data):
    instance = context.create_instance(name=data["label"])
    instance.data.update(data)
    return instance


def test_publish_model_instance_icons():
    context = pyblish.api.Context()
    context.data["icon"] = "globe"
    runtime = _make_instance(context, label="usdShot", icon="link")
    created = _make_instance(
        context, label="modelMain", creator_identifier="io.test.model"
    )
    overridden = _make_instance(
        context, label="modelAlt", creator_identifier="io.test.model",
        icon="star",
    )
    model = PublishModel.__new__(PublishModel)
    model._controller = mock.Mock()
    model._controller.get_creator_icon.side_effect = (
        lambda identifier: {"io.test.model": "cube"}.get(identifier)
    )
    model._logic = mock.Mock()
    model._logic.get_pyblish_context.return_value = context

    assert model.get_publish_instance_icons() == {
        CONTEXT_ID: "globe",
        runtime.id: "link",
        created.id: "cube",
        overridden.id: "star",
    }


def test_report_page_uses_controller_icons(qapp):
    context = pyblish.api.Context()
    runtime = PublishInstanceInfo.from_instance(
        _make_instance(context, label="usdShot", family="usd")
    )
    created = PublishInstanceInfo.from_instance(
        _make_instance(
            context, label="modelMain", family="model",
            creator_identifier="io.test.model",
        )
    )
    report = mock.Mock()
    report.context.label = "Context"
    report.instances_by_id = {runtime.id: runtime, created.id: created}
    report.get_logs_summary.return_value = LogsSummary(
        set(), set(), set(), set()
    )
    controller = mock.Mock()
    controller.get_publish_instance_icons.return_value = {
        CONTEXT_ID: "globe",
        runtime.id: "link",
        created.id: "cube",
    }
    controller.publish_can_continue.return_value = True

    icons_by_label = {}

    class CardWidget(report_page.PublishInstanceCardWidget):
        def __init__(self, instance_id, label, icon, *args):
            icons_by_label[label] = icon
            super().__init__(instance_id, label, icon, *args)

    widget = report_page.PublishInstancesViewWidget(controller, None)
    with mock.patch.object(
        report_page, "PublishInstanceCardWidget", CardWidget
    ), mock.patch.object(
        report_page, "get_creator_qt_icon", side_effect=lambda icon: icon
    ):
        widget.set_report(report)

    assert icons_by_label["Context"] == "globe"
    assert icons_by_label["usdShot"] == "link"
    assert icons_by_label["modelMain"] == "cube"
