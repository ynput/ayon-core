"""IPC frontends must have every method their tool UI calls.

Tool widgets sometimes call controller methods that are not part of the
frontend interface, e.g. Save As dialog of workfiles tool calls
'get_current_context'. The IPC frontend fails only when the widget calls
the method, so calls in UI sources are compared with frontend methods.
"""
from __future__ import annotations

import importlib
import pathlib
import re

import pytest

TOOLS_ROOT = (
    pathlib.Path(importlib.import_module("ayon_core").__file__).parent
    / "tools"
)
# UI sources using the IPC frontend as 'self._controller'
# - browser UI uses its own controllers in UI process
# - scene inventory models run in the host process
UI_SOURCES = (
    ("workfiles", "IPCWorkfilesFrontend", ("workfiles/widgets",)),
    ("loader", "IPCLoaderFrontend", ("loader/ui",)),
    (
        "publisher",
        "IPCPublisherFrontend",
        ("publisher/widgets", "publisher/window.py"),
    ),
    (
        "sceneinventory",
        "IPCSceneInventoryFrontend",
        (
            "sceneinventory/window.py",
            "sceneinventory/view.py",
            "sceneinventory/delegates.py",
            "sceneinventory/select_version_dialog.py",
            "sceneinventory/switch_dialog",
        ),
    ),
)
_CALL_RE = re.compile(r"self\._controller\.([A-Za-z_][A-Za-z0-9_]*)\(")


def _iter_source_files(paths: tuple[str, ...]):
    for rel_path in paths:
        path = TOOLS_ROOT / rel_path
        if path.is_file():
            yield path
        elif path.is_dir():
            yield from sorted(path.rglob("*.py"))


@pytest.mark.parametrize(("package", "class_name", "paths"), UI_SOURCES)
def test_frontend_has_methods_called_by_ui(
    package: str, class_name: str, paths: tuple[str, ...]
):
    module = importlib.import_module(
        f"ayon_core.tools.{package}.ipc_frontend_control"
    )
    cls = getattr(module, class_name)
    missing = []
    for path in _iter_source_files(paths):
        content = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(content.splitlines(), 1):
            for match in _CALL_RE.finditer(line):
                name = match.group(1)
                if not hasattr(cls, name):
                    rel_path = path.relative_to(TOOLS_ROOT).as_posix()
                    missing.append(f"{name} ({rel_path}:{lineno})")
    assert not missing, "\n".join(missing)
