from __future__ import annotations

from typing import Any

from qtpy import QtCore, QtWidgets

from ayon_core.ui.components import (
    AYButton,
    AYCheckBox,
    AYComboBox,
    AYContainer,
    AYLabel,
    AYMenu,
    AYVBoxLayout,
    AYLineEdit,
    AYSpinBox,
    AYTextEdit,
    AYHBoxLayout,
    AYGridLayout,
)
from ayon_core.ui.style_types import get_ayon_style

# Rows of the inputs layout
# - there are gaps for inputs of custom template keys which are added
#   before or after the version based on their position in the template
_VERSION_ROW = 50
_SUBVERSION_ROW = 51
_CUSTOM_KEYS_ROW = 52
_EXTENSION_ROW = 100
_PREVIEW_ROW = 101
_DESCRIPTION_ROW = 102


class SaveAsDialog(QtWidgets.QDialog):
    """Save as dialog to define a unique filename inside workdir.

    The filename is calculated in controller where UI sends values from
    dialog inputs.

    Inputs which are not passed use defaults of the dialog: context selected
        in the tool, next available version and comment of the last
        workfile of the context.

    Args:
        controller (AbstractWorkfilesFrontend): The control object.
        parent (QtWidgets.QWidget): Parent widget.
        extension (str | None): Limit extensions to specific one.
        copied_from (str | None): Source path to prefill in the artist note.
        folder_id (str | None): Folder id of the new workfile.
        task_id (str | None): Task id of the new workfile.
        version (int | None): Version of the new workfile.
        comment (str | None): Comment of the new workfile.
        description (str | None): Artist note of the new workfile, is used
            instead of 'copied_from' note.

    """
    def __init__(
        self,
        controller,
        parent,
        extension=None,
        copied_from=None,
        folder_id=None,
        task_id=None,
        version=None,
        comment=None,
        description=None,
    ):
        super(SaveAsDialog, self).__init__(parent=parent)
        self.setWindowTitle("Save Workfile As")
        self.setMinimumWidth(330)

        self._controller = controller
        self._extension = extension
        self._input_folder_id = folder_id
        self._input_task_id = task_id
        self._input_version = version
        self._input_comment = comment

        self._folder_id = None
        self._task_id = None
        self._last_version = None
        self._template_key = None
        self._comment_value = None
        self._version_value = None
        self._custom_data: dict[str, Any] = {}
        self._custom_widgets: list[QtWidgets.QWidget] = []
        self._ext_value = None
        self._filename = None
        self._workdir = None
        self._rootless_workdir = None

        self._result = None

        # Dialog surface to paint the background under other widgets.
        surface = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.High_Dark,
            layout_margin=8,
            layout_spacing=4,
        )

        # Inputs widget
        inputs_layout = AYGridLayout(margin=0, spacing=4)

        # Version number input
        version_input = AYSpinBox(
            parent=surface,
            variant=AYSpinBox.Variants.Low,
            minimum=1,
            maximum=9999,
        )

        # Last version checkbox
        last_version_check = AYCheckBox(
            "Next Available Version", parent=surface,
        )
        last_version_check.setChecked(True)
        last_version_check.setSizePolicy(
            QtWidgets.QSizePolicy.MinimumExpanding,
            QtWidgets.QSizePolicy.Fixed,
        )

        versions_layout = AYHBoxLayout(margin=0, spacing=4)
        versions_layout.addWidget(version_input, 0)
        versions_layout.addWidget(last_version_check, 0)

        # Artist note widget. AYTextEdit does not paint a background of its
        # own, so it is framed the same way as the side panel's note field.
        description_frame = AYContainer(
            surface,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low_Framed_Thin,
            layout_margin=4,
            layout_spacing=0,
        )
        description_input = AYTextEdit(
            description_frame, variant=AYTextEdit.Variants.Low
        )
        description_input.setPlaceholderText(
            "Provide a note about this workfile.")
        if description is not None:
            description_input.setPlainText(description)
        elif copied_from:
            description_input.setPlainText(f"Copied from: {copied_from}")
        description_input.setMinimumHeight(60)
        description_frame.add_widget(description_input, stretch=1)

        # Preview widget
        preview_widget = AYLabel("Preview filename", parent=surface)
        preview_widget.setWordWrap(True)

        # Subversion input
        subversion_input = AYLineEdit(
            parent=surface, variant=AYLineEdit.Variants.Low
        )
        subversion_input.setPlaceholderText("Will be part of filename.")

        subversion_menu_btn = AYButton(
            variant=AYButton.Variants.Surface,
            icon="arrow_drop_down",
            parent=surface,
        )
        subversion_menu_btn.setFixedWidth(18)

        subversion_layout = AYHBoxLayout(margin=0, spacing=3)
        subversion_layout.addWidget(subversion_input, 1)
        subversion_layout.addWidget(subversion_menu_btn, 0)

        subversion_menu = AYMenu(self)
        subversion_menu_btn.setMenu(subversion_menu)

        # Use the same fill as the other inputs so the form rows match
        extension_combobox = AYComboBox(
            parent=surface,
            variant=AYComboBox.Variants.Low,
        )

        version_label = AYLabel("Version:", parent=surface)
        subversion_label = AYLabel("Subversion:", parent=surface)
        extension_label = AYLabel("Extension:", parent=surface)
        preview_label = AYLabel("Preview:", parent=surface)
        description_label = AYLabel("Artist Note:", parent=surface)

        # Hint shown when the save switches the context of the host. The
        # message is intentionally short and constant so it is not elided;
        # the tooltip shows the context the workfile is saved to.
        # NOTE: The labels must not be wrapped in a plain QWidget here. Hosts
        #   which still apply ayon_core.style.load_stylesheet() paint every
        #   plain QWidget with the darker 'bg' color, which shows up as a
        #   band behind the hint. Use a layout only.
        hint_color = get_ayon_style().model.palette().get(
            "--md-sys-color-warning-dark", ""
        )
        context_hint_layout = AYHBoxLayout(margin=0, spacing=4)
        context_hint_label = AYLabel(
            parent=surface,
            text_color=hint_color,
            elide_mode=QtCore.Qt.ElideRight,
            flexible=True,
        )
        context_hint_info = AYLabel(
            parent=surface,
            icon="info",
            icon_size=16,
            icon_color=hint_color,
        )
        context_hint_layout.addWidget(context_hint_label, 1)
        context_hint_layout.addWidget(context_hint_info, 0)
        context_hint_label.setVisible(False)
        context_hint_info.setVisible(False)

        # Btns widget
        btn_ok = AYButton(
            "Save",
            variant=AYButton.Variants.Filled,
            parent=surface,
        )
        btn_cancel = AYButton(
            "Cancel",
            variant=AYButton.Variants.Surface,
            parent=surface,
        )
        btns_layout = AYHBoxLayout(margin=0, spacing=4)
        btns_layout.addWidget(btn_ok, 1)
        btns_layout.addWidget(btn_cancel, 1)

        # Build inputs
        inputs_layout.addWidget(version_label, _VERSION_ROW, 0)
        inputs_layout.addLayout(versions_layout, _VERSION_ROW, 1)
        inputs_layout.addWidget(subversion_label, _SUBVERSION_ROW, 0)
        inputs_layout.addLayout(subversion_layout, _SUBVERSION_ROW, 1)
        inputs_layout.addWidget(extension_label, _EXTENSION_ROW, 0)
        inputs_layout.addWidget(extension_combobox, _EXTENSION_ROW, 1)
        inputs_layout.addWidget(preview_label, _PREVIEW_ROW, 0)
        inputs_layout.addWidget(preview_widget, _PREVIEW_ROW, 1)
        inputs_layout.addWidget(
            description_label, _DESCRIPTION_ROW, 0, 1, 2
        )
        inputs_layout.addWidget(
            description_frame, _DESCRIPTION_ROW + 1, 0, 1, 2
        )

        surface.add_layout(inputs_layout, 0)
        surface.add_layout(context_hint_layout, 0)
        surface.add_layout(btns_layout, 0)

        main_layout = AYVBoxLayout(self, margin=0, spacing=0)
        main_layout.addWidget(surface, 1)

        # Signal callback registration
        version_input.valueChanged.connect(self._on_version_spinbox_change)
        last_version_check.stateChanged.connect(
            self._on_version_checkbox_change
        )

        subversion_input.textChanged.connect(self._on_comment_change)
        extension_combobox.currentIndexChanged.connect(
            self._on_extension_change)
        btn_ok.pressed.connect(self._on_ok_pressed)
        btn_cancel.pressed.connect(self._on_cancel_pressed)

        # Store objects
        self._surface = surface
        self._inputs_layout = inputs_layout

        self._btn_ok = btn_ok
        self._btn_cancel = btn_cancel

        self._versions_layout = versions_layout

        self._version_input = version_input
        self._last_version_check = last_version_check

        self._extension_combobox = extension_combobox
        self._subversion_layout = subversion_layout
        self._subversion_input = subversion_input
        self._subversion_menu = subversion_menu
        self._subversion_menu_btn = subversion_menu_btn
        self._preview_widget = preview_widget
        self._description_input = description_input

        self._version_label = version_label
        self._subversion_label = subversion_label
        self._extension_label = extension_label
        self._preview_label = preview_label
        self._description_label = description_label
        self._context_hint_label = context_hint_label
        self._context_hint_info = context_hint_info

        # Post init setup

        # Allow "Enter" key to accept the save.
        btn_ok.setDefault(True)

        # Disable version input if last version is checked
        version_input.setEnabled(not last_version_check.isChecked())

        # Force default focus to comment, some hosts didn't automatically
        # apply focus to this line edit (e.g. Houdini)
        subversion_input.setFocus()

    def get_result(self):
        return self._result

    def update_context(self):
        # Add version only if template contains version key
        # - since the version can be padded with "{version:0>4}" we only search
        #   for "{version".
        folder_id = self._input_folder_id
        task_id = self._input_task_id
        if not folder_id or not task_id:
            selected_context = self._controller.get_selected_context()
            folder_id = folder_id or selected_context["folder_id"]
            task_id = task_id or selected_context["task_id"]
        data = self._controller.get_workarea_save_as_data(folder_id, task_id)
        if data["workdir"] is None:
            # The context could not be resolved, e.g. because the folder or
            # task entity is empty. Do not allow saving and show no hint.
            self._folder_id = folder_id
            self._task_id = task_id
            self._btn_ok.setEnabled(False)
            self._preview_widget.set_text_color("red")
            self._preview_widget.setText("Context is not available.")
            self._update_context_hint(data)
            return
        last_version = data["last_version"]
        comment = data["comment"]
        if self._input_comment is not None:
            comment = self._input_comment
        comment_hints = data["comment_hints"]

        template_has_version = data["template_has_version"]
        template_has_comment = data["template_has_comment"]

        self._folder_id = folder_id
        self._task_id = task_id
        self._workdir = data["workdir"]
        self._rootless_workdir = data["rootless_workdir"]
        self._comment_value = comment
        self._ext_value = data["ext"]
        self._template_key = data["template_key"]
        self._last_version = data["last_version"]

        self._extension_combobox.clear()
        extensions = data["extensions"]
        if self._extension:
            extensions = [self._extension]

        self._extension_combobox.addItems(extensions)

        self._version_input.setValue(last_version)
        if self._input_version is not None and template_has_version:
            self._version_input.setValue(self._input_version)
            self._last_version_check.setChecked(False)

        vw_idx = self._inputs_layout.indexOf(self._versions_layout)
        self._version_label.setVisible(template_has_version)
        self._version_input.setVisible(template_has_version)
        self._last_version_check.setVisible(template_has_version)
        if template_has_version:
            if vw_idx == -1:
                self._inputs_layout.addWidget(
                    self._version_label, _VERSION_ROW, 0
                )
                self._inputs_layout.addLayout(
                    self._versions_layout, _VERSION_ROW, 1
                )
        elif vw_idx != -1:
            self._inputs_layout.takeAt(vw_idx)
            self._inputs_layout.takeAt(
                self._inputs_layout.indexOf(self._version_label)
            )

        cw_idx = self._inputs_layout.indexOf(self._subversion_layout)
        self._subversion_label.setVisible(template_has_comment)
        self._subversion_input.setVisible(template_has_comment)
        self._subversion_menu_btn.setVisible(template_has_comment)
        if template_has_comment:
            if cw_idx == -1:
                self._inputs_layout.addWidget(
                    self._subversion_label, _SUBVERSION_ROW, 0
                )
                self._inputs_layout.addLayout(
                    self._subversion_layout, _SUBVERSION_ROW, 1
                )
        elif cw_idx != -1:
            self._inputs_layout.takeAt(cw_idx)
            self._inputs_layout.takeAt(
                self._inputs_layout.indexOf(self._subversion_label)
            )

        if template_has_comment:
            self._subversion_input.setText(comment or "")
            self._set_subversion_items(comment_hints)
        self._set_custom_keys(data["custom_keys"])
        self._update_filename()
        self._update_context_hint(data)

    def _set_custom_keys(self, custom_keys: list[dict[str, Any]]) -> None:
        """Create inputs for custom keys of the workfile file template.

        Number keys (e.g. '{revision:0>2}') are represented by a spin box
        and other keys by a line edit. The values are not incremented
        automatically, they are fully controlled by the user.

        Args:
            custom_keys (list[dict[str, Any]]): Custom keys information.

        """
        for widget in self._custom_widgets:
            self._inputs_layout.removeWidget(widget)
            widget.setVisible(False)
            widget.deleteLater()
        self._custom_widgets = []
        self._custom_data = {}

        before_row = 0
        after_row = _CUSTOM_KEYS_ROW
        for custom_key in custom_keys:
            key = custom_key["key"]
            value = custom_key["value"]
            self._custom_data[key] = value

            label_widget = AYLabel(
                f"{custom_key['label']}:", parent=self._surface
            )
            if custom_key["is_number"]:
                input_widget = AYSpinBox(
                    parent=self._surface,
                    variant=AYSpinBox.Variants.Low,
                    minimum=0,
                    maximum=9999,
                    value=value or 0,
                )
                input_widget.valueChanged.connect(
                    lambda value, key=key: self._on_custom_value_change(
                        key, value
                    )
                )
                alignment = QtCore.Qt.AlignLeft
            else:
                input_widget = AYLineEdit(
                    parent=self._surface, variant=AYLineEdit.Variants.Low
                )
                input_widget.setText(value or "")
                placeholder = "Will be part of filename."
                if not custom_key["optional"]:
                    placeholder = "Required. Will be part of filename."
                input_widget.setPlaceholderText(placeholder)
                input_widget.textChanged.connect(
                    lambda value, key=key: self._on_custom_value_change(
                        key, value
                    )
                )
                alignment = QtCore.Qt.Alignment()

            if custom_key["before_version"]:
                row = before_row
                before_row += 1
            else:
                row = after_row
                after_row += 1
            self._inputs_layout.addWidget(label_widget, row, 0)
            self._inputs_layout.addWidget(input_widget, row, 1, alignment)
            self._custom_widgets.extend([label_widget, input_widget])

    def _on_custom_value_change(self, key: str, value: Any) -> None:
        if self._custom_data.get(key) == value:
            return
        self._custom_data[key] = value
        self._update_filename()

    def _update_context_hint(self, data):
        """Show a hint when saving switches the context of the host."""
        folder_path = data["folder_path"]
        task_name = data["task_name"]
        if not folder_path or not task_name:
            self._set_context_hint_visible(False)
            return

        current_context = self._controller.get_current_context()
        folder_changed = self._folder_id != current_context["folder_id"]
        task_changed = task_name != current_context["task_name"]
        if not folder_changed and not task_changed:
            self._set_context_hint_visible(False)
            return

        if folder_changed and task_changed:
            text = "Your context will switch to another folder and task"
        elif folder_changed:
            text = "Your context will switch to another folder"
        else:
            text = "Your context will switch to another task"

        tooltip = f"Will switch to: {folder_path} > {task_name}"
        self._context_hint_label.setText(text)
        self._context_hint_label.setToolTip(tooltip)
        self._context_hint_info.setToolTip(tooltip)
        self._set_context_hint_visible(True)

    def _set_context_hint_visible(self, visible):
        """Show or hide the context switch hint labels."""
        self._context_hint_label.setVisible(visible)
        self._context_hint_info.setVisible(visible)

    def _on_version_spinbox_change(self, value):
        if value == self._version_value:
            return
        self._version_value = value
        if not self._last_version_check.isChecked():
            self._update_filename()

    def _on_version_checkbox_change(self):
        use_last_version = self._last_version_check.isChecked()
        self._version_input.setEnabled(not use_last_version)
        if use_last_version:
            self._version_input.blockSignals(True)
            self._version_input.setValue(self._last_version)
            self._version_input.blockSignals(False)
        self._update_filename()

    def _on_comment_change(self, text):
        if self._comment_value == text:
            return
        self._comment_value = text
        self._update_filename()

    def _on_extension_change(self):
        ext = self._extension_combobox.currentText()
        if ext == self._ext_value:
            return
        self._ext_value = ext
        self._update_filename()

    def _on_subversion_action_clicked(self, action) -> None:
        self._subversion_input.setText(action.data())

    def _set_subversion_items(self, values: list[str] | None) -> None:
        values = values or []

        menu = self._subversion_menu
        button = self._subversion_menu_btn
        button.setEnabled(bool(values))
        if not button.isEnabled():
            return

        # Include an empty string
        values.sort()

        # Get and destroy the action group
        group = button.findChild(QtWidgets.QActionGroup)
        if group:
            group.deleteLater()

        # Build new action group
        group = QtWidgets.QActionGroup(button)
        action = group.addAction("< Empty >")
        action.setData("")
        menu.addAction(action)
        for name in values:
            action = group.addAction(name)
            action.setData(name)
            menu.addAction(action)

        group.triggered.connect(self._on_subversion_action_clicked)

    def _on_ok_pressed(self):
        self._result = {
            "filename": self._filename,
            "workdir": self._workdir,
            "rootless_workdir": self._rootless_workdir,
            "folder_id": self._folder_id,
            "task_id": self._task_id,
            "template_key": self._template_key,
            "version": self._version_value,
            "comment": self._comment_value,
            "custom_data": {
                key: value
                for key, value in self._custom_data.items()
                if value is not None and value != ""
            },
            "description": self._description_input.toPlainText(),
        }
        self.close()

    def _on_cancel_pressed(self):
        self.close()

    def _update_filename(self):
        result = self._controller.fill_workarea_filepath(
            self._folder_id,
            self._task_id,
            self._ext_value,
            self._last_version_check.isChecked(),
            self._version_value,
            self._comment_value,
            self._custom_data,
        )
        self._filename = result.filename
        self._btn_ok.setEnabled(
            bool(result.filename) and not result.exists
        )

        color = "green"
        text = result.filename
        if not result.filename:
            color = "red"
            text = "Cannot create filename, fill all required values."
        elif result.exists:
            color = "red"
            text = f'Cannot create "{result.filename}" because file exists!'

        self._preview_widget.set_text_color(color)
        self._preview_widget.setText(text)
