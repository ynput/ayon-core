from __future__ import annotations

import traceback
import typing
from typing import Any, Optional

from qtpy import QtWidgets

from ayon_core.tools.utils.dialogs import show_message_dialog

from .control import TemplateBuildController

if typing.TYPE_CHECKING:
    from .abstract import AbstractTemplateBuildController


def open_template_ui(
    builder: Any,
    main_window: Optional[QtWidgets.QWidget],
    controller: Optional[AbstractTemplateBuildController] = None,
) -> None:
    """Open template from `builder`

    Asks user about overwriting current scene and feedback exceptions.

    Args:
        builder (Any): Template builder, used if controller is not passed.
        main_window (Optional[QtWidgets.QWidget]): Parent of dialogs.
        controller (Optional[AbstractTemplateBuildController]): Controller,
            e.g. controller communicating with host via IPC.

    """
    if controller is None:
        controller = TemplateBuildController(None, builder)
    result = QtWidgets.QMessageBox.question(
        main_window,
        "Opening template",
        "Caution! You will lose unsaved changes.\nDo you want to continue?",
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
    )
    if result == QtWidgets.QMessageBox.Yes:
        try:
            controller.open_template()
        except Exception:
            show_message_dialog(
                title="Template Load Failed",
                message="".join(traceback.format_exc()),
                parent=main_window,
                level="critical"
            )
