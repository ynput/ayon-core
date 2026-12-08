"""Put content to the clipboard from any AYON process.

Functions use the registered clipboard handler. Without a registered
handler, the clipboard of the Qt application of the current process is
used. When AYON tools run in an external process via IPC, that process
handles the clipboard, so a host without Qt can use it too.

Example:
    >>> from ayon_core.lib import add_text_to_clipboard
    >>> if not add_text_to_clipboard("/path/to/file.exr"):
    ...     print("Failed to copy path to clipboard")

"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Iterable, Optional

log = logging.getLogger(__name__)


class AbstractClipboardHandler(ABC):
    """Handler putting content to the clipboard.

    Each method replaces the clipboard content and returns whether
        the content was put to the clipboard.
    """
    @abstractmethod
    def add_text(self, text: str) -> bool:
        """Put text to the clipboard.

        Args:
            text (str): Text to copy.

        Returns:
            bool: Text was put to the clipboard.

        """
        pass

    @abstractmethod
    def add_files(self, filepaths: list[str]) -> bool:
        """Put files to the clipboard, e.g. to paste them to file browser.

        Args:
            filepaths (list[str]): Paths to files.

        Returns:
            bool: Files were put to the clipboard.

        """
        pass


class QtClipboardHandler(AbstractClipboardHandler):
    """Use clipboard of Qt application running in the current process.

    Must be called from the main thread of the Qt application. Content
        is not copied if the process does not run a Qt GUI application.
    """
    def add_text(self, text: str) -> bool:
        clipboard = self._get_clipboard()
        if clipboard is None:
            return False
        clipboard.setText(text)
        return True

    def add_files(self, filepaths: list[str]) -> bool:
        clipboard = self._get_clipboard()
        if clipboard is None:
            return False

        from qtpy import QtCore

        mime_data = QtCore.QMimeData()
        mime_data.setUrls([
            QtCore.QUrl.fromLocalFile(filepath)
            for filepath in filepaths
        ])
        clipboard.setMimeData(mime_data)
        return True

    @staticmethod
    def _get_clipboard():
        try:
            from qtpy import QtGui
        except Exception:
            return None

        app = QtGui.QGuiApplication.instance()
        if not isinstance(app, QtGui.QGuiApplication):
            return None
        return QtGui.QGuiApplication.clipboard()


class _ClipboardState:
    handler: Optional[AbstractClipboardHandler] = None


def register_clipboard_handler(
    handler: Optional[AbstractClipboardHandler],
) -> None:
    """Set handler used by clipboard functions.

    Used e.g. when AYON tools run in an external process. Pass None to
        use the Qt clipboard of the current process again.

    Args:
        handler (Optional[AbstractClipboardHandler]): Clipboard handler.

    """
    _ClipboardState.handler = handler


def get_clipboard_handler() -> AbstractClipboardHandler:
    """Clipboard handler used by clipboard functions.

    Returns:
        AbstractClipboardHandler: Registered handler, or handler using
            the Qt clipboard of the current process.

    """
    if _ClipboardState.handler is not None:
        return _ClipboardState.handler
    return QtClipboardHandler()


def add_text_to_clipboard(text: str) -> bool:
    """Replace clipboard content with text.

    Args:
        text (str): Text to copy.

    Returns:
        bool: Text was put to the clipboard.

    """
    handler = get_clipboard_handler()
    try:
        return bool(handler.add_text(text))
    except Exception:
        log.warning("Failed to copy text to clipboard.", exc_info=True)
        return False


def add_file_to_clipboard(filepath: str) -> bool:
    """Replace clipboard content with a file.

    The file can be pasted e.g. to a file browser or a chat application.

    Args:
        filepath (str): Path to file.

    Returns:
        bool: File was put to the clipboard.

    """
    return add_files_to_clipboard([filepath])


def add_files_to_clipboard(filepaths: Iterable[str]) -> bool:
    """Replace clipboard content with files.

    Args:
        filepaths (Iterable[str]): Paths to files.

    Returns:
        bool: Files were put to the clipboard.

    """
    filepaths = [str(filepath) for filepath in filepaths]
    if not filepaths:
        return False

    handler = get_clipboard_handler()
    try:
        return bool(handler.add_files(filepaths))
    except Exception:
        log.warning("Failed to copy files to clipboard.", exc_info=True)
        return False
