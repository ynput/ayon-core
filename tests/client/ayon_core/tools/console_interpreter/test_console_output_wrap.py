"""The console output widget offers an optional line wrap toggle."""
from __future__ import annotations

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.console_interpreter.ui.widgets import OutputTextWidget


def _toggle_wrap_from_context_menu(widget, monkeypatch):
    menus = []

    def _exec(menu, *args, **kwargs):
        menus.append(menu)
        action = next(
            action for action in menu.actions()
            if action.text() == "Wrap lines"
        )
        action.trigger()

    monkeypatch.setattr(QtWidgets.QMenu, "exec_", _exec)
    pos = QtCore.QPoint(5, 5)
    event = QtGui.QContextMenuEvent(
        QtGui.QContextMenuEvent.Mouse, pos, widget.mapToGlobal(pos)
    )
    widget.contextMenuEvent(event)
    assert menus


def test_wrap_lines_toggle(qtbot, monkeypatch):
    widget = OutputTextWidget()
    qtbot.addWidget(widget)
    widget.setLineWrapMode(QtWidgets.QTextEdit.NoWrap)

    _toggle_wrap_from_context_menu(widget, monkeypatch)
    assert widget.lineWrapMode() == QtWidgets.QTextEdit.WidgetWidth

    _toggle_wrap_from_context_menu(widget, monkeypatch)
    assert widget.lineWrapMode() == QtWidgets.QTextEdit.NoWrap
