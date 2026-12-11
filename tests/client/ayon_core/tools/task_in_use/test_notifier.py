"""Test notice of task in-use tracking inside the application."""
from __future__ import annotations

import threading
from unittest import mock

import pytest

pytest.importorskip("pytestqt")

from qtpy import QtCore, QtWidgets  # noqa: E402

from ayon_core.host import ITaskInUseHost, IWorkfileHost  # noqa: E402

from ayon_core.pipeline.workfile.task_usage import (  # noqa: E402
    TaskInUseNotice,
    TaskUsageContext,
    TaskUsageItem,
)
from ayon_core.tools.task_in_use import notifier as notifier_module  # noqa: E402, E501

_PLACEHOLDER = object()


def _notice(workfile: str | None = None) -> TaskInUseNotice:
    return TaskInUseNotice(
        "project",
        "task-id",
        TaskUsageContext("project", "/shots/sh010", "anim", workfile),
        _items(),
    )


def _items() -> list[TaskUsageItem]:
    return [
        TaskUsageItem(
            session_id="other-user",
            username="artist2",
            machine="machine",
            host_name="maya",
            workfile="sh010_anim_v001.ma",
            opened_at="2026-01-01T12:00:00+00:00",
            updated_at="2026-01-01T12:00:00+00:00",
            user_full_name="Artist Two",
        )
    ]


@pytest.fixture
def shown(monkeypatch):
    """Calls of the function that shows the notice."""
    calls = []

    def _show_task_in_use_notice(notice, delay=1000):
        calls.append({
            "thread": QtCore.QThread.currentThread(),
            "notice": notice,
        })

    monkeypatch.setattr(
        notifier_module, "show_task_in_use_notice", _show_task_in_use_notice
    )
    return calls


def test_notice_is_shown_in_thread_of_notifier(qtbot, shown):
    """Notice requested from other thread is not shown in that thread."""
    calls = shown
    notifier = notifier_module._TaskInUseNotifier()
    notice = _notice()

    thread = threading.Thread(target=notifier.request_notice, args=(notice,))
    thread.start()
    thread.join(5)
    # Nothing is shown until the event loop is processed
    assert calls == []

    qtbot.waitUntil(lambda: bool(calls), timeout=5000)
    (call,) = calls
    assert call["thread"] is notifier.thread()
    assert call["thread"] is QtCore.QThread.currentThread()
    assert call["notice"] == notice


def test_notice_does_not_keep_application_running(qtbot):
    """Application quits when its main window is closed."""
    notifier_module.show_task_in_use_notice(_notice(), delay=0)
    qtbot.waitUntil(
        lambda: notifier_module._notice_dialog is not None, timeout=5000
    )
    dialog = notifier_module._notice_dialog
    assert dialog.isVisible()
    assert not dialog.testAttribute(QtCore.Qt.WA_QuitOnClose)
    dialog.close()
    qtbot.waitUntil(
        lambda: notifier_module._notice_dialog is None, timeout=5000
    )


def _get_visible_buttons(dialog) -> list[str]:
    return [
        button.text()
        for button in dialog.findChildren(QtWidgets.QAbstractButton)
        if not button.isHidden()
    ]


@pytest.fixture
def notice(qtbot, monkeypatch):
    """Show notice in an application with a workfile opened."""
    host = mock.Mock(spec=IWorkfileHost)
    save_next_version = mock.Mock()
    monkeypatch.setattr(notifier_module, "registered_host", lambda: host)
    monkeypatch.setattr(
        notifier_module, "save_next_version", save_next_version
    )

    def _show(workfile, notice_workfile=_PLACEHOLDER):
        if notice_workfile is _PLACEHOLDER:
            notice_workfile = workfile
        host.get_current_workfile.return_value = workfile
        notifier_module.show_task_in_use_notice(
            _notice(notice_workfile), delay=0
        )
        qtbot.waitUntil(
            lambda: notifier_module._notice_dialog is not None, timeout=5000
        )
        return notifier_module._notice_dialog

    yield _show, save_next_version

    if notifier_module._notice_dialog is not None:
        notifier_module._notice_dialog.close()


