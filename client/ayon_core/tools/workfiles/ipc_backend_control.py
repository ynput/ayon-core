from __future__ import annotations

from typing import Any

from ayon_core.ipc_communication import IPCServer, RequestMessage

from .abstract import AbstractWorkfilesFrontend
from .control import BaseWorkfileController


def _get_ipc_methods() -> frozenset[str]:
    """Methods that can be called by the frontend via IPC."""
    methods = {
        name
        for name in dir(AbstractWorkfilesFrontend)
        if not name.startswith("_")
    }
    methods.update((
        "duplicate_workfile",
        "get_current_project_name",
        # Used by Save As dialog
        "get_current_context",
    ))
    return frozenset(methods)


IPC_METHODS = _get_ipc_methods()


class IPCWorkfilesBackend(BaseWorkfileController):
    channel_name = "workfiles"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._ipc_server: IPCServer | None = None

    def register_ipc_handler(self, ipc_server: IPCServer):
        self._ipc_server = ipc_server
        ipc_server.register_handler(
            self.channel_name,
            self._channel_handler,
        )

    # --- Custom handling of events ---
    def emit_event(self, topic, data=None, source=None):
        """Use implemented event system to trigger event."""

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
    ):
        """Handle IPC messages for workfiles."""
        method_name = message.method
        if message.method == "show":
            ipc_server.trigger_method(
                self.channel_name,
                "show",
            )
            return None

        if method_name not in IPC_METHODS:
            raise ValueError(
                f"Method '{method_name}' can't be called via IPC."
            )
        func = getattr(self, method_name)
        if method_name in (
            "open_workfile",
            "save_as_workfile",
            "copy_workfile_representation",
            "duplicate_workfile",
            # Action plugins may use host API
            "get_workfile_action_items",
            "trigger_workfile_action",
        ):
            return self._execute_in_host_main_thread(func, **message.params)

        return func(**message.params)

    def _execute_in_host_main_thread(self, func, **kwargs) -> Any:
        """Execute a function in the main thread of DCC."""
        if hasattr(self._host, "execute_in_main_thread"):
            return self._host.execute_in_main_thread(func, **kwargs)
        raise RuntimeError(
            "Missing implementation of 'execute_in_main_thread' on host."
        )
