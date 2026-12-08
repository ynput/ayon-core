"""Clipboard of host process handled by the external UI process.

The host registers 'IPCClipboardHandler', so clipboard functions of
'ayon_core.lib' send the content to the UI process, which puts it to its
Qt clipboard. The host does not need Qt for that.
"""
from __future__ import annotations

import logging
import time
import typing
from typing import Any, Callable

from ayon_core.ipc_communication import WaitCallback
from ayon_core.lib.clipboard import (
    AbstractClipboardHandler,
    QtClipboardHandler,
)

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import RequestMessage

log = logging.getLogger(__name__)

CLIPBOARD_CHANNEL = "clipboard"


class IPCClipboardHandler(AbstractClipboardHandler):
    """Send clipboard content to the external UI process.

    Falls back to Qt clipboard of the current process if the request
        fails.

    Args:
        send_request_func (Callable[..., Any]): Sends request to the UI
            process, signature of 'IPCHostTools.send_request'.
        timeout (float): Seconds to wait for the UI process.

    """
    def __init__(
        self,
        send_request_func: Callable[..., Any],
        timeout: float = 5.0,
    ) -> None:
        self._send_request_func = send_request_func
        self._timeout = timeout
        self._fallback = QtClipboardHandler()

    def add_text(self, text: str) -> bool:
        result = self._send("add_text", {"text": text})
        if result is None:
            return self._fallback.add_text(text)
        return result

    def add_files(self, filepaths: list[str]) -> bool:
        result = self._send("add_files", {"filepaths": filepaths})
        if result is None:
            return self._fallback.add_files(filepaths)
        return result

    def _send(self, method: str, params: dict[str, Any]) -> bool | None:
        """Send request to UI process.

        Returns:
            bool | None: Result of UI process, None if the request failed.

        """
        callback = WaitCallback()
        try:
            self._send_request_func(
                CLIPBOARD_CHANNEL, method, params, callback=callback
            )
        except Exception:
            log.warning(
                "Failed to send clipboard request to UI process.",
                exc_info=True,
            )
            return None

        if not callback.wait(self._timeout):
            log.warning("UI process did not handle clipboard in time.")
            return False

        response = callback.response
        if response is None or not response.ok:
            log.warning(
                "UI process failed to handle clipboard: %s",
                response.error if response is not None else None,
            )
            return False
        return bool(response.result)


def register_clipboard_channel(
    register_func: Callable[[str, Callable[[RequestMessage], Any]], None],
    timeout: float = 5.0,
) -> None:
    """Handle clipboard requests of host in the UI process.

    Args:
        register_func (Callable): Registers channel handler on IPC client.
        timeout (float): Seconds to wait for the Qt main thread.

    """
    handler = QtClipboardHandler()

    def _handle_request(request: RequestMessage) -> bool:
        params = request.params or {}
        if request.method == "add_text":
            return _run_in_main_thread(
                handler.add_text, timeout, params["text"]
            )
        if request.method == "add_files":
            return _run_in_main_thread(
                handler.add_files, timeout, list(params["filepaths"])
            )
        raise ValueError(f"Unknown clipboard method '{request.method}'.")

    register_func(CLIPBOARD_CHANNEL, _handle_request)


def _run_in_main_thread(
    func: Callable[..., bool], timeout: float, *args
) -> bool:
    """Run function in Qt main thread and wait for the result.

    Requests are handled in a connection thread, Qt clipboard must be
        used from the main thread.
    """
    from .utils import WrappedCallbackItem, execute_in_main_thread

    item = WrappedCallbackItem(func, *args)
    execute_in_main_thread(item)
    deadline = time.time() + timeout
    while not item.done:
        if time.time() > deadline:
            return False
        time.sleep(0.01)

    if item.exception is not item.not_set:
        raise item.exception
    return bool(item.result)
