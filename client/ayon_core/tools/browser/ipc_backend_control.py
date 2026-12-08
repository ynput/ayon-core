"""Browser controller running in the host process for an external UI.

The Browser UI queries the AYON server directly, so only the methods that
need the host are served via IPC. The UI process uses
'IPCBrowserFrontend' which serves server data on its own.
"""
from __future__ import annotations

import typing
from typing import Any, Callable

from .control import BrowserController

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import IPCServer, RequestMessage

# Methods that can be called by the frontend via IPC
IPC_METHODS = frozenset({
    "get_window_subtitle",
    "get_current_context",
    "is_standard_projects_filter_enabled",
    "is_loaded_products_supported",
    "get_loaded_representation_ids",
    "get_action_items",
    "warm_up_action_items",
    "prefetch_version_action_contexts",
    "trigger_action_item",
    "reset_host_data",
})
# Methods that use host APIs and must run in the host main thread
# - the frontend does not wait for their result
MAIN_THREAD_METHODS = frozenset({
    "trigger_action_item",
    "warm_up_action_items",
})
# Events emitted by the host part of the controller that the UI uses
FORWARDED_EVENT_TOPICS = frozenset({
    "load.started",
    "load.finished",
    "loader.action.finished",
})


class IPCBrowserBackend(BrowserController):
    """Browser controller serving host data to the external UI process."""

    channel_name = "browser"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

        self._ipc_server: IPCServer | None = None

    def register_ipc_handler(self, ipc_server: IPCServer) -> None:
        self._ipc_server = ipc_server
        ipc_server.register_handler(
            self.channel_name,
            self._channel_handler,
        )

    def reset_host_data(self) -> None:
        """Reset cached data of the host part of the controller.

        Unlike 'reset', no server data are refreshed and no events
        are emitted, the frontend does that on its own.
        """
        self._loader_actions_model.reset()

    def emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> None:
        if data is None:
            data = {}
        super().emit_event(topic, data, source)

        if (
            self._ipc_server is None
            or topic not in FORWARDED_EVENT_TOPICS
        ):
            return

        self._ipc_server.trigger_method(
            self.channel_name,
            "emit_event",
            {"topic": topic, "data": data, "source": source},
        )

    def _channel_handler(
        self, ipc_server: IPCServer, message: RequestMessage
    ) -> Any:
        """Handle IPC requests of the Browser frontend.

        Called from a thread of the IPC server, not from the main thread.
        """
        method_name = message.method
        if method_name == "show":
            ipc_server.trigger_method(self.channel_name, "show")
            return None

        if method_name not in IPC_METHODS:
            raise ValueError(
                f"Method '{method_name}' can't be called via IPC."
            )
        func = getattr(self, method_name)
        params = message.params or {}
        if method_name in MAIN_THREAD_METHODS:
            self._execute_in_host_main_thread(func, **params)
            return None
        return func(**params)

    def _execute_in_host_main_thread(
        self, func: Callable[..., Any], **kwargs
    ) -> Any:
        """Execute a function in the main thread of the host."""
        if hasattr(self._host, "execute_in_main_thread"):
            return self._host.execute_in_main_thread(func, **kwargs)
        raise RuntimeError(
            "Missing implementation of 'execute_in_main_thread' on host."
        )
