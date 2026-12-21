from __future__ import annotations

from typing import Any

from ayon_core.host.interfaces import NewWorkfileOptionalData
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.pipeline.actions import (
    WorkfileSimpleActionPlugin,
    WorkfileActionSelection,
    WorkfileActionResult,
)


class NewWorkfileAction(WorkfileSimpleActionPlugin):
    """Start a new workfile in the selected task.

    A user is asked if wants to work on a task that is in use by other
        users and what to do with unsaved changes of the current workfile
        first. Then the host starts a new empty workfile in the selected
        task. The new workfile is not saved, unless the DCC needs a file
        on disk.

    Available only if the host integration supports new workfiles.
    """
    identifier = "core.new-workfile"
    settings_category = "core"

    label = "New workfile"
    order = 45
    icon = MaterialSymbolsIcon("note_add")
    tooltip = "Start a new workfile in the selected task"
    description = (
        "Change current context to the selected task and start a new"
        " empty workfile."
    )

    def is_compatible(self, selection: WorkfileActionSelection) -> bool:
        return bool(
            self.host.supports_new_workfile
            and selection.folder_id
            and selection.task_id
        )

    def execute_simple_action(
        self,
        selection: WorkfileActionSelection,
        form_values: dict[str, Any],
    ) -> WorkfileActionResult | None:
        folder_entity = selection.get_folder_entity()
        task_entity = selection.get_task_entity()
        if not folder_entity or not task_entity:
            return WorkfileActionResult(
                "Failed to find folder and task of the selection.",
                success=False,
            )

        result = self.ask_to_confirm_task_in_use(task_entity, form_values)
        if result is not None:
            return result

        result = self.ask_to_save_changes(form_values)
        if isinstance(result, WorkfileActionResult):
            return result

        self.host.create_new_workfile_with_context(
            folder_entity,
            task_entity,
            prepared_data=NewWorkfileOptionalData(
                project_entity=selection.get_project_entity(),
                anatomy=selection.get_project_anatomy(),
                project_settings=selection.get_project_settings(),
            ),
        )

        task_label = task_entity.get("label") or task_entity["name"]
        return WorkfileActionResult(
            f"New workfile in {folder_entity['path']} > {task_label}",
            refresh=True,
        )
