from __future__ import annotations

from typing import Any

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.pipeline.actions import (
    WorkfileSimpleActionPlugin,
    WorkfileActionSelection,
    WorkfileActionResult,
)


class NewWorkfileAction(WorkfileSimpleActionPlugin):
    """Start a new workfile in the selected task.

    A user is asked what to do with unsaved changes of the current workfile
        first. Then the current context is changed to the selected task and
        the host starts a new empty workfile.

    Available only if the host integration supports 'new_workfile'.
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
            selection.folder_id
            and selection.task_id
            and self.host.supports_new_workfile()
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

        result = self.ask_to_save_changes(form_values)
        if isinstance(result, WorkfileActionResult):
            return result

        host = self.host
        # Same order as on workfile open, a new workfile may be initialized
        #   from the current context or the context may be stored in it
        context_first = host.change_context_before_workfile_open
        if not context_first:
            host.new_workfile()

        host.set_current_context(
            folder_entity,
            task_entity,
            project_entity=selection.get_project_entity(),
            anatomy=selection.get_project_anatomy(),
        )

        if context_first:
            host.new_workfile()

        task_label = task_entity.get("label") or task_entity["name"]
        return WorkfileActionResult(
            f"New workfile in {folder_entity['path']} > {task_label}",
            refresh=True,
        )
