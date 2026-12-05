"""Showing the workfiles tool again restores a minimized window."""
from __future__ import annotations

from unittest import mock

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.tools.utils.host_tools import HostToolsHelper
from ayon_core.tools.workfiles.widgets.window import WorkfilesToolWindow


class _Window(QtWidgets.QWidget):
    """Window using only the show logic of the workfiles tool."""

    ensure_visible = WorkfilesToolWindow.ensure_visible
    set_window_on_top = WorkfilesToolWindow.set_window_on_top

    def __init__(self):
        super().__init__()
        flags = self.windowFlags() | QtCore.Qt.Window
        self.setWindowFlags(flags)
        self._default_window_flags = flags
        self._controller = mock.Mock()
        self.refresh = mock.Mock()


@pytest.fixture
def window(qtbot):
    window = _Window()
    qtbot.addWidget(window)
    return window


def _show_workfiles(window, on_top):
    helper = HostToolsHelper()
    with mock.patch.object(
        helper, "get_workfiles_tool", return_value=window
    ):
        helper.show_workfiles(on_top=on_top)


@pytest.mark.parametrize("on_top", [False, True])
def test_show_workfiles_restores_minimized_window(qtbot, window, on_top):
    window.show()
    window.showMinimized()
    qtbot.waitUntil(window.isMinimized)

    _show_workfiles(window, on_top)

    assert window.isVisible()
    assert not window.isMinimized()
    assert bool(
        window.windowFlags() & QtCore.Qt.WindowStaysOnTopHint
    ) is on_top
    window.refresh.assert_called_once()


def test_show_workfiles_keeps_window_maximized(qtbot, window):
    window.show()
    window.showMaximized()
    window.showMinimized()
    qtbot.waitUntil(window.isMinimized)

    _show_workfiles(window, False)

    assert not window.isMinimized()
    assert window.isMaximized()
