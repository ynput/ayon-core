"""Workfile template build controller running in the host process.

The UI process uses 'IPCTemplateBuildFrontend' which sends all calls of
'AbstractTemplateBuildController' methods to this backend.
"""
from __future__ import annotations

import typing
from typing import Any, Optional

from .abstract import AbstractTemplateBuildController
from .control import TemplateBuildController

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import IPCServer, RequestMessage
    from ayon_core.pipeline.workfile.workfile_template_builder import (
        AbstractTemplateBuilder,
        PlaceholderItem,
    )

# Methods that can be called by the frontend via IPC
IPC_METHODS = frozenset(AbstractTemplateBuildController.__abstractmethods__)
# Methods that don't touch the builder nor the scene
NOT_MAIN_THREAD_METHODS = frozenset({
    "get_host_name",
    "is_builder_available",
    "is_update_mode",
})


class IPCTemplateBuildBackend:
    """Serve template builder of the host to the external UI process.

    The host passes the builder when it shows the placeholder dialog or
        opens the template, see 'IPCHostTools.show_placeholder_dialog'
        and 'IPCHostTools.open_workfile_template'.

    Args:
        host (Any): Host integration.

    """
    channel_name = "workfile_template"

    def __init__(self, host: Any) -> None:
        self._host = host
        self._controller = TemplateBuildController(host, None)

    def register_ipc_handler(self, ipc_server: IPCServer) -> None:
        ipc_server.register_handler(
            self.channel_name,
            self._channel_handler,
        )

    def set_builder(
        self,
        builder: Optional[AbstractTemplateBuilder],
        update_mode: bool = False,
        update_item: Optional[PlaceholderItem] = None,
    ) -> None:
        """Set builder used by the UI.

        Args:
            builder (Optional[AbstractTemplateBuilder]): Template builder.
            update_mode (bool): Placeholder dialog updates 'update_item'.
            update_item (Optional[PlaceholderItem]): Placeholder to update.

        """
        controller = TemplateBuildController(self._host, builder)
        if update_mode:
            controller.set_update_mode(update_item)
        self._controller = controller

    def _channel_handler(
        self, ipc_server: IPCServer, message: RequestMessage
    ) -> Any:
        """Handle requests of the frontend from a connection thread."""
        method_name = message.method
        if method_name not in IPC_METHODS:
            raise ValueError(
                f"Method '{method_name}' can't be called via IPC."
            )
        func = getattr(self._controller, method_name)
        params = message.params or {}
        if method_name in NOT_MAIN_THREAD_METHODS:
            return func(**params)

        if hasattr(self._host, "execute_in_main_thread"):
            return self._host.execute_in_main_thread(func, **params)
        raise RuntimeError(
            "Missing implementation of 'execute_in_main_thread' on host."
        )
