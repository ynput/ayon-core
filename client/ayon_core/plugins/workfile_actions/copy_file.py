from __future__ import annotations

import os
from typing import Any

from ayon_core.lib import add_file_to_clipboard, add_text_to_clipboard
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.pipeline.actions import (
    WorkfileActionPlugin,
    WorkfileActionItem,
    WorkfileActionSelection,
    WorkfileActionResult,
)


class CopyFileAction(WorkfileActionPlugin):
    """Copy path of selected workfile, or the workfile itself, to clipboard.

    Copied file can be pasted e.g. to a file browser or to a chat
        application.
    """
    identifier = "core.copy-file"
    settings_category = "core"

    order = 40
    # Available only in the context menu
    quick_action = False

    def get_action_items(
        self, selection: WorkfileActionSelection
    ) -> list[WorkfileActionItem]:
        if not selection.has_workfile() or not selection.filepath:
            return []

        return [
            WorkfileActionItem(
                label="Copy file path",
                order=self.order,
                icon=MaterialSymbolsIcon("content_copy"),
                tooltip="Copy path of the workfile to clipboard",
                quick_action=self.quick_action,
                data={"action": "copy-path"},
            ),
            WorkfileActionItem(
                label="Copy file",
                order=self.order + 1,
                icon=MaterialSymbolsIcon("file_copy"),
                tooltip="Copy the workfile to clipboard",
                description="The file can be pasted e.g. to a file browser.",
                quick_action=self.quick_action,
                data={"action": "copy-file"},
            ),
        ]

    def execute_action(
        self,
        selection: WorkfileActionSelection,
        data: dict[str, Any],
        form_values: dict[str, Any],
    ) -> WorkfileActionResult | None:
        path = os.path.normpath(selection.filepath)
        if data["action"] == "copy-path":
            if not add_text_to_clipboard(path):
                return WorkfileActionResult(
                    "Failed to copy to clipboard.",
                    success=False,
                )
            self.log.info(f"Added file path to clipboard: {path}")
            return WorkfileActionResult("Path stored to clipboard...")

        if not add_file_to_clipboard(path):
            return WorkfileActionResult(
                "Failed to copy to clipboard.",
                success=False,
            )
        self.log.info(f"Added file to clipboard: {path}")
        return WorkfileActionResult("File added to clipboard...")
