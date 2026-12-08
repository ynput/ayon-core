"""Workfile template build UI.

Qt widgets are imported on first access, so the controllers can be used
in a host process without Qt, e.g. when the UI runs in external process.
"""
import typing

from .abstract import AbstractTemplateBuildController
from .control import TemplateBuildController

if typing.TYPE_CHECKING:
    from .lib import open_template_ui
    from .window import WorkfileBuildPlaceholderDialog


def __getattr__(name):
    if name == "WorkfileBuildPlaceholderDialog":
        from .window import WorkfileBuildPlaceholderDialog

        return WorkfileBuildPlaceholderDialog

    if name == "open_template_ui":
        from .lib import open_template_ui

        return open_template_ui
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = (
    "AbstractTemplateBuildController",
    "TemplateBuildController",
    "WorkfileBuildPlaceholderDialog",

    "open_template_ui",
)
