"""Scene Inventory controller running in the host process for an external UI.

The UI process uses 'IPCSceneInventoryFrontend' which sends all calls of
'AbstractSceneInventoryController' methods to this backend.
"""
from __future__ import annotations

import typing
from typing import Any, Callable, Optional

from .abstract import AbstractSceneInventoryController
from .control import SceneInventoryController

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import IPCServer, RequestMessage

# Methods that can be called by the frontend via IPC
# - event methods are handled by each side on its own
IPC_METHODS = frozenset(
    name
    for name in AbstractSceneInventoryController.__abstractmethods__
    if name not in ("emit_event", "register_event_callback")
)
# Methods that use the host or pipeline logic (containers, loaders,
#   inventory actions) and must run in the host main thread
MAIN_THREAD_METHODS = frozenset({
    "reset",
    "get_current_context",
    "get_current_project_name",
    "get_current_folder_id",
    "get_container_items",
    "get_container_items_by_id",
    "update_containers",
    "remove_containers",
    "get_inventory_action_items",
    "trigger_inventory_action",
    "get_switch_loader_items",
    "switch_containers",
})


class IPCSceneInventoryBackend(SceneInventoryController):
    """Scene Inventory controller serving the external UI process."""

    channel_name = "sceneinventory"
    _ipc_server: Optional[IPCServer] = None

    def register_ipc_handler(self, ipc_server: IPCServer) -> None:
        self._ipc_server = ipc_server
        ipc_server.register_handler(
            self.channel_name,
            self._channel_handler,
        )

    def emit_event(
        self,
        topic: str,
        data: Optional[dict[str, Any]] = None,
        source: Optional[str] = None,
    ) -> None:
        if data is None:
            data = {}
        super().emit_event(topic, data, source)

        if self._ipc_server is None:
            return

        self._ipc_server.trigger_method(
            self.channel_name,
            "emit_event",
            {"topic": topic, "data": data, "source": source},
        )

    def _channel_handler(
        self, ipc_server: IPCServer, message: RequestMessage
    ) -> Any:
        """Handle IPC requests of the Scene Inventory frontend.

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
            return self._execute_in_host_main_thread(func, **params)
        return func(**params)

    def _execute_in_host_main_thread(
        self, func: Callable[..., Any], **kwargs
    ) -> Any:
        """Execute a function in the main thread of the host.

        The host implementation must wait for the result.
        """
        if hasattr(self._host, "execute_in_main_thread"):
            return self._host.execute_in_main_thread(func, **kwargs)
        raise RuntimeError(
            "Missing implementation of 'execute_in_main_thread' on host."
        )
