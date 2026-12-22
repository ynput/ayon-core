import os
from string import Formatter

import ayon_api

from ayon_core.lib import open_in_file_browser
from ayon_core.pipeline import (
    Anatomy,
    LauncherAction,
)
from ayon_core.pipeline.template_data import get_template_data


class OpenTaskPath(LauncherAction):
    name = "open_task_path"
    label = "Explore here"
    icon = "folder-open"
    order = 500

    def is_compatible(self, selection):
        """Return whether the action is compatible with the session"""
        return selection.is_folder_selected

    def process(self, selection, **kwargs):
        from qtpy import QtCore, QtWidgets

        anatomy = Anatomy(
            selection.project_name,
            project_entity=selection.project_entity
        )
        path = None
        if selection.is_workfile_selected:
            path = self._get_workfile_dir(
                selection.workfile_entity, anatomy
            )

        if not path and selection.is_task_selected:
            path = self._get_last_workfile_dir(selection, anatomy)

        if not path:
            path = self._get_workdir(selection, anatomy)

        if not path:
            return

        app = QtWidgets.QApplication.instance()
        ctrl_pressed = QtCore.Qt.ControlModifier & app.keyboardModifiers()
        if ctrl_pressed:
            # Copy path to clipboard
            self.copy_path_to_clipboard(path)
        else:
            open_in_file_browser(path)

    def _find_first_filled_path(self, path):
        if not path:
            return ""

        fields = set()
        for item in Formatter().parse(path):
            _, field_name, format_spec, conversion = item
            if not field_name:
                continue
            conversion = "!{}".format(conversion) if conversion else ""
            format_spec = ":{}".format(format_spec) if format_spec else ""
            orig_key = "{{{}{}{}}}".format(
                field_name, conversion, format_spec)
            fields.add(orig_key)

        for field in fields:
            path = path.split(field, 1)[0]
        return path

    def _get_last_workfile_dir(self, selection, anatomy):
        """Directory of the last updated workfile of the selected task.

        Workfiles are checked from the most recently updated and the first
        one with an existing directory is used.

        Returns:
            Optional[str]: Existing directory of a workfile, or None.

        """
        workfile_entities = list(ayon_api.get_workfiles_info(
            selection.project_name,
            task_ids={selection.task_id},
            fields={"id", "path", "updatedAt"},
        ))
        workfile_entities.sort(
            key=lambda entity: entity.get("updatedAt") or "",
            reverse=True,
        )
        checked_dirs = set()
        for workfile_entity in workfile_entities:
            workfile_dir = self._get_workfile_dir(
                workfile_entity, anatomy, checked_dirs
            )
            if workfile_dir:
                return workfile_dir
        return None

    def _get_workfile_dir(self, workfile_entity, anatomy, checked_dirs=None):
        """Directory of the workfile if it exists.

        Args:
            workfile_entity (Optional[dict[str, Any]]): Workfile entity.
            anatomy (Anatomy): Project anatomy.
            checked_dirs (Optional[set[str]]): Directories that were already
                checked and do not exist. Directories that do not exist are
                added to it.

        Returns:
            Optional[str]: Existing directory of the workfile, or None.

        """
        if not workfile_entity or not workfile_entity.get("path"):
            return None

        try:
            workfile_path = anatomy.fill_root(workfile_entity["path"])
        except Exception:
            self.log.warning(
                "Failed to fill root for workfile path", exc_info=True
            )
            return None

        workfile_dir = os.path.dirname(os.path.normpath(workfile_path))
        if checked_dirs is not None:
            if workfile_dir in checked_dirs:
                return None
            checked_dirs.add(workfile_dir)

        if os.path.isdir(workfile_dir):
            return workfile_dir
        return None

    def _get_workdir(self, selection, anatomy):
        data = get_template_data(
            selection.project_entity,
            selection.folder_entity,
            selection.task_entity
        )

        workdir = anatomy.get_template_item(
            "work", "default", "folder"
        ).format(data)

        # Remove any potential un-formatted parts of the path
        valid_workdir = self._find_first_filled_path(workdir)

        # Path is not filled at all
        if not valid_workdir:
            raise AssertionError("Failed to calculate workdir.")

        # Normalize
        valid_workdir = os.path.normpath(valid_workdir)
        if os.path.exists(valid_workdir):
            return valid_workdir

        data.pop("task", None)
        workdir = anatomy.get_template_item(
            "work", "default", "folder"
        ).format(data)
        valid_workdir = self._find_first_filled_path(workdir)
        if valid_workdir:
            # Normalize
            valid_workdir = os.path.normpath(valid_workdir)
            if os.path.exists(valid_workdir):
                return valid_workdir
        raise AssertionError("Folder does not exist yet.")

    @staticmethod
    def copy_path_to_clipboard(path):
        from qtpy import QtWidgets

        path = path.replace("\\", "/")
        print(f"Copied to clipboard: {path}")
        app = QtWidgets.QApplication.instance()
        assert app, "Must have running QApplication instance"

        # Set to Clipboard
        clipboard = QtWidgets.QApplication.clipboard()
        clipboard.setText(os.path.normpath(path))
