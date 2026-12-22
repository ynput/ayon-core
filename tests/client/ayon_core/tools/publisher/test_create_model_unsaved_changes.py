"""Tests for unsaved changes tracking of publisher CreateModel."""
from ayon_core.tools.publisher.models.create import CreateModel

from tests.client.ayon_core.pipeline.create.test_create_context import (  # noqa: F401
    _ContextStoringHost,
    _OptionalContextPlugin,
    server_calls,
)

EVENT_TOPIC = "create.model.unsaved.changes.changed"


class _Controller:
    def __init__(self):
        self._host = _ContextStoringHost()
        self.events = []

    def get_host(self):
        return self._host

    def is_headless(self):
        return True

    def emit_event(self, topic, data=None, source=None):
        self.events.append((topic, data))

    def emit_card_message(self, *args, **kwargs):
        pass

    def get_unsaved_changes_events(self):
        return [
            data["has_unsaved_changes"]
            for topic, data in self.events
            if topic == EVENT_TOPIC
        ]


def _create_model():
    controller = _Controller()
    model = CreateModel(controller)
    model.reset()
    return model, controller


def test_no_unsaved_changes_after_reset(server_calls):  # noqa: F811
    """Values filled on reset by CreateContext are not unsaved changes."""
    model, controller = _create_model()
    create_context = model.get_create_context()

    # Data stored in host are missing values filled by CreateContext
    assert create_context.context_data_changes()
    assert not model.has_unsaved_changes()
    assert controller.get_unsaved_changes_events() == []


def test_instance_change_is_unsaved(server_calls):  # noqa: F811
    """Instance change is unsaved until save."""
    model, controller = _create_model()
    instances = list(model.get_create_context().instances)

    instances[0]["variant"] = "changed"
    assert model.has_unsaved_changes()

    # Event is emitted only when state changes
    instances[1]["variant"] = "changed"
    assert model.save_changes(show_message=False)
    assert not model.has_unsaved_changes()
    assert controller.get_unsaved_changes_events() == [True, False]


def test_publish_attribute_change_is_unsaved(server_calls):  # noqa: F811
    """Instance publish attribute change is unsaved change."""
    model, controller = _create_model()
    instance = next(iter(model.get_create_context().instances))

    attributes = instance.publish_attributes["_CollectTaskEntity"]
    attributes["active"] = not attributes["active"]
    assert model.has_unsaved_changes()


def test_context_change_is_unsaved(server_calls):  # noqa: F811
    """Context publish attribute change is unsaved until save."""
    model, controller = _create_model()
    create_context = model.get_create_context()
    plugin_name = _OptionalContextPlugin.__name__

    attributes = create_context.publish_attributes[plugin_name]
    attributes["active"] = not attributes["active"]
    assert model.has_unsaved_changes()

    assert model.save_changes(show_message=False)
    assert not model.has_unsaved_changes()


def test_reset_clears_unsaved_changes(server_calls):  # noqa: F811
    """Reset discards unsaved changes."""
    model, controller = _create_model()
    instance = next(iter(model.get_create_context().instances))
    instance["variant"] = "changed"
    assert model.has_unsaved_changes()

    model.reset()
    assert not model.has_unsaved_changes()
