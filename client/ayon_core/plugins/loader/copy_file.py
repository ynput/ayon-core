import os
import collections

from typing import Optional, Any

from ayon_core.lib import add_file_to_clipboard, add_text_to_clipboard
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.pipeline.load import get_representation_path_with_anatomy
from ayon_core.pipeline.actions import (
    LoaderActionItem,
    LoaderActionPlugin,
    LoaderActionSelection,
    LoaderActionResult,
)


class CopyFileActionPlugin(LoaderActionPlugin):
    """Copy published file path to clipboard"""
    identifier = "core.copy-action"

    def get_action_items(
        self, selection: LoaderActionSelection
    ) -> list[LoaderActionItem]:
        settings = selection.get_project_settings()
        actions_settings = settings["core"]["tools"]["loader"].get(
            "actions", {})

        if not any(
            actions_settings.setdefault(key, True)
            for key in ("copy_file", "copy_file_path")
        ):
            return []
        repres = []
        if selection.selected_type == "representation":
            repres = selection.entities.get_representations(
                selection.selected_ids
            )

        if selection.selected_type == "version":
            repres = selection.entities.get_versions_representations(
                selection.selected_ids
            )

        output = []
        if not repres:
            return output

        repre_ids_by_name = collections.defaultdict(set)
        for repre in repres:
            repre_ids_by_name[repre["name"]].add(repre["id"])

        for repre_name, repre_ids in repre_ids_by_name.items():
            repre_id = next(iter(repre_ids), None)
            if not repre_id:
                continue
            if actions_settings["copy_file_path"]:
                output.append(
                    LoaderActionItem(
                        label=repre_name,
                        order=32,
                        group_label="Copy file path",
                        data={
                            "representation_id": repre_id,
                            "action": "copy-path",
                        },
                        icon=MaterialSymbolsIcon(
                            "content_copy",
                            color="#999999",
                        )
                    )
                )
            if actions_settings["copy_file"]:
                output.append(
                    LoaderActionItem(
                        label=repre_name,
                        order=33,
                        group_label="Copy file",
                        data={
                            "representation_id": repre_id,
                            "action": "copy-file",
                        },
                        icon=MaterialSymbolsIcon(
                            "file_copy",
                            color="#999999",
                        )
                    )
                )
        return output

    def execute_action(
        self,
        selection: LoaderActionSelection,
        data: dict,
        form_values: dict[str, Any],
    ) -> Optional[LoaderActionResult]:
        action = data["action"]
        repre_id = data["representation_id"]
        repre = next(iter(selection.entities.get_representations({repre_id})))
        path = get_representation_path_with_anatomy(
            repre, selection.get_project_anatomy()
        )
        path = os.path.normpath(path)
        if action == "copy-path":
            if not add_text_to_clipboard(path):
                return LoaderActionResult(
                    "Failed to copy file path to clipboard.",
                    success=False,
                )
            self.log.info(f"Added file path to clipboard: {path}")
            return LoaderActionResult(
                "Path stored to clipboard...",
                success=True,
            )

        if not add_file_to_clipboard(path):
            return LoaderActionResult(
                "Failed to copy file to clipboard.",
                success=False,
            )
        self.log.info(f"Added file to clipboard: {path}")
        return LoaderActionResult(
            "File added to clipboard...",
            success=True,
        )
