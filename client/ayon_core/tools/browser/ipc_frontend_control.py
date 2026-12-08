"""Browser controller running in the external UI process.

Server data are served by the models of 'BrowserController' in this
process, the Browser UI also queries the server directly. Only methods
that need the host are sent to 'IPCBrowserBackend' in the host process.
"""
from __future__ import annotations

import typing
from typing import Any

from qtpy import QtCore

from ayon_core.ipc_communication import WaitCallback
from ayon_core.tools.ipc_utils.utils import execute_in_main_thread

from .abstract import ActionItem, LoadersGrouping
from .control import BrowserController

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import RequestMessage
    from ayon_core.tools.ipc_utils.utils import CommunicationInfo

    from .ui import BrowserWindow

_NOT_SET = object()


class _WorkerTask(QtCore.QRunnable):
    def __init__(self, func, *args, **kwargs):
        super().__init__()
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def run(self):
        self._func(*self._args, **self._kwargs)


class IPCBrowserFrontend(BrowserController):
    """Browser controller proxying host related methods via IPC.

    Args:
        com_info (CommunicationInfo): Communication with the host process.

    """
    channel_name = "browser"

    def __init__(self, com_info: CommunicationInfo) -> None:
        super().__init__(host=None)
        self._com_info: CommunicationInfo = com_info
        self._window: BrowserWindow | None = None
        # Values that don't change for the lifetime of the host process
        self._host_values: dict[str, Any] = {}
        # One thread keeps order of the requests
        self._thread_pool = QtCore.QThreadPool()
        self._thread_pool.setMaxThreadCount(1)

        com_info.register_channel_handler(
            self.channel_name, self._handle_request
        )

    def reset(self) -> None:
        self._trigger_method("reset_host_data")
        super().reset()

    def get_window_subtitle(self) -> str | None:
        return self._get_host_value("get_window_subtitle")

    def get_current_context(self) -> dict[str, str | None]:
        return self._trigger_getter("get_current_context")

    def is_standard_projects_filter_enabled(self) -> bool:
        return self._get_host_value("is_standard_projects_filter_enabled")

    def is_loaded_products_supported(self) -> bool:
        return self._get_host_value("is_loaded_products_supported")

    def get_loaded_representation_ids(self, project_name: str) -> set[str]:
        return self._trigger_getter(
            "get_loaded_representation_ids",
            project_name=project_name,
        )

    def get_action_items(
        self,
        project_name: str,
        entity_ids: set[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        return self._trigger_getter(
            "get_action_items",
            project_name=project_name,
            entity_ids=entity_ids,
            entity_type=entity_type,
            loaders_grouping=loaders_grouping,
        )

    def warm_up_action_items(self, project_name: str) -> None:
        self._trigger_method(
            "warm_up_action_items",
            project_name=project_name,
        )

    def prefetch_version_action_contexts(
        self, project_name: str, version_ids: set[str]
    ) -> None:
        self._trigger_method(
            "prefetch_version_action_contexts",
            project_name=project_name,
            version_ids=version_ids,
        )

    def trigger_action_item(
        self,
        identifier: str,
        project_name: str,
        selected_ids: set[str],
        selected_entity_type: str,
        data: dict[str, Any] | None,
        options: dict[str, Any],
        form_values: dict[str, Any],
        alternative_identifier: str | None,
    ) -> None:
        self._trigger_method(
            "trigger_action_item",
            identifier=identifier,
            project_name=project_name,
            selected_ids=selected_ids,
            selected_entity_type=selected_entity_type,
            data=data,
            options=options,
            form_values=form_values,
            alternative_identifier=alternative_identifier,
        )

    def _handle_request(self, req: RequestMessage) -> None:
        if req.method == "show":
            execute_in_main_thread(self._show_window)

        elif req.method == "emit_event":
            execute_in_main_thread(self.emit_event, **req.params)

    def _show_window(self) -> None:
        if self._window is None:
            from .ui import BrowserWindow

            self._window = BrowserWindow(controller=self)
            self._window.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint)

        self._window.show()
        self._window.raise_()
        self._window.activateWindow()
        self._window.showNormal()
        self._window.refresh()

    def _get_host_value(self, method_name: str) -> Any:
        value = self._host_values.get(method_name, _NOT_SET)
        if value is _NOT_SET:
            value = self._trigger_getter(method_name)
            self._host_values[method_name] = value
        return value

    def _trigger_getter(self, method_name: str, **kwargs) -> Any:
        """Call a backend method and wait for the result.

        Can be called from any thread.

        Args:
            method_name (str): Name of method to call.
            **kwargs: Parameters for the method.

        Returns:
            Any: Result of the method.

        """
        return self._trigger(method_name, kwargs, True)

    def _trigger_method(self, method_name: str, **kwargs) -> None:
        """Call a backend method without waiting for a response.

        Args:
            method_name (str): Name of method to call.
            **kwargs: Parameters for the method.

        """
        self._trigger(method_name, kwargs, False)

    def _trigger(
        self,
        method_name: str,
        params: dict[str, Any],
        wait: bool,
    ) -> Any:
        response_callback = WaitCallback()
        task = _WorkerTask(
            self._com_info.send_request,
            self.channel_name,
            method_name,
            params,
            callback=response_callback,
        )
        self._thread_pool.start(task)
        if not wait:
            return None

        app = QtCore.QCoreApplication.instance()
        # The Browser calls the controller also from worker threads,
        #   only the main thread may process Qt events while waiting.
        in_main_thread = (
            app is not None
            and QtCore.QThread.currentThread() == app.thread()
        )
        while not response_callback.is_done():
            if not self._com_info.is_parent_process_alive():
                raise RuntimeError(
                    "Parent process has exited"
                    f" while waiting for '{method_name}'"
                )
            if in_main_thread:
                # Keep UI and queued callbacks responsive
                app.processEvents(QtCore.QEventLoop.AllEvents, 5)
                response_callback.wait(0.01)
            else:
                response_callback.wait(0.1)

        response = response_callback.response
        if response is None:
            raise RuntimeError(f"No response payload for '{method_name}'")

        if not response.ok:
            raise RuntimeError(
                response.error or f"Request '{method_name}' failed"
            )
        return response.result
