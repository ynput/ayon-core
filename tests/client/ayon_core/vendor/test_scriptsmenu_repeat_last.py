"""Scripts menu in Maya registers clicked actions for Repeat Last."""
from __future__ import annotations

import importlib
import sys
import types

import pytest
from qtpy import QtWidgets

from ayon_core.vendor.python import scriptsmenu
from ayon_core.vendor.python.scriptsmenu.action import Action

LAUNCHFORMAYA = "ayon_core.vendor.python.scriptsmenu.launchformaya"


@pytest.fixture
def launchformaya(monkeypatch):
    maya = types.ModuleType("maya")
    maya.cmds = types.ModuleType("maya.cmds")
    maya.mel = types.ModuleType("maya.mel")
    for module in (maya, maya.cmds, maya.mel):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setitem(sys.modules, "scriptsmenu", scriptsmenu)
    monkeypatch.delitem(sys.modules, LAUNCHFORMAYA, raising=False)
    monkeypatch.delattr(scriptsmenu, "launchformaya", raising=False)
    yield importlib.import_module(LAUNCHFORMAYA)
    sys.modules.pop(LAUNCHFORMAYA, None)
    vars(scriptsmenu).pop("launchformaya", None)


def test_click_without_modifiers_registers_repeat_last(qapp, launchformaya):
    repeat_last_calls = []
    launchformaya.cmds.repeatLast = (
        lambda **kwargs: repeat_last_calls.append(kwargs["addCommandLabel"])
    )
    menubar = QtWidgets.QMenuBar()
    menu = launchformaya.main(parent=menubar)

    action = Action()
    action.root = menu
    action.label = "Test"
    action.sourcetype = "python"
    action.command = "pass"
    action.run_command()

    assert repeat_last_calls == ["Test"]
