"""Tests for importing python modules from a directory."""
from __future__ import annotations

import sys
import warnings

from ayon_core.lib import import_module_from_dirpath


def test_import_module_from_dirpath(tmp_path_factory):
    """Package with a relative submodule import, no deprecated API."""
    dirpath = tmp_path_factory.mktemp("modules")
    package_dir = dirpath / "ayon_test_dirpath_module"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        "from . import sub\nVALUE = sub.VALUE\n"
    )
    (package_dir / "sub.py").write_text("VALUE = 42\n")

    try:
        with warnings.catch_warnings():
            # 'PathFinder.find_module' warns on Python 3.10 and 3.11
            #   and was removed in Python 3.12
            warnings.simplefilter("error", DeprecationWarning)
            module = import_module_from_dirpath(
                str(dirpath), "ayon_test_dirpath_module"
            )
        assert module.VALUE == 42
    finally:
        for name in list(sys.modules):
            if name.startswith("ayon_test_dirpath_module"):
                sys.modules.pop(name)
