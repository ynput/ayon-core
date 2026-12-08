"""Clipboard functions of 'ayon_core.lib' in process and over IPC."""
from __future__ import annotations

import os
import threading
import time

import pytest

from ayon_core.ipc_communication import IPCClient, IPCServer
from ayon_core.lib import (
    AbstractClipboardHandler,
    QtClipboardHandler,
    add_file_to_clipboard,
    add_files_to_clipboard,
    add_text_to_clipboard,
    get_clipboard_handler,
    register_clipboard_handler,
)
from ayon_core.tools.ipc_utils.clipboard import (
    CLIPBOARD_CHANNEL,
    IPCClipboardHandler,
    register_clipboard_channel,
)
from ayon_core.tools.ipc_utils.utils import start_main_thread_helper


@pytest.fixture
def clipboard(qapp):
    """Application clipboard cleared after the test.

    Content must be removed while the interpreter is alive, otherwise
        PySide6 may crash on exit on 'offscreen' platform.
    """
    clipboard = qapp.clipboard()
    clipboard.clear()
    yield clipboard
    clipboard.clear()


@pytest.fixture(autouse=True)
def reset_handler():
    register_clipboard_handler(None)
    yield
    register_clipboard_handler(None)


def _clipboard_paths(clipboard) -> list[str]:
    return [
        os.path.normpath(url.toLocalFile())
        for url in clipboard.mimeData().urls()
    ]


class _RecordingHandler(AbstractClipboardHandler):
    def __init__(self, result=True):
        self.calls = []
        self._result = result

    def add_text(self, text):
        self.calls.append(("text", text))
        return self._result

    def add_files(self, filepaths):
        self.calls.append(("files", filepaths))
        return self._result


class _FailingHandler(AbstractClipboardHandler):
    def add_text(self, text):
        raise RuntimeError("boom")

    def add_files(self, filepaths):
        raise RuntimeError("boom")


def test_qt_clipboard_is_default(clipboard):
    assert isinstance(get_clipboard_handler(), QtClipboardHandler)

    assert add_text_to_clipboard("some text") is True
    assert clipboard.text() == "some text"

    filepath = os.path.normpath("/tmp/sh010_comp_v001.exr")
    assert add_file_to_clipboard(filepath) is True
    assert _clipboard_paths(clipboard) == [filepath]


def test_qt_clipboard_without_gui_application(monkeypatch):
    from qtpy import QtGui

    monkeypatch.setattr(QtGui.QGuiApplication, "instance", lambda: None)
    assert add_text_to_clipboard("text") is False
    assert add_file_to_clipboard("/tmp/file.exr") is False


def test_registered_handler_is_used():
    handler = _RecordingHandler()
    register_clipboard_handler(handler)
    assert get_clipboard_handler() is handler

    assert add_text_to_clipboard("text") is True
    assert add_file_to_clipboard("/tmp/a.exr") is True
    assert add_files_to_clipboard(iter(["/tmp/a.exr", "/tmp/b.exr"]))
    assert handler.calls == [
        ("text", "text"),
        ("files", ["/tmp/a.exr"]),
        ("files", ["/tmp/a.exr", "/tmp/b.exr"]),
    ]

    register_clipboard_handler(None)
    assert isinstance(get_clipboard_handler(), QtClipboardHandler)


def test_failures_return_false():
    handler = _RecordingHandler(result=False)
    register_clipboard_handler(handler)
    assert add_text_to_clipboard("text") is False
    assert add_files_to_clipboard([]) is False
    assert handler.calls == [("text", "text")]

    register_clipboard_handler(_FailingHandler())
    assert add_text_to_clipboard("text") is False
    assert add_file_to_clipboard("/tmp/a.exr") is False


def test_ipc_handler_falls_back_to_qt_when_request_fails(clipboard):
    def _send_request(*args, **kwargs):
        raise RuntimeError("External process is not connected")

    register_clipboard_handler(IPCClipboardHandler(_send_request))
    assert add_text_to_clipboard("fallback") is True
    assert clipboard.text() == "fallback"


def _run_in_host_thread(qapp, func):
    """Run host side call in a thread, process Qt events of UI side.

    Host and UI process live in one process in the test. The UI side
        must process main thread callbacks while the host waits.
    """
    result = {}
    thread = threading.Thread(target=lambda: result.update(value=func()))
    thread.start()
    deadline = time.time() + 10
    while thread.is_alive() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    thread.join(1)
    return result.get("value")


@pytest.fixture
def ipc_connection(qapp):
    server = IPCServer()
    server.start()
    client = IPCClient(
        port=server.port, session_token=server.get_session_token()
    )
    start_main_thread_helper()
    yield server, client
    client.disconnect()
    server.stop()


def test_clipboard_over_ipc(qapp, clipboard, ipc_connection):
    server, client = ipc_connection
    register_clipboard_channel(client.register_channel_handler)
    assert CLIPBOARD_CHANNEL in client.channel_handlers
    assert client.connect()
    assert server.wait_for_client(5)

    sent = []

    def _send_request(channel, method, params, callback=None):
        sent.append((channel, method))
        return server.send_request(channel, method, params, callback)

    register_clipboard_handler(IPCClipboardHandler(_send_request))

    assert _run_in_host_thread(
        qapp, lambda: add_text_to_clipboard("from host")
    ) is True
    assert clipboard.text() == "from host"

    filepath = os.path.normpath("/tmp/sh010_comp_v001.exr")
    assert _run_in_host_thread(
        qapp, lambda: add_file_to_clipboard(filepath)
    ) is True
    assert _clipboard_paths(clipboard) == [filepath]
    assert sent == [
        (CLIPBOARD_CHANNEL, "add_text"),
        (CLIPBOARD_CHANNEL, "add_files"),
    ]


def test_ipc_timeout_returns_false(qapp, ipc_connection):
    server, client = ipc_connection
    # UI process does not answer in time
    client.register_channel_handler(
        CLIPBOARD_CHANNEL, lambda request: time.sleep(1) or True
    )
    assert client.connect()
    assert server.wait_for_client(5)

    register_clipboard_handler(IPCClipboardHandler(
        lambda channel, method, params, callback=None: server.send_request(
            channel, method, params, callback
        ),
        timeout=0.1,
    ))
    assert add_text_to_clipboard("late") is False
