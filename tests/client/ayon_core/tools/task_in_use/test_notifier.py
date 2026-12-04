"""Test notice of task in-use tracking inside the application."""
from __future__ import annotations

import threading
from unittest import mock

import pytest

pytest.importorskip("pytestqt")

from qtpy import QtCore, QtWidgets  # noqa: E402

from ayon_core.host import IWorkfileHost  # noqa: E402

from ayon_core.pipeline.workfile import task_usage  # noqa: E402
from ayon_core.pipeline.workfile.task_usage import (  # noqa: E402
    TaskUsageItem,
)
from ayon_core.tools.task_in_use import notifier as notifier_module  # noqa: E402, E501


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

    def _show_task_in_use_notice(items, delay=1000):
        calls.append({
            "thread": QtCore.QThread.currentThread(),
            "items": items,
        })

    monkeypatch.setattr(
        notifier_module, "show_task_in_use_notice", _show_task_in_use_notice
    )
    return calls


def test_notice_is_shown_in_thread_of_notifier(qtbot, shown):
    """Notice requested from other thread is not shown in that thread."""
    calls = shown
    notifier = notifier_module.TaskInUseNotifier()
    items = _items()

    thread = threading.Thread(target=notifier.request_notice, args=(items,))
    thread.start()
    thread.join(5)
    # Nothing is shown until the event loop is processed
    assert calls == []

    qtbot.waitUntil(lambda: bool(calls), timeout=5000)
    (call,) = calls
    assert call["thread"] is notifier.thread()
    assert call["thread"] is QtCore.QThread.currentThread()
    assert call["items"] == items


def test_notice_does_not_keep_application_running(qtbot):
    """Application quits when its main window is closed."""
    notifier_module.show_task_in_use_notice(_items(), delay=0)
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

    def _show(workfile):
        host.get_current_workfile.return_value = workfile
        notifier_module.show_task_in_use_notice(_items(), delay=0)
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


def test_install_notifier(qtbot, monkeypatch):
    monkeypatch.setattr(task_usage, "_notice_callbacks", [])
    monkeypatch.setattr(notifier_module, "_notifier", None)

    notifier = notifier_module.install_task_in_use_notifier()

    assert notifier_module.install_task_in_use_notifier() is notifier
    assert task_usage._notice_callbacks == [notifier.request_notice]
    assert notifier.thread() is QtCore.QCoreApplication.instance().thread()
