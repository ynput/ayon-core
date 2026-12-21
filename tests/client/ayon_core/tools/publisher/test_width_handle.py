"""Drag handle that resizes the products column."""

from __future__ import annotations

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.publisher.widgets.widgets import WidthHandle


def _send(widget, event_type, x, button, buttons):
    event = QtGui.QMouseEvent(
        event_type,
        QtCore.QPointF(4, 4),
        QtCore.QPointF(x, 4),
        button,
        buttons,
        QtCore.Qt.NoModifier,
    )
    QtWidgets.QApplication.sendEvent(widget, event)


def test_drag_reports_offset_from_press(qtbot):
    handle = WidthHandle(None)
    qtbot.addWidget(handle)
    started = []
    offsets = []
    handle.drag_started.connect(lambda: started.append(True))
    handle.dragged.connect(offsets.append)

    left = QtCore.Qt.LeftButton
    no_button = QtCore.Qt.NoButton
    _send(handle, QtCore.QEvent.MouseButtonPress, 100, left, left)
    _send(handle, QtCore.QEvent.MouseMove, 70, no_button, left)
    _send(handle, QtCore.QEvent.MouseMove, 130, no_button, left)
    _send(handle, QtCore.QEvent.MouseButtonRelease, 130, left, no_button)
    _send(handle, QtCore.QEvent.MouseMove, 200, no_button, no_button)

    assert started == [True]
    assert offsets == [-30, 30]


def test_other_buttons_do_not_drag(qtbot):
    handle = WidthHandle(None)
    qtbot.addWidget(handle)
    offsets = []
    handle.dragged.connect(offsets.append)

    right = QtCore.Qt.RightButton
    _send(handle, QtCore.QEvent.MouseButtonPress, 100, right, right)
    _send(handle, QtCore.QEvent.MouseMove, 150, QtCore.Qt.NoButton, right)

    assert offsets == []
