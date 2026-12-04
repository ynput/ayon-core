"""Tests for the publisher create model."""

from __future__ import annotations

from ayon_core.tools.publisher.models.create import CreateModel


class _FailingHost:
    name = "test"

    def get_current_context(self):
        return {
            "project_name": "project",
            "folder_path": "/shots/sh010",
            "task_name": "comp",
        }

    def get_context_data(self):
        return {"stored": True}

    def update_context_data(self, data, changes):
        raise RuntimeError("Host failed to store context data")

    def get_context_title(self):
        return "Test"


class _FakeController:
    def __init__(self, host):
        self.host = host
        self.events = []

    def get_host(self):
        return self.host

    def is_headless(self):
        return True

    def emit_event(self, topic, data=None, source=None):
        self.events.append((topic, data))

    def emit_card_message(self, message, message_type=None):
        pass


def test_save_changes_reports_host_error():
    """Host exception on save is reported instead of escaping."""
    controller = _FakeController(_FailingHost())
    model = CreateModel(controller)
    model.get_create_context().reset_context_data()

    assert model.save_changes(False) is False

    assert [topic for topic, _ in controller.events] == [
        "instances.save.failed"
    ]
    _, data = controller.events[0]
    (failed_info,) = data["failed_info"]
    assert failed_info["creator_identifier"] == "test"
    assert failed_info["message"] == "Host failed to store context data"
    assert "update_context_data" in failed_info["traceback"]
