"""Save of unsaved changes when publisher window is closed."""
from __future__ import annotations

import pytest
from qtpy import QtWidgets

from ayon_core.tools.publisher.window import PublisherWindow


class _Controller:
    def __init__(self, unsaved=True, context_changed=False, started=False):
        self.unsaved = unsaved
        self.context_changed = context_changed
        self.started = started

    def has_unsaved_changes(self):
        return self.unsaved

    def host_context_has_changed(self):
        return self.context_changed

    def publish_has_started(self):
        return self.started


class _Window(QtWidgets.QWidget):
    _save_changes_on_close = PublisherWindow._save_changes_on_close

    def __init__(self, controller):
        super().__init__()
        self._controller = controller
        self.saves = []

    def _save_changes(self, explicit_save):
        self.saves.append(explicit_save)
        return True


@pytest.fixture
def dialog_answers(monkeypatch):
    """Answer of the close dialog, list of shown dialog titles."""
    state = {"answer": QtWidgets.QMessageBox.Discard, "titles": []}

    def _exec(dialog):
        state["titles"].append(dialog.windowTitle())
        return state["answer"]

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec_", _exec)
    return state


def _close(qtbot, controller):
    window = _Window(controller)
    qtbot.addWidget(window)
    window.show()
    window._save_changes_on_close()
    return window


def test_no_dialog_without_unsaved_changes(qtbot, dialog_answers):
    window = _close(qtbot, _Controller(unsaved=False))
    assert dialog_answers["titles"] == []
    assert window.saves == []


def test_no_save_when_host_context_changed(qtbot, dialog_answers):
    window = _close(qtbot, _Controller(context_changed=True))
    assert dialog_answers["titles"] == []
    assert window.saves == []


def test_save_without_dialog_when_publishing(qtbot, dialog_answers):
    window = _close(qtbot, _Controller(started=True))
    assert dialog_answers["titles"] == []
    assert window.saves == [False]


@pytest.mark.parametrize(
    "answer, saves",
    [
        (QtWidgets.QMessageBox.Save, [False]),
        (QtWidgets.QMessageBox.Discard, []),
    ],
)
def test_unsaved_changes_are_saved_on_confirm(
    qtbot, dialog_answers, answer, saves
):
    dialog_answers["answer"] = answer
    window = _close(qtbot, _Controller())
    assert dialog_answers["titles"] == ["Unsaved changes"]
    assert window.saves == saves
