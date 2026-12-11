"""Tests for 'ayon_core.lib.events'."""
from __future__ import annotations

import gc

from ayon_core.lib.events import EventSystem


class _Listener:
    def __init__(self, calls):
        self._calls = calls

    def on_event(self, event):
        self._calls.append(("listener", event.topic))


def test_nested_emit_with_dead_callback_does_not_raise():
    """A callback that emits another event must not break the outer emit.

    The dead callback is removed by the nested '_process_event' first and
    the outer loop then tries to remove it again.
    """
    event_system = EventSystem()
    calls = []

    def on_any(event):
        calls.append(("emitter", event.topic))
        if event.topic == "outer":
            event_system.emit("inner", {}, None)

    listener = _Listener(calls)
    event_system.add_callback("*", on_any, order=0)
    event_system.add_callback("*", listener.on_event, order=10)
    del listener
    gc.collect()

    event_system.emit("outer", {}, None)

    assert calls == [("emitter", "outer"), ("emitter", "inner")]
