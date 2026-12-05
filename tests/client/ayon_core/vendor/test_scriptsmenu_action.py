"""Tests for running multi-line commands from the vendored scriptsmenu."""
import importlib
import sys
import types

import pytest

from ayon_core.vendor.python import scriptsmenu
from ayon_core.vendor.python.scriptsmenu.action import Action

LAUNCHFORMAYA = "ayon_core.vendor.python.scriptsmenu.launchformaya"


@pytest.fixture
def make_action(qapp):
    def _make_action(command, sourcetype):
        action = Action()
        action.root = types.SimpleNamespace(registered_callbacks={})
        action.command = command
        action.sourcetype = sourcetype
        return action
    return _make_action


@pytest.fixture
def mel_calls(monkeypatch):
    calls = []
    maya = types.ModuleType("maya")
    mel = types.ModuleType("maya.mel")
    mel.eval = calls.append
    maya.mel = mel
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.mel", mel)
    return calls


@pytest.fixture
def launchformaya(monkeypatch):
    maya = types.ModuleType("maya")
    maya.cmds = types.ModuleType("maya.cmds")
    maya.mel = types.ModuleType("maya.mel")
    for module in (maya, maya.cmds, maya.mel):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setitem(sys.modules, "scriptsmenu", scriptsmenu)
    monkeypatch.delitem(sys.modules, LAUNCHFORMAYA, raising=False)
    return importlib.import_module(LAUNCHFORMAYA)


def test_multiline_python_command(make_action, monkeypatch):
    result = []
    monkeypatch.setattr(sys.modules[__name__], "RESULT", result, raising=False)
    command = "\n".join([
        "import sys",
        f"result = sys.modules[{__name__!r}].RESULT",
        "name = 'value'",
        "def run():",
        "    result.append(name)",
        "run()",
        "result.extend(n for n in [name] if n == name)",
    ])
    make_action(command, "python").run_command()
    assert result == ["value", "value"]


def test_multiline_mel_command(make_action, mel_calls):
    command = 'string $name = "it\'s";\nprint($name + "\\n");'
    make_action(command, "mel").run_command()
    assert mel_calls == [command]


def test_repeat_last_command(make_action, launchformaya):
    calls = []
    launchformaya.cmds.repeatLast = (
        lambda **kwargs: calls.append(kwargs["addCommand"])
    )
    command = "\r\n".join([r'print("C:\\temp")', "print('done')"])
    launchformaya.register_repeat_last(make_action(command, "python"))
    assert calls == [r'''python("print(\"C:\\\\temp\")\r\nprint('done')")''']