def test_notice_offers_increment_and_save(qtbot, notice):
    """User can save a new version of the workfile other user has opened."""
    show, save_next_version = notice
    dialog = show("C:/work/sh010/SH010_ANIM_V001.ma")
    assert _get_visible_buttons(dialog) == ["Increment and save", "OK"]

    for button in dialog.findChildren(QtWidgets.QAbstractButton):
        if button.text() == "Increment and save":
            button.click()
    qtbot.waitUntil(
        lambda: notifier_module._notice_dialog is None, timeout=5000
    )
    save_next_version.assert_called_once_with()


@pytest.mark.parametrize(
    "workfile", ["C:/work/sh010/sh010_anim_v002.ma", None]
)
def test_notice_without_increment_and_save(qtbot, notice, workfile):
    """Other workfile is opened, the user is only informed."""
    show, save_next_version = notice
    dialog = show(workfile)
    assert _get_visible_buttons(dialog) == ["OK"]

    dialog.close()
    qtbot.waitUntil(
        lambda: notifier_module._notice_dialog is None, timeout=5000
    )
    save_next_version.assert_not_called()


def test_notice_offers_increment_and_save_of_workfile_opened_later(
    qtbot, notice
):
    """Task was claimed before the application did open the workfile.

    E.g. Blender opens the workfile of the launch after the host is
    installed.
    """
    show, save_next_version = notice
    dialog = show("C:/work/sh010/sh010_anim_v001.ma", notice_workfile=None)
    assert _get_visible_buttons(dialog) == ["Increment and save", "OK"]
    dialog.close()
    qtbot.waitUntil(
        lambda: notifier_module._notice_dialog is None, timeout=5000
    )


def test_notice_of_other_workfile_without_increment_and_save(qtbot, notice):
    """Notice context is not the current workfile of the application.

    E.g. the application has opened more workfiles, a new version would be
    saved from another workfile.
    """
    show, save_next_version = notice
    dialog = show(
        "C:/work/sh010/sh010_anim_v002.ma",
        notice_workfile="C:/work/sh010/sh010_anim_v001.ma",
    )
    assert _get_visible_buttons(dialog) == ["OK"]
    dialog.close()
    qtbot.waitUntil(
        lambda: notifier_module._notice_dialog is None, timeout=5000
    )
    save_next_version.assert_not_called()


def test_host_shows_notice_in_qt_by_default(qtbot, shown, monkeypatch):
    """Default host implementation shows the notice in Qt application.

    The notice is requested from the background thread of the tracker,
    but is shown in the thread of Qt application.
    """
    monkeypatch.setattr(notifier_module, "_notifier", None)
    host = mock.Mock(spec=ITaskInUseHost)
    notice = _notice()
    results = []

    thread = threading.Thread(
        target=lambda: results.append(
            ITaskInUseHost.show_task_in_use_notice(host, notice)
        )
    )
    thread.start()
    thread.join(5)
    assert results == [True]
    assert notifier_module._notifier is not None

    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    (call,) = shown
    assert call["thread"] is QtCore.QThread.currentThread()
    assert call["notice"] == notice


def test_request_notice_reuses_notifier(qtbot, shown, monkeypatch):
    monkeypatch.setattr(notifier_module, "_notifier", None)

    assert notifier_module.request_task_in_use_notice(_notice())
    notifier = notifier_module._notifier
    assert notifier_module.request_task_in_use_notice(_notice())
    assert notifier_module._notifier is notifier
    assert notifier.thread() is QtCore.QCoreApplication.instance().thread()
    qtbot.waitUntil(lambda: len(shown) == 2, timeout=5000)


def test_request_notice_without_qt_ui(monkeypatch):
    """Nothing is shown in application without UI."""
    monkeypatch.setattr(notifier_module, "_notifier", None)
    monkeypatch.setattr(
        notifier_module.QtWidgets.QApplication, "instance", lambda: None
    )
    assert not notifier_module.request_task_in_use_notice(_notice())
    assert notifier_module._notifier is None
