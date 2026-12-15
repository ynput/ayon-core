"""Task field of the publisher changes on wheel only when it has focus."""
from __future__ import annotations

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.tools.publisher.widgets.product_context import TasksCombobox


def _scroll_down(widget: QtWidgets.QWidget) -> None:
    pos = QtCore.QPointF(widget.rect().center())
    event = QtGui.QWheelEvent(
        pos,
        QtCore.QPointF(widget.mapToGlobal(widget.rect().center())),
        QtCore.QPoint(0, 0),
        QtCore.QPoint(0, -120),
        QtCore.Qt.NoButton,
        QtCore.Qt.NoModifier,
        QtCore.Qt.NoScrollPhase,
        False,
    )
    QtWidgets.QApplication.sendEvent(widget, event)


def test_wheel_changes_task_only_with_focus(qtbot):
    container = QtWidgets.QWidget()
    other_input = QtWidgets.QLineEdit(container)
    combobox = TasksCombobox(None, container)
    for task_name in ("animation", "layout"):
        combobox._model.appendRow(QtGui.QStandardItem(task_name))
    layout = QtWidgets.QVBoxLayout(container)
    layout.addWidget(other_input)
    layout.addWidget(combobox)
    qtbot.addWidget(container)
    container.show()
    container.activateWindow()
    qtbot.waitUntil(container.isActiveWindow)
    combobox.setCurrentIndex(0)

    other_input.setFocus()
    qtbot.waitUntil(other_input.hasFocus)
    _scroll_down(combobox)
    assert combobox.currentText() == "animation"

    combobox.setFocus()
    qtbot.waitUntil(combobox.hasFocus)
    _scroll_down(combobox)
    assert combobox.currentText() == "layout"
