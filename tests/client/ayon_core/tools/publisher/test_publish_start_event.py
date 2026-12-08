"""Event of started publishing tells whether it stops after validation."""

from __future__ import annotations

import pytest

from ayon_core.tools.publisher.models.publish import PublishModel


class FakeController:
    def __init__(self):
        self.events = []

    def emit_event(self, topic, data=None, source=None):
        self.events.append((topic, data))


@pytest.mark.parametrize("stop_after_validation", [True, False])
def test_publish_start_event_has_stop_after_validation(
    stop_after_validation,
):
    controller = FakeController()
    model = PublishModel(controller)
    model.set_publish_stop_after_validation(stop_after_validation)

    model.start_publish(wait=False)

    assert controller.events == [(
        "publish.process.started",
        {"stop_after_validation": stop_after_validation},
    )]
