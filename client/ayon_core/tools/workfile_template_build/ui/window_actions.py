"""User action callbacks of the template builder window."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtWidgets

from ..abstract import ActionResult, PlaceholderPresetItem
from .build_report import BuildReportDialog, STATUS_LABELS
from .constants import EDITOR_PAGE, SETTINGS_VIEW_PAGE


class WindowActionsMixin:
    """Callbacks that turn window signals into controller actions."""

    def _on_selection_change(self):
        if self._ignore_selection_change:
            return

        scene_identifier = self._placeholders_widget.get_selected_identifier()
        if scene_identifier == self._current_identifier:
            return

        if scene_identifier is None:
            # Clicking empty space in the list must not close the editor.
            if self._current_identifier is not None:
                self._select_silently(self._current_identifier)
            return

        if not self._confirm_discard_changes():
            self._select_silently(self._current_identifier)
            return

        self._show_editor_page(scene_identifier)

    def _on_refresh_request(self):
        if self._busy:
            return
        if not self._confirm_discard_changes():
            return
        self._editor_widget.revert_to_original()
        self._refresh_guarded()

    def _on_execute_build_request(self):
        if (
            self._pages_widget.currentIndex() == EDITOR_PAGE
            and self._editor_widget.has_unsaved_changes()
        ):
            # An execute build should be quick: apply the current editor values
            #   first instead of forcing a separate Save + Execute build round
            #   trip.
            if not self._editor_widget.save_changes():
                QtWidgets.QMessageBox.information(
                    self,
                    "Could not apply changes",
                    (
                        "The placeholder options could not be saved. Fix the"
                        " highlighted options and try again."
                    ),
                )
                return

        self._set_busy(True, "Executing placeholders...")
        try:
            result = self._controller.run_template_build(
                progress_callback=self._on_build_progress
            )
        except Exception:
            result = None
            self._show_unexpected_error("Failed to execute the placeholders")
        finally:
            self._set_busy(False)

        if result is None:
            return

        # Placeholders may have been removed or changed by the build.
        self._update_placeholders()
        self._update_build_status(result)

        # An execute build keeps the report available from the status button
        #   instead of opening a modal dialog on every iteration.
        has_results = bool(self._controller.get_last_build_results())
        if not result.success and not has_results:
            self._show_action_error(result)

    def _on_open_template_request(self):
        if not self._confirm_discard_changes():
            return

        answer = QtWidgets.QMessageBox.question(
            self,
            "Open template?",
            (
                "This opens the template of {}:\n{}\n\n"
                "Unsaved changes in the current scene are lost."
                "\nDo you want to continue?"
            ).format(
                self._controller.get_build_context().label,
                self._controller.get_template_path(),
            ),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return

        self._set_busy(True, "Opening template...")
        try:
            result = self._controller.open_template()
        except Exception:
            result = None
            self._show_unexpected_error("Failed to open the template")
        finally:
            self._set_busy(False)
        if result is not None and not self._show_action_error(result):
            self._set_status_text("")

    def _on_build_from_template_request(self):
        if not self._confirm_discard_changes():
            return

        answer = QtWidgets.QMessageBox.question(
            self,
            "Build from template?",
            (
                "This imports the template of {} into the current scene"
                " and populates its placeholders:\n{}\n\n"
                "Do you want to continue?"
            ).format(
                self._controller.get_build_context().label,
                self._controller.get_template_path(),
            ),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return

        self._set_busy(True, "Building from template...")
        try:
            result = self._controller.build_template(
                progress_callback=self._on_build_progress
            )
        except Exception:
            result = None
            self._show_unexpected_error(
                "Failed to build the scene from the template"
            )
        finally:
            self._set_busy(False)

        if result is None:
            return
        if result.success:
            self._update_build_status(result)
            if self._controller.get_build_steps():
                # The build is done; close the tool once the report is
                #   dismissed so the built scene is not left under a stale
                #   template tool.
                self._on_show_build_report(close_builder=True)
            else:
                self.close()
        else:
            self._show_action_error(result)

    def _update_build_status(self, result: ActionResult) -> None:
        """Show the outcome of the last template build.

        Args:
            result (ActionResult): Result of the build action.

        """
        steps = self._controller.get_build_steps()
        if not steps:
            self._status_clear_timer.stop()
            self._status_has_report = False
            self._build_status_btn.setVisible(False)
            self._update_status_bar_visibility()
            return
        self._status_clear_timer.stop()
        self._status_has_report = True

        failed = [step for step in steps if step.status == "failed"]
        skipped = [step for step in steps if step.status == "skipped"]
        succeeded = [step for step in steps if step.status == "succeeded"]

        if failed:
            text = "{} of {} failed".format(len(failed), len(steps))
            icon = "error"
        elif skipped and not succeeded:
            text = "{} skipped (not supported)".format(len(skipped))
            icon = "warning"
        elif skipped:
            text = "{} populated, {} skipped".format(
                len(succeeded), len(skipped)
            )
            icon = "check_circle"
        else:
            text = "{} populated".format(len(succeeded))
            icon = "check_circle"

        details = []
        for step in steps:
            status = STATUS_LABELS.get(step.status, step.status.upper())
            details.append(
                "[{}] {} ({})".format(
                    status, step.label, step.scene_identifier
                )
            )
            if step.error:
                details.append(step.error)
        details.append("\nClick to show the build report.")

        self._build_status_btn.setText(text)
        self._build_status_btn.set_icon(icon)
        self._build_status_btn.setToolTip("\n".join(details))
        self._build_status_btn.setVisible(True)
        self._update_status_bar_visibility()

    def _on_context_change_request(self):
        context = self._ask_for_build_context()
        if context is None:
            return
        folder_path, task_name = context
        result = self._controller.set_build_context(folder_path, task_name)
        self._show_action_error(result)

    def _on_context_reset_request(self):
        self._controller.set_build_context(None)

    def _ask_for_build_context(
        self,
    ) -> Optional[tuple[str, Optional[str]]]:
        """Let the user choose a folder and task of the current project.

        Returns:
            Optional[tuple[str, Optional[str]]]: Folder path and task name,
                None when nothing was chosen.

        """
        from ayon_core.tools.context_dialog import ContextDialog

        dialog = ContextDialog(parent=self)
        dialog.setWindowTitle("Context")
        dialog._ok_btn.setText("Set preview context")
        dialog._ok_btn.setEnabled(False)

        project_name = self._controller.get_project_name()
        current_folder_id = self._controller.get_build_context_folder_id()

        def _update_accept_state(_event=None):
            enabled = bool(
                dialog._controller.get_selected_folder_id()
                and dialog._controller.get_selected_task_name()
            )
            dialog._ok_btn.setEnabled(enabled)

        dialog._controller.register_event_callback(
            "selection.folder.changed", _update_accept_state
        )
        dialog._controller.register_event_callback(
            "selection.task.changed", _update_accept_state
        )

        # Keep the project fixed but folders unlocked so users can pick any
        # folder; preselect the active (current or override) folder.
        dialog.set_context(project_name, None)
        if project_name and current_folder_id:
            def _preselect_current_folder():
                if not dialog._controller.get_selected_folder_id():
                    dialog._controller.set_expected_selection(
                        project_name, current_folder_id
                    )

            dialog._project_combobox.refreshed.connect(
                _preselect_current_folder
            )
        if not dialog.exec_():
            return None

        context = dialog.get_context()
        if not context.get("initial_context_valid", True):
            QtWidgets.QMessageBox.warning(
                self,
                "Context",
                (
                    "The selected context no longer exists. Choose another"
                    " folder or reset to the scene context."
                ),
            )
            return None
        folder_path = context.get("folder_path")
        if not folder_path:
            return None
        return folder_path, context.get("task_name")

    def _on_unsaved_changes_change(self, has_changes: bool):
        self._placeholders_widget.set_unsaved_identifier(
            self._editor_widget.get_scene_identifier()
            if has_changes
            else None
        )

    def _on_show_build_report(self, close_builder: bool = False):
        if not close_builder and not self._status_has_report:
            return
        dialog = getattr(self, "_build_report_dialog", None)
        if dialog is None:
            dialog = BuildReportDialog(self._controller, parent=self)
            dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            dialog.destroyed.connect(self._on_build_report_destroyed)
            self._build_report_dialog = dialog
        if close_builder:
            self._close_builder_with_report(dialog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _close_builder_with_report(self, dialog):
        """Close the tool when the given build report is dismissed."""
        dialog.finished.connect(lambda _result: self.close())

    def _on_build_report_destroyed(self):
        self._build_report_dialog = None

    def _on_create_request(self, plugin_identifier: Optional[str] = None):
        if not self._controller.is_builder_available():
            return
        if not self._plugin_items:
            return

        # Use the first placeholder type when none is specified
        plugin_item = self._plugin_items[0]
        if plugin_identifier is not None:
            plugin_item = self._get_plugin_item(plugin_identifier)
            if plugin_item is None:
                return

        if not self._confirm_discard_changes():
            return

        self.set_current_page(SETTINGS_VIEW_PAGE)
        self._select_silently(None)
        self._show_create_page(plugin_item)

    def _on_create_preset_immediate(
        self, preset_item: PlaceholderPresetItem
    ):
        """Create a placeholder immediately from a preset on Create page."""
        if not self._controller.is_builder_available():
            return
        result = self._controller.create_placeholder_from_preset(preset_item)
        if self._show_action_error(result):
            return
        self._update_placeholders()
        self._set_status_text(f"Created '{preset_item.label}'")

    def _on_preset_create_request(self, preset_item: PlaceholderPresetItem):
        if not self._controller.is_builder_available():
            return
        plugin_item = self._get_plugin_item(preset_item.plugin_identifier)
        if plugin_item is None:
            return
        if not self._confirm_discard_changes():
            return

        self.set_current_page(SETTINGS_VIEW_PAGE)
        self._select_silently(None)
        self._show_create_page(
            plugin_item,
            initial_data=preset_item.data,
            preset_label=preset_item.label,
        )

    def _on_create_cancelled(self):
        if not self._confirm_discard_changes():
            return
        self._select_silently(None)
        self._show_hint_page()

    def _select_updated_placeholder(
        self, scene_identifier: Optional[str]
    ) -> None:
        self._current_identifier = scene_identifier
        self._update_placeholders()
        if (
            scene_identifier is not None
            and scene_identifier in self._placeholder_items_by_id
        ):
            self._select_silently(scene_identifier)
            self._show_editor_page(scene_identifier)
        else:
            self._show_hint_page()

    def _on_create_confirmed(self, plugin_identifier, placeholder_data):
        result = self._controller.create_placeholder(
            plugin_identifier, placeholder_data
        )
        if not self._show_action_error(result):
            self._select_updated_placeholder(result.scene_identifier)

    def _on_save_confirmed(self, scene_identifier, placeholder_data):
        result = self._controller.update_placeholder(
            scene_identifier, placeholder_data
        )
        if not self._show_action_error(result):
            self._select_updated_placeholder(
                result.scene_identifier or scene_identifier
            )

    def _on_run_request(self, scene_identifier=None):
        if scene_identifier is None:
            scene_identifier = (
                self._placeholders_widget.get_selected_identifier()
            )
        if scene_identifier is None:
            return

        if (
            self._pages_widget.currentIndex() == EDITOR_PAGE
            and self._editor_widget.has_unsaved_changes()
        ):
            QtWidgets.QMessageBox.information(
                self,
                "Unsaved changes",
                (
                    "Save or discard the placeholder changes before populating"
                    " the placeholder."
                ),
            )
            return

        self._set_busy(True, "Populating placeholder...")
        try:
            result = self._controller.run_placeholder(scene_identifier)
        except Exception:
            result = None
            self._show_unexpected_error("Failed to run the placeholder")
        finally:
            self._set_busy(False)

        if result is None or self._show_action_error(result):
            return

        # The placeholder may have been removed by running it.
        self._update_placeholders()
        self._set_status_text("Placeholder populated")

    def _on_remove_request(self, scene_identifier=None):
        if scene_identifier is None:
            scene_identifier = (
                self._placeholders_widget.get_selected_identifier()
            )
        if scene_identifier is None:
            return

        placeholder_item = self._placeholder_items_by_id.get(scene_identifier)
        label = (
            placeholder_item.label
            if placeholder_item is not None
            else scene_identifier
        )
        plugin_label = (
            placeholder_item.plugin_label
            if placeholder_item is not None
            else ""
        )
        message = "Remove placeholder \"{}\"?".format(label)
        if plugin_label:
            message += "\nType: {}".format(plugin_label)
        message += (
            "\n\nThe placeholder is removed from the scene and cannot be"
            " restored."
        )
        answer = QtWidgets.QMessageBox.question(
            self,
            "Remove placeholder?",
            message,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return

        result = self._controller.delete_placeholder(scene_identifier)
        if self._show_action_error(result):
            return

        self._current_identifier = None
        self._update_placeholders()
        self._show_hint_page()

    def _on_select_in_scene_request(self, scene_identifier=None):
        if scene_identifier is None:
            scene_identifier = (
                self._placeholders_widget.get_selected_identifier()
            )
        if scene_identifier is None:
            return
        result = self._controller.select_placeholder(scene_identifier)
        self._show_action_error(result)

    def _on_remove_loaded_assets_request(self):
        """Remove all loaded containers after user confirmation."""
        if self._busy:
            return
        if not self._controller.supports_remove_loaded_assets():
            return

        count = self._controller.get_loaded_containers_count()
        if count == 0:
            QtWidgets.QMessageBox.information(
                self,
                "No loaded assets",
                "There are no loaded assets in the current scene.",
            )
            self._update_loaded_assets_state()
            return

        count_text = (
            f"all {count} loaded asset(s)"
            if count is not None
            else "all loaded assets"
        )
        answer = QtWidgets.QMessageBox.question(
            self,
            "Remove all loaded assets?",
            (
                f"Remove {count_text} from the current scene?\n\n"
                "Loaded containers will be removed and cannot be undone."
            ),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return

        self._set_busy(True, "Removing loaded assets...")
        try:
            result = self._controller.remove_loaded_assets()
        except Exception:
            result = None
            self._show_unexpected_error("Failed to remove loaded assets")
        finally:
            self._set_busy(False)

        self._update_placeholders()
        if result is not None and not self._show_action_error(result):
            self._set_status_text("Loaded assets removed")
