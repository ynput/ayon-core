"""Tests for scriptsmenu actions that run a python file."""
from __future__ import annotations

import sys
import types
import warnings

from ayon_core.vendor.python.scriptsmenu.action import Action

MODULE_NAME = "ayon_test_scriptsmenu_file"


def test_file_action_runs_function_of_the_script(qapp, tmp_path_factory):
    """A 'file' action calls the function named like the script file."""
    script_dir = tmp_path_factory.mktemp("scripts")
    (script_dir / f"{MODULE_NAME}.py").write_text(
        "import sys\n"
        f"def {MODULE_NAME}():\n"
        "    sys.modules[__name__].RAN = True\n"
    )
    action = Action()
    action.root = types.SimpleNamespace(registered_callbacks={})
    action.sourcetype = "file"
    action.command = str(script_dir / f"{MODULE_NAME}.py")

    try:
        with warnings.catch_warnings():
            # 'imp' warns on Python 3.11 and was removed in Python 3.12
            warnings.simplefilter("error", DeprecationWarning)
            action.run_command()
        assert sys.modules[MODULE_NAME].RAN is True
    finally:
        sys.modules.pop(MODULE_NAME, None)
