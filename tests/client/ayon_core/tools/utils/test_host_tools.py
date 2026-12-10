"""Tests for 'HostToolsHelper' caching of tool windows."""
from __future__ import annotations

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.tools.utils import host_tools


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_deleted_tool_window_is_recreated(qapp, monkeypatch):
    """A tool window deleted by the host is created again on next use.

    Substance Painter deletes all AYON windows when its AYON plugin is
    stopped; showing a tool after the plugin started again must not fail
    with "Internal C++ object already deleted".
    """
    import ayon_core.tools.experimental_tools as experimental_tools

    class _Dialog(QtWidgets.QDialog):
        def __init__(self, parent=None):
            super().__init__(parent)

    monkeypatch.setattr(experimental_tools, "ExperimentalToolsDialog", _Dialog)

    helper = host_tools.HostToolsHelper()
    dialog = helper.get_experimental_tools_dialog(None)
    assert helper.get_experimental_tools_dialog(None) is dialog

    destroyed = []
    dialog.destroyed.connect(lambda: destroyed.append(True))
    dialog.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(
        None, QtCore.QEvent.DeferredDelete
    )
    assert destroyed

    new_dialog = helper.get_experimental_tools_dialog(None)
    assert new_dialog is not dialog
    helper.show_experimental_tools_dialog()
    assert new_dialog.isVisible()
    new_dialog.close()
