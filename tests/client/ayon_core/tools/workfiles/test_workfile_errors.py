"""Workfiles tool shows the message of a host's WorkfileError."""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.host import WorkfileError
from ayon_core.tools.workfiles.models.workfiles import WorkfilesModel

MESSAGE = "Create a project first, then save it with AYON."


def _make_model(host):
    controller = mock.MagicMock()
    controller.is_host_valid.return_value = True
    model = WorkfilesModel(host, controller)
    model.get_workfile_entities = lambda *_: []
    model._update_workfile_info = lambda *_: None
    model._open_workfile = mock.Mock()
    return model, controller


def _save_as(model):
    model.save_as_workfile(
        "folder-1", "task-1", "{root[work]}/sh010", "C:/work/sh010",
        "sh010_v001.ma", 1, None, None,
    )


def _open(model):
    model.open_workfile("folder-1", "task-1", "C:/work/sh010_v001.ma")


def _copy(model):
    model.copy_workfile_representation(
        "repre-1", "C:/publish/sh010_v001.ma", "folder-1", "task-1",
        "C:/work/sh010", "sh010_v002.ma", "{root[work]}/sh010", 2,
        None, None,
    )


def _finished_event(controller, topic):
    for call in controller.emit_event.call_args_list:
        if call.args[0] == topic:
            return call.args[1]
    raise AssertionError(f"'{topic}' was not emitted")


@pytest.mark.parametrize(
    ("run", "host_method", "topic"),
    [
        (_save_as, "save_workfile_with_context", "save_as.finished"),
        (_copy, "copy_workfile_representation",
         "copy_representation.finished"),
        (_open, None, "open_workfile.finished"),
    ],
)
@pytest.mark.parametrize(
    ("error", "expected_message"),
    [
        (WorkfileError(MESSAGE), MESSAGE),
        (RuntimeError("internal detail"), None),
    ],
)
def test_finished_event_has_workfile_error_message(
    run, host_method, topic, error, expected_message
):
    host = mock.MagicMock()
    model, controller = _make_model(host)
    if host_method:
        getattr(host, host_method).side_effect = error
    else:
        model._open_workfile.side_effect = error

    run(model)

    data = _finished_event(controller, topic)
    assert data["failed"] is True
    assert data["error_message"] == expected_message


def test_finished_event_without_error():
    model, controller = _make_model(mock.MagicMock())

    _save_as(model)

    data = _finished_event(controller, "save_as.finished")
    assert data == {"failed": False, "error_message": None}


@pytest.mark.parametrize(
    ("error_message", "expect_dialog"),
    [(MESSAGE, True), (None, False)],
)
def test_window_shows_dialog_only_for_error_message(
    qapp, error_message, expect_dialog
):
    from qtpy import QtWidgets
    from ayon_core.tools.workfiles.widgets.window import WorkfilesToolWindow

    window = mock.Mock()
    with mock.patch.object(QtWidgets.QMessageBox, "warning") as warning:
        WorkfilesToolWindow._show_failed_message(
            window, "Failed to save workfile", error_message
        )

    if expect_dialog:
        warning.assert_called_once_with(
            window, "Failed to save workfile", MESSAGE
        )
        window._overlay_messages_widget.add_message.assert_not_called()
    else:
        warning.assert_not_called()
        window._overlay_messages_widget.add_message.assert_called_once_with(
            "Failed to save workfile", "error"
        )
