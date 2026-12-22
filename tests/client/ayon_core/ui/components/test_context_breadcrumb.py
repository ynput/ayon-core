"""Tests for the context path widget."""

from __future__ import annotations

from qtpy import QtCore, QtGui, QtTest

from ayon_core.ui.components import ContextBreadcrumb


def _create_breadcrumb(qtbot, clickable):
    breadcrumb = ContextBreadcrumb(None, clickable=clickable)
    qtbot.addWidget(breadcrumb)
    breadcrumb.setText("project/shots/sh010/comp", "comp")
    breadcrumb.show()
    folders = []
    tasks = []
    breadcrumb.folder_clicked.connect(folders.append)
    breadcrumb.task_clicked.connect(lambda: tasks.append(True))
    return breadcrumb, folders, tasks


def _click_all_parts(breadcrumb):
    for label in breadcrumb._labels:
        QtTest.QTest.mouseClick(label, QtCore.Qt.LeftButton)


def test_clickable_parts(qtbot):
    breadcrumb, folders, tasks = _create_breadcrumb(qtbot, clickable=True)
    _click_all_parts(breadcrumb)
    assert folders == ["/shots", "/shots/sh010"]
    assert len(tasks) == 1


def test_parts_are_not_clickable_by_default(qtbot):
    breadcrumb, folders, tasks = _create_breadcrumb(qtbot, clickable=False)
    _click_all_parts(breadcrumb)
    assert not folders
    assert not tasks


def test_long_path_does_not_hide_short_parts(qtbot):
    breadcrumb, _, _ = _create_breadcrumb(qtbot, clickable=True)
    breadcrumb.setText(f"project/shots/{'long' * 10}/{'name' * 10}/comp")
    breadcrumb.resize(breadcrumb.minimumSizeHint().width() + 10, 20)
    [shots] = [
        label for label in breadcrumb._labels if label.text() == "shots"
    ]
    qtbot.waitUntil(lambda: shots.width() == shots.sizeHint().width())


def test_thumbnail_replaces_icon(qtbot):
    breadcrumb, _, _ = _create_breadcrumb(qtbot, clickable=True)
    assert breadcrumb._icon_label.isVisible()
    assert not breadcrumb._thumbnail_label.isVisible()

    breadcrumb.set_thumbnail(QtGui.QPixmap(28, 16))
    assert not breadcrumb._icon_label.isVisible()
    assert breadcrumb._thumbnail_label.isVisible()

    breadcrumb.set_thumbnail(None)
    assert breadcrumb._icon_label.isVisible()
    assert not breadcrumb._thumbnail_label.isVisible()
