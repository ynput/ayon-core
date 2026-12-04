"""Notice inside the application about other users working on a task."""
from __future__ import annotations

import logging
import os

from qtpy import QtWidgets, QtCore

from ayon_core.host import IWorkfileHost
from ayon_core.pipeline import registered_host
from ayon_core.pipeline.workfile import save_next_version
from ayon_core.pipeline.workfile.task_usage import (
    TaskInUseNotice,
)

from .dialog import TaskInUseDialog

log = logging.getLogger(__name__)


# Keep reference to the shown notice
_notice_dialog: TaskInUseDialog | None = None


def _can_increment_and_save(notice: TaskInUseNotice) -> bool:
    """Other user has opened the current workfile of the application.

    The workfile of the notice context must be the current workfile, so
    'save_next_version' saves a new version of the right workfile, e.g.
    in applications that have opened more workfiles. The context does not
    have a workfile if the task was claimed before the application did
    open it, e.g. Blender opens the workfile of the launch after the host
    is installed, then the current workfile is used.
    """
    host = registered_host()
    if not isinstance(host, IWorkfileHost):
        return False
    current = os.path.basename(host.get_current_workfile() or "").lower()
    if not current:
        return False
    notice_workfile = notice.context.get_workfile_filename()
    if notice_workfile and notice_workfile.lower() != current:
        return False
    return any(
        (item.workfile or "").lower() == current for item in notice.items
    )


def _save_next_version() -> None:
    try:
        save_next_version()
    except Exception:
        log.warning("Failed to save next version of workfile.", exc_info=True)
        QtWidgets.QMessageBox.warning(
            None,
            "Increment and save failed",
            "Failed to save a new version of the workfile.",
        )


def show_task_in_use_notice(
    notice: TaskInUseNotice,
    delay: int = 1000,
) -> None:
    """Inform user that other users are working on the current task.

    The dialog is not modal and is shown when the Qt event loop is free,
    so it does not block startup of the application. Nothing happens if
    Qt application with UI is not available.

    If other user has opened the workfile opened in the application, the
    user can save a new version of the workfile.

    Args:
        notice (TaskInUseNotice): Sessions of other users working on
            the task.
        delay (int): Delay in milliseconds before the dialog is shown.

    """
    app = QtWidgets.QApplication.instance()
    # 'QCoreApplication' is returned in applications without UI
    if not isinstance(app, QtWidgets.QApplication):
        return

    def _on_finished(dialog):
        global _notice_dialog

        if _notice_dialog is dialog:
            _notice_dialog = None
        if dialog.is_increment_requested():
            _save_next_version()
        dialog.deleteLater()

    def _show():
        global _notice_dialog

        if _notice_dialog is not None:
            _notice_dialog.close()
        dialog = TaskInUseDialog(
            notice.items,
            notice_only=True,
            increment_and_save=_can_increment_and_save(notice),
        )
        dialog.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, True)
        # The notice does not keep the application running when its main
        #   window is closed, e.g. Silhouette quits on last window closed
        dialog.setAttribute(QtCore.Qt.WA_QuitOnClose, False)
        dialog.finished.connect(lambda *_: _on_finished(dialog))
        _notice_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    QtCore.QTimer.singleShot(delay, _show)


class _TaskInUseNotifier(QtCore.QObject):
    """Show notices about task in use requested from other threads.

    Task in-use tracking does requests to the server in a background
    thread, where UI can't be shown. The notice is passed with a queued
    signal to the thread of this object, which should be the thread of Qt
    application. The notice is shown when the event loop of the
    application is processed.
    """
    _notice_requested = QtCore.Signal(object)

    def __init__(self, parent: QtCore.QObject | None = None):
        super().__init__(parent)
        self._notice_requested.connect(
            self._on_notice_request, QtCore.Qt.QueuedConnection
        )

    def request_notice(self, notice: TaskInUseNotice) -> None:
        """Request to show a notice, can be called from any thread."""
        self._notice_requested.emit(notice)

    def _on_notice_request(self, notice: TaskInUseNotice) -> None:
        try:
            show_task_in_use_notice(notice)
        except Exception:
            log.warning("Failed to show task in-use notice.", exc_info=True)


_notifier: _TaskInUseNotifier | None = None


def request_task_in_use_notice(notice: TaskInUseNotice) -> bool:
    """Show a notice in Qt UI of the application.

    Default way how 'ITaskInUseHost.show_task_in_use_notice' shows the
    notice. Can be called from any thread, the notice is shown in the
    thread of Qt application when its event loop is processed.

    Args:
        notice (TaskInUseNotice): Notice to show.

    Returns:
        bool: The notice will be shown. False if the application does not
            have Qt UI.

    """
    global _notifier

    app = QtWidgets.QApplication.instance()
    # 'QCoreApplication' is returned in applications without UI
    if not isinstance(app, QtWidgets.QApplication):
        return False

    if _notifier is None:
        notifier = _TaskInUseNotifier()
        if notifier.thread() is not app.thread():
            notifier.moveToThread(app.thread())
        _notifier = notifier
    _notifier.request_notice(notice)
    return True
