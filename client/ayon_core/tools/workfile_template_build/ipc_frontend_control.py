"""Workfile template build controller running in the external UI process.

All methods are sent to 'IPCTemplateBuildBackend' in the host process.
"""
from __future__ import annotations

import typing
from typing import Any, Optional

from qtpy import QtCore

from ayon_core.ipc_communication import WaitCallback
from ayon_core.tools.ipc_utils.utils import execute_in_main_thread

from .abstract import AbstractTemplateBuildController

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import RequestMessage
    from ayon_core.lib import AbstractAttrDef
    from ayon_core.tools.ipc_utils.utils import CommunicationInfo

    from .window import WorkfileBuildPlaceholderDialog


class IPCTemplateBuildFrontend(AbstractTemplateBuildController):
    """Template build controller proxying all methods via IPC.

    Args:
        com_info (CommunicationInfo): Communication with the host process.

    """
    channel_name = "workfile_template"

    def __init__(self, com_info: CommunicationInfo) -> None:
        self._com_info: CommunicationInfo = com_info
        self._dialog: Optional[WorkfileBuildPlaceholderDialog] = None

        com_info.register_channel_handler(
            self.channel_name, self._handle_request
        )

    def get_host_name(self) -> Optional[str]:
        return self._trigger_getter("get_host_name")

    def is_builder_available(self) -> bool:
        return self._trigger_getter("is_builder_available")

    def is_update_mode(self) -> bool:
        return self._trigger_getter("is_update_mode")

    def get_update_item_info(self) -> Optional[dict[str, Any]]:
        return self._trigger_getter("get_update_item_info")

    def get_placeholder_plugin_items(self) -> list[dict[str, str]]:
        return self._trigger_getter("get_placeholder_plugin_items")

    def get_placeholder_options(
        self,
        plugin_identifier: str,
        options: Optional[dict[str, Any]] = None,
    ) -> list[AbstractAttrDef]:
        return self._trigger_getter(
            "get_placeholder_options",
            plugin_identifier=plugin_identifier,
            options=options,
        )

    def create_placeholder(
        self, plugin_identifier: str, options: dict[str, Any]
    ) -> None:
        self._trigger_getter(
            "create_placeholder",
            plugin_identifier=plugin_identifier,
            options=options,
        )

    def update_placeholder(self, options: dict[str, Any]) -> None:
        self._trigger_getter("update_placeholder", options=options)

    def open_template(self) -> None:
        self._trigger_getter("open_template")

    def _handle_request(self, req: RequestMessage) -> None:
        if req.method == "show_placeholder_dialog":
            execute_in_main_thread(self._show_placeholder_dialog)

        elif req.method == "show_open_template":
            execute_in_main_thread(self._show_open_template)

        else:
            raise ValueError(f"Unknown method '{req.method}'.")

    def _show_placeholder_dialog(self) -> None:
        if self._dialog is None:
            from .window import WorkfileBuildPlaceholderDialog

            self._dialog = WorkfileBuildPlaceholderDialog(controller=self)
            self._dialog.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint)

        self._dialog.refresh()
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
        self._dialog.showNormal()

    def _show_open_template(self) -> None:
        from .lib import open_template_ui

        open_template_ui(None, None, controller=self)

    def _trigger_getter(self, method_name: str, **kwargs) -> Any:
        """Call a backend method and wait for the result.

        Must be called from the main thread, Qt events are processed
            while waiting.

        Args:
            method_name (str): Name of method to call.
            **kwargs: Parameters for the method.

        Returns:
            Any: Result of the method.

        """
        response_callback = WaitCallback()
        self._com_info.send_request(
            self.channel_name,
            method_name,
            kwargs,
            callback=response_callback,
        )
        app = QtCore.QCoreApplication.instance()
        while not response_callback.is_done():
            if not self._com_info.is_parent_process_alive():
                raise RuntimeError(
                    "Parent process has exited"
                    f" while waiting for '{method_name}'"
                )
            if app is not None:
                app.processEvents(QtCore.QEventLoop.AllEvents, 5)
            response_callback.wait(0.01)

        response = response_callback.response
        if response is None:
            raise RuntimeError(f"No response payload for '{method_name}'")

        if not response.ok:
            raise RuntimeError(
                response.error or f"Request '{method_name}' failed"
            )
        return response.result
